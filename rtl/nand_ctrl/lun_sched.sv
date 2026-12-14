// lun_sched.sv - per-LUN / per-plane scheduler for one NAND channel (R3)
//
// Keeps the channel bus busy across NUM_CE dies using nand_seq's split-phase
// ops: READ_ISSUE starts tR on a die and frees the bus; the die's R/B# going
// high marks its page ready; READ_XFER moves the data out. Policy: start tR on
// any idle slot with a pending request first (short bus time, long die time),
// then status checks, then polls, then drain a ready slot. Round-robin in each class.
//
// Programs and erases use PROG_ISSUE / ERASE_ISSUE, then a READ_STATUS once
// R/B# returns high, and report pass/fail on the completion port. Program data
// is pulled from the write buffer for the die named on wr_ce while wr_req is
// high. Two-plane reads (req_op 3) load both planes in one tR, then send plane 0
// and plane 1 with READ_XFER_P.
//
// Independent plane reads (NPL > 1, S11 feature bit 5 successor): each die has
// NPL slots, one per plane, so up to NPL single-plane reads per die overlap
// (asynchronous multi-plane read). R/B# is per die, so a slot whose die is still
// busy polls its own plane with 78h (read status enhanced): first after t_poll
// cycles (about tR), then every t_poll/8, at lower priority than data transfers;
// data comes out with READ_XFER_P (06h col row E0h), which names the plane.
// Programs, erases and two-plane reads take the whole die. ampi_en = 0 falls
// back to one request per die (the defeatured / plane-serial mode).
// NPL = 1 is the original per-die scheduler.

