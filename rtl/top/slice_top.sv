// slice_top.sv - one FPGA slice, first integration (R6 v0)
//
// nvme_ctrl (host side) -> 4 KiB block buffer -> lun_sched (NAND side).
// v0 mapping is FTL-less striping: LBA n lives on die (n % NUM_CE), row
// (n / NUM_CE), so consecutive blocks land on different dies. It can program
// each LBA once (no overwrite, no erase); the FTL (fw/ftl, R4) replaces this
// map in the next step. One block in flight at a time.

module slice_top #(
  parameter int          NUM_CE = 8,
  parameter logic [63:0] NSZE   = 64'd2_929_687_500,
  parameter int          LBAS   = 4096                    // LBAs the striping map accepts
) (
  input  logic        clk,
  input  logic        rst_n,
  input  logic [7:0]  t_wp, t_wh, t_rp, t_reh, t_whr, t_wb,
  input  logic [4:0]  plane_shift,

  // host side (same as nvme_ctrl)
  input  logic        reg_wr, reg_rd,
  input  logic [15:0] reg_addr,
  input  logic [31:0] reg_wdata,
  output logic [31:0] reg_rdata,
  output logic        dma_rd_valid,
  input  logic        dma_rd_ready,
  output logic [63:0] dma_rd_addr,
  output logic [15:0] dma_rd_len,
  input  logic        dma_rd_dvalid,
  input  logic [31:0] dma_rd_data,
  output logic        dma_wr_valid,
  input  logic        dma_wr_ready,
  output logic [63:0] dma_wr_addr,
  output logic [31:0] dma_wr_data,
  output logic        irq,
  output logic [15:0] irq_vec,

  // NAND channel pins
  output logic [NUM_CE-1:0] ce_n,
  output logic        cle, ale, we_n, re_n,
  output logic [7:0]  dq_o,
  output logic        dq_oe,
  input  logic [7:0]  dq_i,
  input  logic [NUM_CE-1:0] rb_n
);
  localparam int CW = $clog2(NUM_CE);

  // ---------------- NVMe front end ----------------
  logic        blk_req_valid, blk_req_ready, blk_op, blk_wvalid, blk_rvalid, blk_rready;
  logic        blk_done, blk_fail;
  logic [31:0] blk_lba, blk_wdata, blk_rdata;

  nvme_ctrl #(.NSZE(NSZE), .STORE_BLOCKS(LBAS), .USE_BLK(1'b1)) u_nvme (
    .clk, .rst_n, .reg_wr, .reg_rd, .reg_addr, .reg_wdata, .reg_rdata,
    .dma_rd_valid, .dma_rd_ready, .dma_rd_addr, .dma_rd_len, .dma_rd_dvalid, .dma_rd_data,
    .dma_wr_valid, .dma_wr_ready, .dma_wr_addr, .dma_wr_data, .irq, .irq_vec,
    .blk_req_valid, .blk_req_ready, .blk_op, .blk_lba, .blk_wvalid, .blk_wdata,
    .blk_rvalid, .blk_rready, .blk_rdata, .blk_done, .blk_fail
  );

  // ---------------- NAND scheduler ----------------
  logic          ls_req_valid, ls_req_ready;
  logic [1:0]    ls_req_op;
  logic [CW-1:0] ls_req_ce;
  logic [23:0]   ls_req_row;
  logic          ls_wr_req, ls_wr_valid, ls_wr_ready;
  logic [CW-1:0] ls_wr_ce;
  logic [7:0]    ls_wr_data;
  logic          ls_dout_valid, ls_dout_last, ls_cpl_valid, ls_cpl_fail, ls_bus_busy;
  logic [7:0]    ls_dout_data;
  logic [CW-1:0] ls_dout_ce, ls_cpl_ce;
  logic [1:0]    ls_cpl_op;

  lun_sched #(.NUM_CE(NUM_CE)) u_sched (
    .clk, .rst_n, .t_wp, .t_wh, .t_rp, .t_reh, .t_whr, .t_wb, .plane_shift,
    .req_valid(ls_req_valid), .req_ready(ls_req_ready), .req_ce(ls_req_ce),
    .req_row(ls_req_row), .req_len(16'd4096), .req_op(ls_req_op),
    .wr_req(ls_wr_req), .wr_ce(ls_wr_ce), .wr_valid(ls_wr_valid), .wr_ready(ls_wr_ready), .wr_data(ls_wr_data),
    .cpl_valid(ls_cpl_valid), .cpl_ce(ls_cpl_ce), .cpl_op(ls_cpl_op), .cpl_fail(ls_cpl_fail),
    .dout_valid(ls_dout_valid), .dout_data(ls_dout_data), .dout_last(ls_dout_last), .dout_ce(ls_dout_ce),
    .bus_busy(ls_bus_busy),
    .ce_n, .cle, .ale, .we_n, .re_n, .dq_o, .dq_oe, .dq_i, .rb_n
  );

  // ---------------- block buffer + glue ----------------
  typedef enum logic [2:0] {T_IDLE, T_FILL, T_ISSUE, T_FEED, T_COLLECT, T_SEND, T_DONE} tst_t;
  tst_t        ts;
  logic [31:0] bufm [1024];
  logic [12:0] bidx;                      // byte index 0..4095 (dword index for fill/send)
  logic        op_w;
  logic [CW-1:0] ce;
  logic [23:0] row;
  logic        fail;

  assign blk_req_ready = (ts == T_IDLE);
  assign ls_req_valid  = (ts == T_ISSUE);
  assign ls_req_op     = op_w ? 2'd1 : 2'd0;   // program / read
  assign ls_req_ce     = ce;
  assign ls_req_row    = row;
  assign ls_wr_valid   = (ts == T_FEED) && ls_wr_req && (ls_wr_ce == ce) && (bidx < 13'd4096);
  assign ls_wr_data    = bufm[bidx[11:2]][bidx[1:0]*8 +: 8];
  assign blk_rvalid    = (ts == T_SEND);
  assign blk_rdata     = bufm[bidx[9:0]];

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      ts <= T_IDLE; bidx <= '0; op_w <= 1'b0; ce <= '0; row <= '0; fail <= 1'b0;
      blk_done <= 1'b0; blk_fail <= 1'b0;
    end else begin
      blk_done <= 1'b0;
      case (ts)
        T_IDLE: if (blk_req_valid) begin
          op_w <= blk_op; ce <= CW'(blk_lba); row <= 24'(blk_lba >> CW);
          bidx <= '0; ts <= blk_op ? T_FILL : T_ISSUE;
        end
        T_FILL: if (blk_wvalid) begin                       // host data into the buffer
          bufm[bidx[9:0]] <= blk_wdata;
          if (bidx == 13'd1023) begin bidx <= '0; ts <= T_ISSUE; end
          else bidx <= bidx + 1;
        end
        T_ISSUE: if (ls_req_ready) ts <= op_w ? T_FEED : T_COLLECT;
        T_FEED: begin                                       // bytes to the NAND program
          if (ls_wr_ready) bidx <= bidx + 1;
          if (ls_cpl_valid && ls_cpl_ce == ce) begin fail <= ls_cpl_fail; ts <= T_DONE; end
        end
        T_COLLECT: begin                                    // NAND read bytes into the buffer
          if (ls_dout_valid) begin
            bufm[bidx[11:2]][bidx[1:0]*8 +: 8] <= ls_dout_data;
            bidx <= bidx + 1;
          end
          if (ls_cpl_valid && ls_cpl_ce == ce) begin fail <= ls_cpl_fail; bidx <= '0; ts <= T_SEND; end
        end
        T_SEND: if (blk_rready) begin                       // buffer to the host
          if (bidx == 13'd1023) begin bidx <= '0; ts <= T_DONE; end
          else bidx <= bidx + 1;
        end
        T_DONE: begin blk_done <= 1'b1; blk_fail <= fail; ts <= T_IDLE; end
        default: ts <= T_IDLE;
      endcase
    end
  end

  logic unused_ok;
  assign unused_ok = &{1'b0, ls_dout_last, ls_dout_ce, ls_cpl_op, ls_bus_busy};

endmodule
