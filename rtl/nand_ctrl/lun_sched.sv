// lun_sched.sv - per-LUN read scheduler for one NAND channel (R3, v0)
//
// Keeps the channel bus busy across NUM_CE dies using nand_seq's split-phase
// ops: READ_ISSUE starts tR on a die and frees the bus; the die's R/B# going
// high marks its page ready; READ_XFER moves the data out. Policy: start tR on
// any idle die with a pending request first (short bus time, long die time),
// otherwise drain a ready die. Round-robin within each class.
//
// v0 scope: reads only, one outstanding request per die. Writes/erases and
// multi-plane come next; the FTL-facing interface stays the same.

module lun_sched #(
  parameter int NUM_CE = 8
) (
  input  logic              clk,
  input  logic              rst_n,

  input  logic [7:0]        t_wp, t_wh, t_rp, t_reh, t_whr, t_wb,

  // Read requests (one per die may be outstanding)
  input  logic              req_valid,
  output logic              req_ready,
  input  logic [$clog2(NUM_CE)-1:0] req_ce,
  input  logic [23:0]       req_row,
  input  logic [15:0]       req_len,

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
  input  logic [NUM_CE-1:0] rb_n
);
  localparam int CW = $clog2(NUM_CE);
  localparam logic [3:0] OP_READ_ISSUE = 4'd6;
  localparam logic [3:0] OP_READ_XFER  = 4'd7;

  // per-LUN state
  logic [NUM_CE-1:0] pend;      // request waiting to be issued
  logic [NUM_CE-1:0] busy;      // tR running
  logic [NUM_CE-1:0] ready;     // page in die register, waiting for XFER
  logic [NUM_CE-1:0] occ;       // die owns a request from accept until its XFER completes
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
    .clk, .rst_n, .t_wp, .t_wh, .t_rp, .t_reh, .t_whr, .t_wb,
    .op_valid(s_op_valid), .op_ready(s_op_ready), .op_code(s_op_code), .op_ce(s_op_ce),
    .op_col(16'd0), .op_row(s_row), .op_len(s_len),
    .din_valid(1'b0), .din_ready(s_din_ready), .din_data(8'h00),
    .dout_valid, .dout_data, .dout_last,
    .done(s_done), .done_status(s_status),
    .ce_n, .cle, .ale, .we_n, .re_n, .dq_o, .dq_oe, .dq_i, .rb_n
  );

  assign req_ready = !occ[req_ce];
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
  logic [CW:0]   pick_i, pick_x;
  assign pick_i = rr_pick(pend,  rr_issue);
  assign pick_x = rr_pick(ready, rr_xfer);

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      pend <= '0; busy <= '0; ready <= '0; occ <= '0;
      for (int i = 0; i < NUM_CE; i++) begin holdoff[i] <= '0; row[i] <= '0; len[i] <= '0; end
      s_op_valid <= 1'b0; s_op_code <= '0; s_op_ce <= '0; s_row <= '0; s_len <= '0;
      rr_issue <= '0; rr_xfer <= '0; cur_ce <= '0; cur_op <= '0; running <= 1'b0;
      dout_ce <= '0;
    end else begin
      s_op_valid <= 1'b0;

      // accept a request into its die's slot
      if (req_valid && req_ready) begin
        pend[req_ce] <= 1'b1; occ[req_ce] <= 1'b1; row[req_ce] <= req_row; len[req_ce] <= req_len;
      end

      // track tR completion per die
      for (int i = 0; i < NUM_CE; i++) begin
        if (busy[i]) begin
          if (holdoff[i] != 0) holdoff[i] <= holdoff[i] - 1;
          else if (rb_n[i]) begin busy[i] <= 1'b0; ready[i] <= 1'b1; end
        end
      end

      // dispatch to the sequencer
      if (!running && s_op_ready && !s_op_valid) begin
        if (pick_i[CW]) begin
          cur_ce <= pick_i[CW-1:0]; cur_op <= OP_READ_ISSUE; running <= 1'b1;
          s_op_code <= OP_READ_ISSUE; s_op_ce <= pick_i[CW-1:0];
          s_row <= row[pick_i[CW-1:0]]; s_len <= '0; s_op_valid <= 1'b1;
          pend[pick_i[CW-1:0]] <= 1'b0;
          rr_issue <= pick_i[CW-1:0] + 1'b1;
        end else if (pick_x[CW]) begin
          cur_ce <= pick_x[CW-1:0]; cur_op <= OP_READ_XFER; running <= 1'b1;
          s_op_code <= OP_READ_XFER; s_op_ce <= pick_x[CW-1:0];
          s_row <= '0; s_len <= len[pick_x[CW-1:0]]; s_op_valid <= 1'b1;
          dout_ce <= pick_x[CW-1:0];
          rr_xfer <= pick_x[CW-1:0] + 1'b1;
        end
      end

      if (running && s_done) begin
        running <= 1'b0;
        if (cur_op == OP_READ_ISSUE) begin
          busy[cur_ce] <= 1'b1; holdoff[cur_ce] <= t_wb;
        end else begin
          ready[cur_ce] <= 1'b0; occ[cur_ce] <= 1'b0;  // slot free for the next request
        end
      end
    end
  end

  // status byte unused in v0 (reads report via ECC later)
  logic unused_ok;
  assign unused_ok = &{1'b0, s_status, s_din_ready};

endmodule
