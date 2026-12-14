// slice_top.sv - one FPGA slice, integration (R6)
//
// nvme_ctrl (host side) -> per-die 4 KiB buffers -> lun_sched (NAND side).
//
// Mapping: log-structured, as in fw/ftl. Each host write goes to the next free
// page of the next die whose buffer is free (rotating, dies in alloc_mask), and
// the L2P table (LBA -> die,row) is updated when the program passes. An LBA can
// be rewritten; the old copy goes stale. Reads look up the table; an LBA never
// written reads as erased (0xFF) without touching the NAND.
//
// Split with firmware (fw/ftl decides, this block does the data movement):
//   - Free blocks: firmware pushes erased blocks per die (fw_free_*). Each die
//     fills its open block page by page, then takes the next queued block.
//     die_full[d] = no open block and none queued; host writes then wait.
//   - map_upd pulses per programmed block (host write or GC copy) with the
//     LBA, new location and stale old location; firmware keeps per-block valid
//     counts from these and picks GC victims.
//   - fw_cmd copy: read (die,row) into that die's buffer, program it to the
//     die's next free page, and move the LBA there, but only if the LBA still
//     points at the source (a host rewrite in between wins; fw_cpl_stale=1).
//     Copies stay on the same die, so the data never crosses buffers.
//   - fw_cmd erase: erase (die, block). Firmware then pushes it back as free.
//   - Keeping a reserve block for GC is firmware's policy: it holds a block
//     back and pushes it just before copying.
//   - A failed program fails the host block (or the copy) and leaves the map
//     unchanged; firmware retires the block.
// Host I/O and GC share the per-die buffers; host requests win a same-cycle tie.

