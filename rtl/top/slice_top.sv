// slice_top.sv - one FPGA slice, integration (R6)
//
// nvme_ctrl (host side) -> per-die 4 KiB buffers -> lun_sched (NAND side).
//
// Mapping (R6 v1): log-structured, as in fw/ftl. Each written block goes to
// the next free page of the next die whose buffer is free (rotating), and the
// L2P table (LBA -> die,row) is updated when the program passes. So an LBA can
// be rewritten; the old copy just goes stale. Reads look up the table; an LBA
// never written reads as erased (0xFF) without touching the NAND.
//
// Firmware hand-off (fw/ftl owns these; not done here):
//   - map_upd pulses once per programmed block with the LBA, its new location,
//     and the stale old location (map_old_valid). Firmware keeps per-block
//     valid counts from this and picks GC victims.
//   - Free pages: each die fills rows 0..DIE_ROWS-1 in order. die_full[d] says
//     die d is out of rows; when every die is full, write requests wait.
//     Garbage collection (copy valid pages, erase, hand blocks back) is
//     firmware's job and is the next integration step.
//   - A failed program completes the block with an error to the host and
//     leaves the map unchanged; firmware retires the block.
// One 4 KiB buffer per die: up to NUM_CE blocks in flight.

module slice_top #(
  parameter int          NUM_CE = 8,
  parameter logic [63:0] NSZE   = 64'd2_929_687_500,
  parameter int          LBAS   = 4096,                   // LBAs in the L2P table
  parameter int          DIE_ROWS = 1 << 24                // pages per die the allocator hands out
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
  input  logic [NUM_CE-1:0] rb_n,

  // mapping events for firmware
  output logic        map_upd,
  output logic [31:0] map_lba,
  output logic [$clog2(NUM_CE)-1:0] map_die,
  output logic [23:0] map_row,
  output logic        map_old_valid,
  output logic [$clog2(NUM_CE)-1:0] map_old_die,
  output logic [23:0] map_old_row,
  output logic [NUM_CE-1:0] die_full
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

  // ---------------- per-die block buffers ----------------
  // Each die owns one 4 KiB buffer, so up to NUM_CE blocks are in flight.
  // ofifo keeps request order: write data fills, and read data leaves, in
  // that order. NAND requests issue round-robin as buffers become ready.
  typedef enum logic [2:0] {D_FREE, D_FILL, D_PROG_PEND, D_PROG, D_RD_PEND, D_RD, D_RDY} dst_t;
  dst_t          dst  [NUM_CE];
  logic          dfail[NUM_CE];
  logic [12:0]   wptr [NUM_CE];             // bytes sent to the program
  logic [12:0]   rptr [NUM_CE];             // bytes received from the read
  logic [7:0]    bufm [NUM_CE * 4096];
  logic [CW-1:0] ofifo [NUM_CE];
  logic [CW-1:0] of_rd, of_wr;
  logic [CW:0]   of_n;
  logic [23:0]   drow [NUM_CE];
  logic [31:0]   dlba [NUM_CE];             // LBA a die's buffer holds (writes)
  logic [24:0]   nfree[NUM_CE];             // next free row per die
  localparam int LW = $clog2(LBAS);
  logic [LBAS-1:0] l2v;                     // L2P: mapped? (in DRAM on the real card; firmware loads it)
  logic [CW-1:0] l2d [LBAS];                //      die
  logic [23:0]   l2r [LBAS];                //      row
  logic          oer [NUM_CE];              // fifo entry is an unmapped read (stream 0xFF)
  logic [CW-1:0] wdie;                      // where the write allocator looks first
  logic [10:0]   sidx;                      // dword index of the fill / stream at the fifo head
  logic          op_w;

  wire  [CW-1:0] head  = ofifo[of_rd];
  wire           head_er = oer[of_rd];
  wire  [LW-1:0] in_lba  = LW'(blk_lba);

  // write allocator: first die from wdie with a free buffer and a free row
  logic [CW-1:0] wpick;
  logic          wpick_ok;
  always_comb begin
    wpick = '0; wpick_ok = 1'b0;
    for (int k = NUM_CE - 1; k >= 0; k--) begin
      automatic logic [CW-1:0] d = wdie + CW'(k);
      if (dst[d] == D_FREE && nfree[d] < 25'(DIE_ROWS)) begin wpick = d; wpick_ok = 1'b1; end
    end
  end
  for (genvar g = 0; g < NUM_CE; g++) begin : g_full
    assign die_full[g] = (nfree[g] >= 25'(DIE_ROWS));
  end

  wire           rd_mapped = l2v[in_lba];
  wire  [CW-1:0] in_ce = blk_op ? wpick : l2d[in_lba];
  wire           fifo_ok = (of_n < (CW+1)'(NUM_CE));
  assign blk_req_ready = fifo_ok && (blk_op ? wpick_ok : (!rd_mapped || dst[in_ce] == D_FREE));

  // round-robin pick of a die waiting to issue
  logic [CW-1:0] rr, pick;
  logic          pick_ok;
  always_comb begin
    pick = '0; pick_ok = 1'b0;
    for (int k = NUM_CE - 1; k >= 0; k--) begin
      automatic logic [CW-1:0] d = rr + CW'(k);
      if (dst[d] == D_PROG_PEND || dst[d] == D_RD_PEND) begin pick = d; pick_ok = 1'b1; end
    end
  end
  assign ls_req_valid = pick_ok;
  assign ls_req_ce    = pick;
  assign ls_req_row   = drow[pick];
  assign ls_req_op    = (dst[pick] == D_PROG_PEND) ? 2'd1 : 2'd0;

  // program data straight from the die's buffer
  assign ls_wr_valid = ls_wr_req && (dst[ls_wr_ce] == D_PROG) && (wptr[ls_wr_ce] < 13'd4096);
  assign ls_wr_data  = bufm[{ls_wr_ce, wptr[ls_wr_ce][11:0]}];

  // read data to the host, in request order
  assign blk_rvalid = !op_w && (of_n != '0) && (head_er || dst[head] == D_RDY);
  assign blk_rdata  = head_er ? 32'hFFFF_FFFF : {bufm[{head, sidx[9:0], 2'd3}], bufm[{head, sidx[9:0], 2'd2}],
                       bufm[{head, sidx[9:0], 2'd1}], bufm[{head, sidx[9:0], 2'd0}]};

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      for (int i = 0; i < NUM_CE; i++) begin
        dst[i] <= D_FREE; dfail[i] <= 1'b0; wptr[i] <= '0; rptr[i] <= '0; drow[i] <= '0; ofifo[i] <= '0;
        dlba[i] <= '0; nfree[i] <= '0; oer[i] <= 1'b0;
      end
      l2v <= '0;                                            // l2d/l2r need no reset: l2v guards them
      wdie <= '0;
      map_upd <= 1'b0; map_lba <= '0; map_die <= '0; map_row <= '0;
      map_old_valid <= 1'b0; map_old_die <= '0; map_old_row <= '0;
      of_rd <= '0; of_wr <= '0; of_n <= '0; sidx <= '0; op_w <= 1'b0; rr <= '0;
      blk_done <= 1'b0; blk_fail <= 1'b0;
    end else begin
      automatic logic push = blk_req_valid && blk_req_ready;
      automatic logic pop  = 1'b0;
      blk_done <= 1'b0; blk_fail <= 1'b0; map_upd <= 1'b0;

      if (push) begin
        ofifo[of_wr] <= in_ce; oer[of_wr] <= !blk_op && !rd_mapped; of_wr <= of_wr + 1'b1;
        op_w <= blk_op;
        if (blk_op) begin                                   // write: next free page of wpick
          dst[in_ce] <= D_FILL; drow[in_ce] <= nfree[in_ce][23:0]; dlba[in_ce] <= blk_lba;
          nfree[in_ce] <= nfree[in_ce] + 25'd1; wdie <= in_ce + 1'b1;
        end else if (rd_mapped) begin                       // read: where the table says
          dst[in_ce] <= D_RD_PEND; drow[in_ce] <= l2r[in_lba];
        end
      end

      if (blk_wvalid) begin                                 // host data into the head buffer
        bufm[{head, sidx[9:0], 2'd0}] <= blk_wdata[7:0];
        bufm[{head, sidx[9:0], 2'd1}] <= blk_wdata[15:8];
        bufm[{head, sidx[9:0], 2'd2}] <= blk_wdata[23:16];
        bufm[{head, sidx[9:0], 2'd3}] <= blk_wdata[31:24];
        if (sidx == 11'd1023) begin sidx <= '0; dst[head] <= D_PROG_PEND; pop = 1'b1; end
        else sidx <= sidx + 1;
      end

      if (blk_rvalid && blk_rready) begin                   // head buffer out to the host
        if (sidx == 11'd1023) begin
          sidx <= '0; pop = 1'b1;
          if (!head_er) dst[head] <= D_FREE;
          blk_done <= 1'b1; blk_fail <= !head_er && dfail[head];
        end else sidx <= sidx + 1;
      end

      if (ls_req_valid && ls_req_ready) begin               // NAND op issued
        dst[pick] <= (dst[pick] == D_PROG_PEND) ? D_PROG : D_RD;
        wptr[pick] <= '0; rptr[pick] <= '0;
        rr <= pick + 1'b1;
      end

      if (ls_wr_valid && ls_wr_ready) wptr[ls_wr_ce] <= wptr[ls_wr_ce] + 1;

      if (ls_dout_valid) begin
        bufm[{ls_dout_ce, rptr[ls_dout_ce][11:0]}] <= ls_dout_data;
        rptr[ls_dout_ce] <= rptr[ls_dout_ce] + 1;
      end

      if (ls_cpl_valid) begin
        if (dst[ls_cpl_ce] == D_PROG) begin                 // program done: buffer free
          dst[ls_cpl_ce] <= D_FREE; blk_done <= 1'b1; blk_fail <= ls_cpl_fail;
          if (!ls_cpl_fail) begin                           // commit the new location
            automatic logic [LW-1:0] a = LW'(dlba[ls_cpl_ce]);
            l2v[a] <= 1'b1; l2d[a] <= ls_cpl_ce; l2r[a] <= drow[ls_cpl_ce];
            map_upd <= 1'b1; map_lba <= dlba[ls_cpl_ce]; map_die <= ls_cpl_ce; map_row <= drow[ls_cpl_ce];
            map_old_valid <= l2v[a]; map_old_die <= l2d[a]; map_old_row <= l2r[a];
          end
        end else begin                                      // read done: data waits for the host
          dst[ls_cpl_ce] <= D_RDY; dfail[ls_cpl_ce] <= ls_cpl_fail;
        end
      end

      if (pop) of_rd <= of_rd + 1'b1;
      of_n <= of_n + (CW+1)'(push) - (CW+1)'(pop);
    end
  end

  logic unused_ok;
  assign unused_ok = &{1'b0, ls_dout_last, ls_cpl_op, ls_bus_busy};

endmodule