module lun_sched #(
  parameter int NUM_CE = 8,
  parameter int NPL    = 1,                    // plane slots per die (independent plane reads)
  parameter int PLW    = (NPL > 1) ? $clog2(NPL) : 1
) (
  input  logic              clk,
  input  logic              rst_n,

  input  logic [7:0]        t_wp, t_wh, t_rp, t_reh, t_whr, t_wb,
  input  logic              ddr_en,       // page data in NV-DDR mode (see nand_seq)
  input  logic [7:0]        t_ddr,
  input  logic [7:0]        t_cmd,        // NV-DDR command/address cycle time (see nand_seq)
  input  logic [4:0]        plane_shift,  // row bit selecting plane 1 (log2 pages per block)
  input  logic              ampi_en,      // NPL > 1: allow independent plane reads (else one request per die)
  input  logic [15:0]       t_poll,       // NPL > 1: cycles from issue to the first 78h poll (~tR); repeats every t_poll/8

  // Requests (one per slot may be outstanding)
  input  logic              req_valid,
  output logic              req_ready,
  input  logic [$clog2(NUM_CE)-1:0] req_ce,
  input  logic [23:0]       req_row,
  input  logic [15:0]       req_len,
  input  logic [1:0]        req_op,       // 0 read, 1 program, 2 erase, 3 two-plane read

  // Program data from the write buffer, for die wr_ce while wr_req is high
  output logic              wr_req,
  output logic [$clog2(NUM_CE)-1:0] wr_ce,
  input  logic              wr_valid,
  output logic              wr_ready,
  input  logic [7:0]        wr_data,

  // Completion: one pulse per request
  output logic              cpl_valid,
  output logic [$clog2(NUM_CE)-1:0] cpl_ce,
  output logic [PLW-1:0]    cpl_pl,
  output logic [1:0]        cpl_op,
  output logic              cpl_fail,

  // Read data out, tagged with the die (and plane slot) it came from
  output logic              dout_valid,
  output logic [7:0]        dout_data,
  output logic              dout_last,
  output logic [$clog2(NUM_CE)-1:0] dout_ce,
  output logic [PLW-1:0]    dout_pl,

  output logic              bus_busy,     // channel bus in use (for utilization)

  // NAND pins
  output logic [NUM_CE-1:0] ce_n,
  output logic              cle, ale, we_n, re_n,
  output logic [7:0]        dq_o,
  output logic              dq_oe,
  input  logic [7:0]        dq_i,
  input  logic [NUM_CE-1:0] rb_n,
  output logic              dqs_o, dqs_oe,
  input  logic              dqs_i
);
  localparam int CW = $clog2(NUM_CE);
  localparam int NS = NUM_CE * NPL;             // slots: die * NPL + plane
  localparam int SW = (NS > 1) ? $clog2(NS) : 1;
  localparam logic [3:0] OP_STATUS      = 4'd5;
  localparam logic [3:0] OP_READ_ISSUE  = 4'd6;
  localparam logic [3:0] OP_READ_XFER   = 4'd7;
  localparam logic [3:0] OP_PROG_ISSUE  = 4'd8;
  localparam logic [3:0] OP_ERASE_ISSUE = 4'd9;
  localparam logic [3:0] OP_READ_MP_ISSUE = 4'd10;
  localparam logic [3:0] OP_READ_XFER_P   = 4'd11;
  localparam logic [3:0] OP_STATUS_ROW    = 4'd12;
  localparam logic [1:0] RQ_READ = 2'd0, RQ_PROG = 2'd1, RQ_ERASE = 2'd2, RQ_READ2 = 2'd3;

  // per-slot state
  logic [NS-1:0] pend;      // request waiting to be issued
  logic [NS-1:0] busy;      // array op running
  logic [NS-1:0] poll;      // NPL > 1: wants a 78h poll of its plane
  logic [NS-1:0] ready;     // page in the plane register, waiting for XFER
  logic [NS-1:0] chk;       // program/erase finished, status not yet read
  logic [NS-1:0] occ;       // slot owns a request from accept until it completes
  logic [NS-1:0] plane1;    // two-plane read: plane 0 sent, plane 1 next
  logic [1:0]    kind    [NS];
  logic [7:0]    holdoff [NS];   // t_wb guard before trusting R/B#
  logic [15:0]   pwait   [NS];   // cycles until the next poll
  logic [23:0]   row     [NS];
  logic [15:0]   len     [NS];

  // sequencer
  logic        s_op_valid, s_op_ready, s_done;
  logic [3:0]  s_op_code;
  logic [CW-1:0] s_op_ce;
  logic [23:0] s_row;
  logic [15:0] s_len;
  logic [7:0]  s_status;
  logic        s_din_ready;

  nand_seq #(.NUM_CE(NUM_CE)) u_seq (
    .clk, .rst_n, .t_wp, .t_wh, .t_rp, .t_reh, .t_whr, .t_wb, .ddr_en, .t_ddr, .t_cmd,
    .op_valid(s_op_valid), .op_ready(s_op_ready), .op_code(s_op_code), .op_ce(s_op_ce),
    .op_col(16'd0), .op_row(s_row), .op_len(s_len), .op_plane_shift(plane_shift),
    .din_valid(wr_valid), .din_ready(s_din_ready), .din_data(wr_data),
    .dout_valid, .dout_data, .dout_last,
    .done(s_done), .done_status(s_status),
    .ce_n, .cle, .ale, .we_n, .re_n, .dq_o, .dq_oe, .dq_i, .rb_n, .dqs_o, .dqs_oe, .dqs_i
  );

  function automatic logic [CW-1:0] die_of(input logic [SW-1:0] sl);
    return CW'(int'(sl) / NPL);
  endfunction
  function automatic logic [PLW-1:0] pl_of(input logic [SW-1:0] sl);
    return PLW'(int'(sl) % NPL);
  endfunction

  // request -> slot: the plane its row names when independent reads are on, else plane 0
  wire          req_whole = (req_op != RQ_READ) || !ampi_en || (NPL == 1);
  wire [PLW-1:0] req_pl   = req_whole ? '0 : PLW'(req_row >> plane_shift);
  wire [SW-1:0] req_slot  = SW'(int'(req_ce) * NPL + int'(req_pl));
  logic [NPL-1:0] die_occ;
  logic           die_excl;             // a whole-die request is on req_ce's die
  always_comb begin
    die_excl = 1'b0;
    for (int p = 0; p < NPL; p++) begin
      die_occ[p] = occ[int'(req_ce) * NPL + p];
      if (occ[int'(req_ce) * NPL + p] && (kind[int'(req_ce) * NPL + p] != RQ_READ || !ampi_en))
        die_excl = 1'b1;
    end
  end
  assign req_ready = req_whole ? (die_occ == '0) : (!occ[req_slot] && !die_excl);

  logic [SW-1:0] cur_sl;
  logic          running;
  logic [3:0]    cur_op;
  wire  [CW-1:0] cur_ce = die_of(cur_sl);
  assign wr_req    = running && cur_op == OP_PROG_ISSUE;
  assign wr_ce     = cur_ce;
  assign wr_ready  = s_din_ready;
  assign bus_busy  = !s_op_ready || s_op_valid;

  // round-robin pick: first set bit at or after ptr
  /* verilator lint_off UNUSEDSIGNAL */
  function automatic logic [SW:0] rr_pick(input logic [NS-1:0] v, input logic [SW-1:0] ptr);
    for (int k = 0; k < NS; k++) begin
      automatic int i = (int'(ptr) + k) % NS;
      if (v[i]) return {1'b1, SW'(i)};
    end
    return '0;
  endfunction
  /* verilator lint_on UNUSEDSIGNAL */

  // a die with a program/erase/two-plane op in progress (other slots must not issue)
  logic [NS-1:0] can_issue, poll_due;
  always_comb begin
    for (int sl = 0; sl < NS; sl++) begin
      automatic int d = sl / NPL;
      automatic logic other_whole = 1'b0;
      for (int p = 0; p < NPL; p++)
        if (d * NPL + p != sl && (busy[d * NPL + p] || chk[d * NPL + p]) && kind[d * NPL + p] != RQ_READ)
          other_whole = 1'b1;
      can_issue[sl] = pend[sl] && !other_whole;
      poll_due[sl]  = poll[sl] && pwait[sl] == 16'd0;
    end
  end

  logic [SW-1:0] rr_issue, rr_xfer;
  logic [SW:0]   pick_i, pick_x, pick_s, pick_p;
  assign pick_i = rr_pick(can_issue, rr_issue);
  assign pick_x = rr_pick(ready,     rr_xfer);
  assign pick_s = rr_pick(chk,       rr_xfer);
  assign pick_p = rr_pick(poll_due,  rr_xfer);

  function automatic logic [3:0] issue_op(input logic [1:0] k);
    case (k)
      RQ_PROG:  return OP_PROG_ISSUE;
      RQ_ERASE: return OP_ERASE_ISSUE;
      RQ_READ2: return OP_READ_MP_ISSUE;
      default:  return OP_READ_ISSUE;
    endcase
  endfunction

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      pend <= '0; busy <= '0; poll <= '0; ready <= '0; chk <= '0; occ <= '0; plane1 <= '0;
      for (int i = 0; i < NS; i++) begin
        holdoff[i] <= '0; pwait[i] <= '0; row[i] <= '0; len[i] <= '0; kind[i] <= RQ_READ;
      end
      cpl_valid <= 1'b0; cpl_ce <= '0; cpl_pl <= '0; cpl_op <= '0; cpl_fail <= 1'b0;
      s_op_valid <= 1'b0; s_op_code <= '0; s_op_ce <= '0; s_row <= '0; s_len <= '0;
      rr_issue <= '0; rr_xfer <= '0; cur_sl <= '0; cur_op <= '0; running <= 1'b0;
      dout_ce <= '0; dout_pl <= '0;
    end else begin
      s_op_valid <= 1'b0;
      cpl_valid  <= 1'b0;

      // accept a request into its slot
      if (req_valid && req_ready) begin
        pend[req_slot] <= 1'b1; occ[req_slot] <= 1'b1; row[req_slot] <= req_row;
        len[req_slot]  <= req_len; kind[req_slot] <= req_op;
      end

      // track array-op completion per slot
      for (int i = 0; i < NS; i++) begin
        if (pwait[i] != 0) pwait[i] <= pwait[i] - 16'd1;
        if (busy[i]) begin
          if (holdoff[i] != 0) holdoff[i] <= holdoff[i] - 1;
          else if (rb_n[i / NPL]) begin                     // whole die idle: this slot is done
            busy[i] <= 1'b0; poll[i] <= 1'b0;
            if (kind[i] == RQ_READ || kind[i] == RQ_READ2) ready[i] <= 1'b1; else chk[i] <= 1'b1;
          end else if (NPL > 1 && kind[i] == RQ_READ && ampi_en && !poll[i]) begin
            poll[i] <= 1'b1; pwait[i] <= t_poll;              // another plane holds R/B#: ask ours later
          end
        end
      end

      // dispatch to the sequencer: issue > status > transfer > poll
      if (!running && s_op_ready && !s_op_valid) begin
        if (pick_i[SW]) begin
          automatic logic [SW-1:0] sl = pick_i[SW-1:0];
          cur_sl <= sl; cur_op <= issue_op(kind[sl]); running <= 1'b1;
          s_op_code <= issue_op(kind[sl]); s_op_ce <= die_of(sl);
          s_row <= row[sl]; s_op_valid <= 1'b1;
          s_len <= (kind[sl] == RQ_PROG) ? len[sl] : '0;
          pend[sl] <= 1'b0;
          rr_issue <= SW'((int'(sl) + 1) % NS);
        end else if (pick_s[SW]) begin
          automatic logic [SW-1:0] sl = pick_s[SW-1:0];
          cur_sl <= sl; cur_op <= OP_STATUS; running <= 1'b1;
          s_op_code <= OP_STATUS; s_op_ce <= die_of(sl);
          s_row <= '0; s_len <= '0; s_op_valid <= 1'b1;
        end else if (pick_x[SW]) begin
          automatic logic [SW-1:0] sl = pick_x[SW-1:0];
          cur_sl <= sl; running <= 1'b1; s_op_ce <= die_of(sl);
          s_len <= len[sl]; s_op_valid <= 1'b1;
          if (kind[sl] == RQ_READ2) begin                 // per-plane transfer, plane from row
            cur_op <= OP_READ_XFER_P; s_op_code <= OP_READ_XFER_P;
            s_row <= plane1[sl] ? (row[sl] | (24'd1 << plane_shift)) : row[sl];
          end else if (NPL > 1 && ampi_en) begin          // independent plane: name it
            cur_op <= OP_READ_XFER_P; s_op_code <= OP_READ_XFER_P; s_row <= row[sl];
          end else begin
            cur_op <= OP_READ_XFER; s_op_code <= OP_READ_XFER; s_row <= '0;
          end
          dout_ce <= die_of(sl); dout_pl <= pl_of(sl);
          rr_xfer <= SW'((int'(sl) + 1) % NS);
        end else if (pick_p[SW]) begin
          automatic logic [SW-1:0] sl = pick_p[SW-1:0];
          cur_sl <= sl; cur_op <= OP_STATUS_ROW; running <= 1'b1;
          s_op_code <= OP_STATUS_ROW; s_op_ce <= die_of(sl);
          s_row <= row[sl]; s_len <= '0; s_op_valid <= 1'b1;
          pwait[sl] <= t_poll >> 3;
        end
      end

      if (running && s_done) begin
        running <= 1'b0;
        if (cur_op == OP_READ_ISSUE || cur_op == OP_PROG_ISSUE || cur_op == OP_ERASE_ISSUE ||
            cur_op == OP_READ_MP_ISSUE) begin
          busy[cur_sl] <= 1'b1; holdoff[cur_sl] <= t_wb;
        end else if (cur_op == OP_STATUS_ROW) begin
          if (s_status[6]) begin                          // our plane is ready
            busy[cur_sl] <= 1'b0; poll[cur_sl] <= 1'b0; ready[cur_sl] <= 1'b1;
          end
        end else if (cur_op == OP_READ_XFER_P && kind[cur_sl] == RQ_READ2 && !plane1[cur_sl]) begin
          plane1[cur_sl] <= 1'b1;                         // plane 0 sent; plane 1 stays ready
        end else begin
          plane1[cur_sl] <= 1'b0;                         // STATUS or a final transfer: request done
          ready[cur_sl] <= 1'b0; chk[cur_sl] <= 1'b0; occ[cur_sl] <= 1'b0;
          cpl_valid <= 1'b1; cpl_ce <= cur_ce; cpl_pl <= pl_of(cur_sl); cpl_op <= kind[cur_sl];
          cpl_fail  <= (cur_op == OP_STATUS) ? s_status[0] : 1'b0;
        end
      end
    end
  end

  logic unused_ok;                                     // status bits other than FAIL / RDY unused
  assign unused_ok = &{1'b0, s_status[7], s_status[5:1]};

endmodule
