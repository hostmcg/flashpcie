// lun_sched.sv - per-LUN read scheduler for one NAND channel (R3, v0)
//
// Keeps the channel bus busy across NUM_CE dies using nand_seq's split-phase
// ops: READ_ISSUE starts tR on a die and frees the bus; the die's R/B# going
// high marks its page ready; READ_XFER moves the data out. Policy: start tR on
// any idle die with a pending request first (short bus time, long die time),
// otherwise drain a ready die. Round-robin within each class.
//
// Programs and erases use PROG_ISSUE / ERASE_ISSUE, then a READ_STATUS once
// R/B# returns high, and report pass/fail on the completion port. Program data
// is pulled from the write buffer for the die named on wr_ce while wr_req is
// high. Priority: issue (start die work) > status check > read transfer.
// Two-plane reads (req_op 3) load both planes in one tR, then send plane 0
// and plane 1 with READ_XFER_P. One outstanding request per die.

module lun_sched #(
  parameter int NUM_CE = 8
) (
  input  logic              clk,
  input  logic              rst_n,

  input  logic [7:0]        t_wp, t_wh, t_rp, t_reh, t_whr, t_wb,
  input  logic              ddr_en,       // page data in NV-DDR mode (see nand_seq)
  input  logic [7:0]        t_ddr,
  input  logic [4:0]        plane_shift,  // row bit selecting plane 1 (log2 pages per block)

  // Read requests (one per die may be outstanding)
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
  output logic [1:0]        cpl_op,
  output logic              cpl_fail,

  // Read data out, tagged with the die it came from
  output logic              dout_valid,
  output logic [7:0]        dout_data,
  output logic              dout_last,
  output logic [$clog2(NUM_CE)-1:0] dout_ce,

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
  localparam logic [3:0] OP_STATUS      = 4'd5;
  localparam logic [3:0] OP_READ_ISSUE  = 4'd6;
  localparam logic [3:0] OP_READ_XFER   = 4'd7;
  localparam logic [3:0] OP_PROG_ISSUE  = 4'd8;
  localparam logic [3:0] OP_ERASE_ISSUE = 4'd9;
  localparam logic [3:0] OP_READ_MP_ISSUE = 4'd10;
  localparam logic [3:0] OP_READ_XFER_P   = 4'd11;
  localparam logic [1:0] RQ_READ = 2'd0, RQ_PROG = 2'd1, RQ_ERASE = 2'd2, RQ_READ2 = 2'd3;

  // per-LUN state
  logic [NUM_CE-1:0] pend;      // request waiting to be issued
  logic [NUM_CE-1:0] busy;      // tR running
  logic [NUM_CE-1:0] ready;     // page in die register, waiting for XFER
  logic [NUM_CE-1:0] chk;       // program/erase finished, status not yet read
  logic [NUM_CE-1:0] occ;       // die owns a request from accept until it completes
  logic [1:0]        kind    [NUM_CE];
  logic [NUM_CE-1:0] plane1;    // two-plane read: plane 0 sent, plane 1 next
  logic [7:0]        holdoff [NUM_CE];   // t_wb guard before trusting R/B#
  logic [23:0]       row     [NUM_CE];
  logic [15:0]       len     [NUM_CE];

  // sequencer
  logic        s_op_valid, s_op_ready, s_done;
  logic [3:0]  s_op_code;
  logic [CW-1:0] s_op_ce;
  logic [23:0] s_row;
  logic [15:0] s_len;
  logic [7:0]  s_status;
  logic        s_din_ready;

  nand_seq #(.NUM_CE(NUM_CE)) u_seq (
    .clk, .rst_n, .t_wp, .t_wh, .t_rp, .t_reh, .t_whr, .t_wb, .ddr_en, .t_ddr,
    .op_valid(s_op_valid), .op_ready(s_op_ready), .op_code(s_op_code), .op_ce(s_op_ce),
    .op_col(16'd0), .op_row(s_row), .op_len(s_len), .op_plane_shift(plane_shift),
    .din_valid(wr_valid), .din_ready(s_din_ready), .din_data(wr_data),
    .dout_valid, .dout_data, .dout_last,
    .done(s_done), .done_status(s_status),
    .ce_n, .cle, .ale, .we_n, .re_n, .dq_o, .dq_oe, .dq_i, .rb_n, .dqs_o, .dqs_oe, .dqs_i
  );

  assign req_ready = !occ[req_ce];
  assign wr_req    = running && cur_op == OP_PROG_ISSUE;
  assign wr_ce     = cur_ce;
  assign wr_ready  = s_din_ready;
  assign bus_busy  = !s_op_ready || s_op_valid;

  // round-robin pick: first set bit at or after ptr
  function automatic logic [CW:0] rr_pick(input logic [NUM_CE-1:0] v, input logic [CW-1:0] ptr);
    for (int k = 0; k < NUM_CE; k++) begin
      logic [CW-1:0] i;
      i = ptr + CW'(k);                              // wraps modulo NUM_CE (power of 2)
      if (v[i]) return {1'b1, i};
    end
    return '0;
  endfunction

  logic [CW-1:0] rr_issue, rr_xfer, cur_ce;
  logic          running;
  logic [3:0]    cur_op;
  logic [CW:0]   pick_i, pick_x, pick_s;
  assign pick_i = rr_pick(pend,  rr_issue);
  assign pick_x = rr_pick(ready, rr_xfer);
  assign pick_s = rr_pick(chk,   rr_xfer);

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
      pend <= '0; busy <= '0; ready <= '0; chk <= '0; occ <= '0; plane1 <= '0;
      for (int i = 0; i < NUM_CE; i++) begin
        holdoff[i] <= '0; row[i] <= '0; len[i] <= '0; kind[i] <= RQ_READ;
      end
      cpl_valid <= 1'b0; cpl_ce <= '0; cpl_op <= '0; cpl_fail <= 1'b0;
      s_op_valid <= 1'b0; s_op_code <= '0; s_op_ce <= '0; s_row <= '0; s_len <= '0;
      rr_issue <= '0; rr_xfer <= '0; cur_ce <= '0; cur_op <= '0; running <= 1'b0;
      dout_ce <= '0;
    end else begin
      s_op_valid <= 1'b0;
      cpl_valid  <= 1'b0;

      // accept a request into its die's slot
      if (req_valid && req_ready) begin
        pend[req_ce] <= 1'b1; occ[req_ce] <= 1'b1; row[req_ce] <= req_row;
        len[req_ce]  <= req_len; kind[req_ce] <= req_op;
      end

      // track tR completion per die
      for (int i = 0; i < NUM_CE; i++) begin
        if (busy[i]) begin
          if (holdoff[i] != 0) holdoff[i] <= holdoff[i] - 1;
          else if (rb_n[i]) begin
            busy[i] <= 1'b0;
            if (kind[i] == RQ_READ || kind[i] == RQ_READ2) ready[i] <= 1'b1; else chk[i] <= 1'b1;
          end
        end
      end

      // dispatch to the sequencer
      if (!running && s_op_ready && !s_op_valid) begin
        if (pick_i[CW]) begin
          cur_ce <= pick_i[CW-1:0]; cur_op <= issue_op(kind[pick_i[CW-1:0]]); running <= 1'b1;
          s_op_code <= issue_op(kind[pick_i[CW-1:0]]); s_op_ce <= pick_i[CW-1:0];
          s_row <= row[pick_i[CW-1:0]]; s_op_valid <= 1'b1;
          s_len <= (kind[pick_i[CW-1:0]] == RQ_PROG) ? len[pick_i[CW-1:0]] : '0;
          pend[pick_i[CW-1:0]] <= 1'b0;
          rr_issue <= pick_i[CW-1:0] + 1'b1;
        end else if (pick_s[CW]) begin
          cur_ce <= pick_s[CW-1:0]; cur_op <= OP_STATUS; running <= 1'b1;
          s_op_code <= OP_STATUS; s_op_ce <= pick_s[CW-1:0];
          s_row <= '0; s_len <= '0; s_op_valid <= 1'b1;
        end else if (pick_x[CW]) begin
          cur_ce <= pick_x[CW-1:0]; running <= 1'b1; s_op_ce <= pick_x[CW-1:0];
          s_len <= len[pick_x[CW-1:0]]; s_op_valid <= 1'b1;
          if (kind[pick_x[CW-1:0]] == RQ_READ2) begin    // per-plane transfer, plane from row
            cur_op <= OP_READ_XFER_P; s_op_code <= OP_READ_XFER_P;
            s_row <= plane1[pick_x[CW-1:0]] ? (row[pick_x[CW-1:0]] | (24'd1 << plane_shift))
                                            : row[pick_x[CW-1:0]];
          end else begin
            cur_op <= OP_READ_XFER; s_op_code <= OP_READ_XFER; s_row <= '0;
          end
          dout_ce <= pick_x[CW-1:0];
          rr_xfer <= pick_x[CW-1:0] + 1'b1;
        end
      end

      if (running && s_done) begin
        running <= 1'b0;
        if (cur_op == OP_READ_ISSUE || cur_op == OP_PROG_ISSUE || cur_op == OP_ERASE_ISSUE ||
            cur_op == OP_READ_MP_ISSUE) begin
          busy[cur_ce] <= 1'b1; holdoff[cur_ce] <= t_wb;
        end else if (cur_op == OP_READ_XFER_P && !plane1[cur_ce]) begin
          plane1[cur_ce] <= 1'b1;                       // plane 0 sent; plane 1 stays ready
        end else begin
          plane1[cur_ce] <= 1'b0;                                  // STATUS or READ_XFER: request done
          ready[cur_ce] <= 1'b0; chk[cur_ce] <= 1'b0; occ[cur_ce] <= 1'b0;
          cpl_valid <= 1'b1; cpl_ce <= cur_ce; cpl_op <= kind[cur_ce];
          cpl_fail  <= (cur_op == OP_STATUS) ? s_status[0] : 1'b0;
        end
      end
    end
  end

  logic unused_ok;                                     // status bits other than FAIL unused
  assign unused_ok = &{1'b0, s_status[7:1]};

endmodule