module slice_top #(
  parameter int          NUM_CE = 8,
  parameter logic [63:0] NSZE   = 64'd2_929_687_500,
  parameter int          LBAS   = 4096,                   // LBAs in the L2P table
  parameter int          PPB    = 4,                      // pages per block (row = block * PPB + page)
  parameter int          FQD    = 8,                      // free-block queue depth per die
  parameter logic [15:0] FEAT_PRESENT = 16'h0037          // features built into this image (S11)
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
  output logic        dqs_o, dqs_oe,
  input  logic        dqs_i,
  input  logic        ddr_en,                 // NAND page data in NV-DDR mode (also needs feature bit 4)
  input  logic [7:0]  t_ddr,
  input  logic [7:0]  t_cmd,                  // NV-DDR command/address cycle time (0: SDR timing)
  output logic        nand_ddr,               // interface mode in use (NAND SET FEATURES timing mode on hardware)

  // mapping events for firmware
  output logic        map_upd,
  output logic [31:0] map_lba,
  output logic [$clog2(NUM_CE)-1:0] map_die,
  output logic [23:0] map_row,
  output logic        map_old_valid,
  output logic [$clog2(NUM_CE)-1:0] map_old_die,
  output logic [23:0] map_old_row,
  output logic [NUM_CE-1:0] die_full,

  // feature control (S11): SKU defeature mask in, effective features out
  input  logic [15:0] feat_allow,
  output logic [15:0] feat_eff,

  // firmware control
  input  logic [NUM_CE-1:0] alloc_mask,       // dies host writes may use
  input  logic        fw_free_valid,          // push an erased block to a die's allocator
  output logic        fw_free_ready,
  input  logic [$clog2(NUM_CE)-1:0] fw_free_die,
  input  logic [15:0] fw_free_blk,
  input  logic        fw_cmd_valid,           // GC: copy a page or erase a block
  output logic        fw_cmd_ready,
  input  logic        fw_cmd_op,              // 0 copy, 1 erase
  input  logic [$clog2(NUM_CE)-1:0] fw_cmd_die,
  input  logic [23:0] fw_cmd_row,             // copy: source row; erase: any row in the block
  input  logic [31:0] fw_cmd_lba,             // copy: the LBA the page holds
  output logic        fw_cpl_valid,
  output logic        fw_cpl_op,
  output logic        fw_cpl_fail,
  output logic        fw_cpl_stale            // copy landed but the LBA had moved: new page is stale
);
  localparam int CW = $clog2(NUM_CE);

  // ---------------- NVMe front end ----------------
  logic        blk_req_valid, blk_req_ready, blk_op, blk_wvalid, blk_rvalid, blk_rready;
  logic        blk_done, blk_fail;
  logic [31:0] blk_lba, blk_wdata, blk_rdata;

  nvme_ctrl #(.NSZE(NSZE), .STORE_BLOCKS(LBAS), .USE_BLK(1'b1), .FEAT_PRESENT(FEAT_PRESENT)) u_nvme (
    .clk, .rst_n, .reg_wr, .reg_rd, .reg_addr, .reg_wdata, .reg_rdata,
    .dma_rd_valid, .dma_rd_ready, .dma_rd_addr, .dma_rd_len, .dma_rd_dvalid, .dma_rd_data,
    .dma_wr_valid, .dma_wr_ready, .dma_wr_addr, .dma_wr_data, .irq, .irq_vec,
    .blk_req_valid, .blk_req_ready, .blk_op, .blk_lba, .blk_wvalid, .blk_wdata,
    .blk_rvalid, .blk_rready, .blk_rdata, .blk_done, .blk_fail,
    .feat_allow, .feat_eff
  );

  // ---------------- NAND scheduler ----------------
  assign nand_ddr = ddr_en && feat_eff[4];               // NV-DDR only if built, allowed and enabled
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

  logic ls_cpl_pl, ls_dout_pl;                           // one plane slot per die in the slice (v0)
  lun_sched #(.NUM_CE(NUM_CE)) u_sched (
    .clk, .rst_n, .t_wp, .t_wh, .t_rp, .t_reh, .t_whr, .t_wb, .ddr_en(nand_ddr), .t_ddr, .t_cmd, .plane_shift,
    .req_valid(ls_req_valid), .req_ready(ls_req_ready), .req_ce(ls_req_ce),
    .req_row(ls_req_row), .req_len(16'd4096), .req_op(ls_req_op),
    .wr_req(ls_wr_req), .wr_ce(ls_wr_ce), .wr_valid(ls_wr_valid), .wr_ready(ls_wr_ready), .wr_data(ls_wr_data),
    .cpl_valid(ls_cpl_valid), .cpl_ce(ls_cpl_ce), .cpl_pl(ls_cpl_pl), .cpl_op(ls_cpl_op), .cpl_fail(ls_cpl_fail),
    .dout_valid(ls_dout_valid), .dout_data(ls_dout_data), .dout_last(ls_dout_last), .dout_ce(ls_dout_ce), .dout_pl(ls_dout_pl), .ampi_en(feat_eff[5]), .t_poll(16'd0),
    .bus_busy(ls_bus_busy),
    .ce_n, .cle, .ale, .we_n, .re_n, .dq_o, .dq_oe, .dq_i, .rb_n, .dqs_o, .dqs_oe, .dqs_i
  );

  // ---------------- per-die buffers and allocator ----------------
  // Each die owns one 4 KiB buffer, so up to NUM_CE blocks are in flight.
  // ofifo keeps host request order: write data fills, and read data leaves, in
  // that order. NAND requests issue round-robin as buffers become ready.
  typedef enum logic [3:0] {D_FREE, D_FILL, D_PROG_PEND, D_PROG, D_RD_PEND, D_RD, D_RDY,
                            D_ER_PEND, D_ER, D_ALLOC} dst_t;   // D_ALLOC: copy data read, waiting for a page
  localparam int PGW = (PPB > 1) ? $clog2(PPB) : 1;
  localparam int QW  = $clog2(FQD);
  localparam int LW  = $clog2(LBAS);

  dst_t          dst  [NUM_CE];
  logic          dfail[NUM_CE];
  logic          gcb  [NUM_CE];             // buffer busy with a firmware copy
  logic [23:0]   gsrc [NUM_CE];             // copy source row
  logic [12:0]   wptr [NUM_CE];             // bytes sent to the program
  logic [12:0]   rptr [NUM_CE];             // bytes received from the read
  logic [7:0]    bufm [NUM_CE * 4096];
  logic [23:0]   drow [NUM_CE];
  logic [31:0]   dlba [NUM_CE];             // LBA the die's buffer holds

  logic          cval [NUM_CE];             // open block?
  logic [15:0]   cblk [NUM_CE];
  logic [PGW-1:0] cpg [NUM_CE];             // next page in the open block
  logic [15:0]   fq   [NUM_CE][FQD];        // erased blocks from firmware
  logic [QW-1:0] fq_rd[NUM_CE], fq_wr[NUM_CE];
  logic [QW:0]   fq_n [NUM_CE];

  logic [LBAS-1:0] l2v;                     // L2P (in DRAM on the real card; firmware loads it)
  logic [CW-1:0] l2d [LBAS];
  logic [23:0]   l2r [LBAS];

  logic [CW-1:0] ofifo [NUM_CE];
  logic          oer   [NUM_CE];            // entry is an unmapped read (stream 0xFF)
  logic [CW-1:0] of_rd, of_wr;
  logic [CW:0]   of_n;
  logic [10:0]   sidx;                      // dword index of the fill / stream at the fifo head
  logic          op_w;
  logic [CW-1:0] wdie;                      // where the write allocator looks first

  function automatic logic has_space(input logic [CW-1:0] d);
    return cval[d] || (fq_n[d] != '0);
  endfunction
  function automatic logic [23:0] next_row(input logic [CW-1:0] d);
    return cval[d] ? 24'(cblk[d]) * 24'(PPB) + 24'(cpg[d]) : 24'(fq[d][fq_rd[d]]) * 24'(PPB);
  endfunction

  wire  [CW-1:0] head    = ofifo[of_rd];
  wire           head_er = oer[of_rd];
  wire  [LW-1:0] in_lba  = LW'(blk_lba);

  // host write allocator: first die from wdie with a free buffer and space
  logic [CW-1:0] wpick;
  logic          wpick_ok;
  always_comb begin
    wpick = '0; wpick_ok = 1'b0;
    for (int k = NUM_CE - 1; k >= 0; k--) begin
      automatic logic [CW-1:0] d = wdie + CW'(k);
      if (alloc_mask[d] && dst[d] == D_FREE && has_space(d)) begin wpick = d; wpick_ok = 1'b1; end
    end
  end
  for (genvar g = 0; g < NUM_CE; g++) begin : g_full
    assign die_full[g] = !cval[g] && (fq_n[g] == '0);
  end

  wire           rd_mapped = l2v[in_lba];
  wire  [CW-1:0] in_ce   = blk_op ? wpick : l2d[in_lba];
  wire           fifo_ok = (of_n < (CW+1)'(NUM_CE));
  assign blk_req_ready = fifo_ok && (blk_op ? wpick_ok : (!rd_mapped || dst[in_ce] == D_FREE));
  wire           push    = blk_req_valid && blk_req_ready;
  wire           host_takes = push && (blk_op || rd_mapped);     // host reserves die in_ce

  assign fw_cmd_ready  = (dst[fw_cmd_die] == D_FREE) && !(host_takes && in_ce == fw_cmd_die);
  assign fw_free_ready = (fq_n[fw_free_die] < (QW+1)'(FQD));

  // round-robin pick of a die waiting to issue
  logic [CW-1:0] rr, pick;
  logic          pick_ok;
  always_comb begin
    pick = '0; pick_ok = 1'b0;
    for (int k = NUM_CE - 1; k >= 0; k--) begin
      automatic logic [CW-1:0] d = rr + CW'(k);
      if (dst[d] == D_PROG_PEND || dst[d] == D_RD_PEND || dst[d] == D_ER_PEND) begin
        pick = d; pick_ok = 1'b1;
      end
    end
  end
  assign ls_req_valid = pick_ok;
  assign ls_req_ce    = pick;
  assign ls_req_row   = drow[pick];
  assign ls_req_op    = (dst[pick] == D_PROG_PEND) ? 2'd1 : (dst[pick] == D_ER_PEND) ? 2'd2 : 2'd0;

  // program data straight from the die's buffer
  assign ls_wr_valid = ls_wr_req && (dst[ls_wr_ce] == D_PROG) && (wptr[ls_wr_ce] < 13'd4096);
  assign ls_wr_data  = bufm[{ls_wr_ce, wptr[ls_wr_ce][11:0]}];

  // read data to the host, in request order
  assign blk_rvalid = !op_w && (of_n != '0) && (head_er || dst[head] == D_RDY);
  assign blk_rdata  = head_er ? 32'hFFFF_FFFF :
                      {bufm[{head, sidx[9:0], 2'd3}], bufm[{head, sidx[9:0], 2'd2}],
                       bufm[{head, sidx[9:0], 2'd1}], bufm[{head, sidx[9:0], 2'd0}]};

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      for (int i = 0; i < NUM_CE; i++) begin
        dst[i] <= D_FREE; dfail[i] <= 1'b0; gcb[i] <= 1'b0; gsrc[i] <= '0;
        wptr[i] <= '0; rptr[i] <= '0; drow[i] <= '0; dlba[i] <= '0;
        cval[i] <= 1'b0; cblk[i] <= '0; cpg[i] <= '0; fq_rd[i] <= '0; fq_wr[i] <= '0; fq_n[i] <= '0;
        ofifo[i] <= '0; oer[i] <= 1'b0;
      end
      l2v <= '0;                                            // l2d/l2r need no reset: l2v guards them
      of_rd <= '0; of_wr <= '0; of_n <= '0; sidx <= '0; op_w <= 1'b0; rr <= '0; wdie <= '0;
      blk_done <= 1'b0; blk_fail <= 1'b0;
      map_upd <= 1'b0; map_lba <= '0; map_die <= '0; map_row <= '0;
      map_old_valid <= 1'b0; map_old_die <= '0; map_old_row <= '0;
      fw_cpl_valid <= 1'b0; fw_cpl_op <= 1'b0; fw_cpl_fail <= 1'b0; fw_cpl_stale <= 1'b0;
    end else begin
      automatic logic pop = 1'b0;
      automatic logic [NUM_CE-1:0] qpop = '0, qpush = '0;
      automatic logic         al_en = 1'b0;                 // at most one allocation per cycle
      automatic logic [CW-1:0] al_d = '0;
      blk_done <= 1'b0; blk_fail <= 1'b0; map_upd <= 1'b0; fw_cpl_valid <= 1'b0;

      // ---- host request: reserve a buffer ----
      if (push) begin
        ofifo[of_wr] <= in_ce; oer[of_wr] <= !blk_op && !rd_mapped; of_wr <= of_wr + 1'b1;
        op_w <= blk_op;
        if (blk_op) begin                                   // write: next free page of wpick
          dst[in_ce] <= D_FILL; drow[in_ce] <= next_row(in_ce); dlba[in_ce] <= blk_lba;
          al_en = 1'b1; al_d = in_ce; wdie <= in_ce + 1'b1;
        end else if (rd_mapped) begin                       // read: where the table says
          dst[in_ce] <= D_RD_PEND; drow[in_ce] <= l2r[in_lba];
        end
      end

      // ---- firmware command: reserve the named die's buffer ----
      if (fw_cmd_valid && fw_cmd_ready) begin
        drow[fw_cmd_die] <= fw_cmd_op ? 24'(fw_cmd_row / 24'(PPB)) * 24'(PPB) : fw_cmd_row;
        dst[fw_cmd_die]  <= fw_cmd_op ? D_ER_PEND : D_RD_PEND;
        gcb[fw_cmd_die]  <= !fw_cmd_op;
        gsrc[fw_cmd_die] <= fw_cmd_row; dlba[fw_cmd_die] <= fw_cmd_lba;
      end
      if (fw_free_valid && fw_free_ready) begin
        fq[fw_free_die][fq_wr[fw_free_die]] <= fw_free_blk;
        fq_wr[fw_free_die] <= fq_wr[fw_free_die] + 1'b1;
        qpush[fw_free_die] = 1'b1;
      end

      // ---- host data in / out ----
      if (blk_wvalid) begin
        bufm[{head, sidx[9:0], 2'd0}] <= blk_wdata[7:0];
        bufm[{head, sidx[9:0], 2'd1}] <= blk_wdata[15:8];
        bufm[{head, sidx[9:0], 2'd2}] <= blk_wdata[23:16];
        bufm[{head, sidx[9:0], 2'd3}] <= blk_wdata[31:24];
        if (sidx == 11'd1023) begin sidx <= '0; dst[head] <= D_PROG_PEND; pop = 1'b1; end
        else sidx <= sidx + 1;
      end
      if (blk_rvalid && blk_rready) begin
        if (sidx == 11'd1023) begin
          sidx <= '0; pop = 1'b1;
          if (!head_er) dst[head] <= D_FREE;
          blk_done <= 1'b1; blk_fail <= !head_er && dfail[head];
        end else sidx <= sidx + 1;
      end

      // ---- NAND side ----
      if (ls_req_valid && ls_req_ready) begin
        dst[pick] <= (dst[pick] == D_PROG_PEND) ? D_PROG : (dst[pick] == D_ER_PEND) ? D_ER : D_RD;
        wptr[pick] <= '0; rptr[pick] <= '0;
        rr <= pick + 1'b1;
      end
      if (ls_wr_valid && ls_wr_ready) wptr[ls_wr_ce] <= wptr[ls_wr_ce] + 1;
      if (ls_dout_valid) begin
        bufm[{ls_dout_ce, rptr[ls_dout_ce][11:0]}] <= ls_dout_data;
        rptr[ls_dout_ce] <= rptr[ls_dout_ce] + 1;
      end

      if (ls_cpl_valid) begin
        automatic logic [CW-1:0] d = ls_cpl_ce;
        automatic logic [LW-1:0] a = LW'(dlba[d]);
        case (dst[d])
          D_PROG: begin
            dst[d] <= D_FREE; gcb[d] <= 1'b0;
            if (gcb[d]) begin                               // GC copy landed
              automatic logic still = l2v[a] && l2d[a] == d && l2r[a] == gsrc[d];
              fw_cpl_valid <= 1'b1; fw_cpl_op <= 1'b0; fw_cpl_fail <= ls_cpl_fail;
              fw_cpl_stale <= !ls_cpl_fail && !still;
              if (!ls_cpl_fail && still) begin
                l2d[a] <= d; l2r[a] <= drow[d];
                map_upd <= 1'b1; map_lba <= dlba[d]; map_die <= d; map_row <= drow[d];
                map_old_valid <= 1'b1; map_old_die <= d; map_old_row <= gsrc[d];
              end
            end else begin                                  // host write landed
              blk_done <= 1'b1; blk_fail <= ls_cpl_fail;
              if (!ls_cpl_fail) begin
                l2v[a] <= 1'b1; l2d[a] <= d; l2r[a] <= drow[d];
                map_upd <= 1'b1; map_lba <= dlba[d]; map_die <= d; map_row <= drow[d];
                map_old_valid <= l2v[a]; map_old_die <= l2d[a]; map_old_row <= l2r[a];
              end
            end
          end
          D_RD: if (gcb[d]) begin                           // GC source read: program it nearby
            if (ls_cpl_fail) begin
              dst[d] <= D_FREE; gcb[d] <= 1'b0;
              fw_cpl_valid <= 1'b1; fw_cpl_op <= 1'b0; fw_cpl_fail <= 1'b1; fw_cpl_stale <= 1'b0;
            end else dst[d] <= D_ALLOC;
          end else begin                                    // host read: data waits for the host
            dst[d] <= D_RDY; dfail[d] <= ls_cpl_fail;
          end
          D_ER: begin
            dst[d] <= D_FREE;
            fw_cpl_valid <= 1'b1; fw_cpl_op <= 1'b1; fw_cpl_fail <= ls_cpl_fail; fw_cpl_stale <= 1'b0;
          end
          default: ;
        endcase
      end

      // ---- a GC copy waiting for a page gets one when the host isn't allocating ----
      if (!al_en && !ls_cpl_valid) begin                  // (keeps fw_cpl to one event a cycle)
        automatic logic found = 1'b0;
        for (int i = 0; i < NUM_CE; i++) begin
          if (!found && dst[i] == D_ALLOC) begin
            found = 1'b1;
            if (has_space(CW'(i))) begin
              dst[i] <= D_PROG_PEND; drow[i] <= next_row(CW'(i)); al_en = 1'b1; al_d = CW'(i);
            end else begin                                  // no free page on this die
              dst[i] <= D_FREE; gcb[i] <= 1'b0;
              fw_cpl_valid <= 1'b1; fw_cpl_op <= 1'b0; fw_cpl_fail <= 1'b1; fw_cpl_stale <= 1'b0;
            end
          end
        end
      end

      // ---- allocator: advance the die that just took a page ----
      if (al_en) begin
        if (cval[al_d]) begin
          if (cpg[al_d] == PGW'(PPB - 1)) cval[al_d] <= 1'b0;
          cpg[al_d] <= cpg[al_d] + 1'b1;
        end else begin                                      // open the next queued block
          cblk[al_d] <= fq[al_d][fq_rd[al_d]]; fq_rd[al_d] <= fq_rd[al_d] + 1'b1;
          qpop[al_d] = 1'b1;
          cpg[al_d] <= PGW'(1); cval[al_d] <= (PPB > 1);
        end
      end
      for (int i = 0; i < NUM_CE; i++)
        fq_n[i] <= fq_n[i] + (QW+1)'(qpush[i]) - (QW+1)'(qpop[i]);

      if (pop) of_rd <= of_rd + 1'b1;
      of_n <= of_n + (CW+1)'(push) - (CW+1)'(pop);
    end
  end

  logic unused_ok;
  assign unused_ok = &{1'b0, ls_dout_last, ls_cpl_op, ls_bus_busy, ls_cpl_pl, ls_dout_pl};

endmodule
