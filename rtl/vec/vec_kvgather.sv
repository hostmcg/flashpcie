// vec_kvgather.sv - near-flash vector engine F3: KV-cache gather / scatter
// (R5 v0, spec S6)
//
// Paged attention keeps a sequence's KV cache in fixed-size pages scattered
// over the device. The host loads a block table (logical page i -> media LBA)
// and issues one command:
//   GATHER  (cmd_dir=0): read pages 0..n-1 from their LBAs and DMA page i to
//           host address base + i*PAGE, so the GPU sees one contiguous buffer.
//   SCATTER (cmd_dir=1): DMA host page i from base + i*PAGE and write it to
//           its LBA.
// Up to MAXOUT media requests are in flight, so dies work in parallel. Read
// data may come back out of order and interleaved between pages (each beat is
// tagged); every beat goes straight to its host address, so no reorder buffer
// is needed. Scatter streams one page at a time from the host, but the
// programs overlap on the media side.
//
// Page size is runtime: cfg_page_shift = log2(beats per page), 32-byte beats
// (9 for 16 KiB). FP8 inline (vec_fp8 on the stream) is v1: it needs an
// on-media layout for codes + scales (decision noted in S6).

module vec_kvgather #(
  parameter int TBL    = 64,                    // block-table entries (pages per command)
  parameter int MAXOUT = 8,                     // media requests in flight
  parameter int TW     = $clog2(MAXOUT)
) (
  input  logic          clk,
  input  logic          rst_n,
  input  logic [3:0]    cfg_page_shift,         // log2(32-byte beats per page)

  // block table load
  input  logic          tbl_we,
  input  logic [$clog2(TBL)-1:0] tbl_idx,
  input  logic [31:0]   tbl_lba,

  // command
  input  logic          cmd_valid,
  output logic          cmd_ready,
  input  logic          cmd_dir,                // 0 gather, 1 scatter
  input  logic [$clog2(TBL):0] cmd_npages,
  input  logic [63:0]   cmd_base,
  output logic          done,                   // pulse when every page is finished
  output logic          done_err,               // a media read or write failed

  // media requests
  output logic          mreq_valid,
  input  logic          mreq_ready,
  output logic          mreq_write,
  output logic [31:0]   mreq_lba,
  output logic [TW-1:0] mreq_tag,

  // media read data (gather), tagged, any order
  input  logic          mrd_valid,
  output logic          mrd_ready,
  input  logic [TW-1:0] mrd_tag,
  input  logic [255:0]  mrd_data,
  input  logic          mrd_last,               // last beat of that tag's page
  input  logic          mrd_fail,               // with mrd_last

  // media write data (scatter), in request order, and completions
  output logic          mwr_valid,
  input  logic          mwr_ready,
  output logic [255:0]  mwr_data,
  output logic          mwr_last,
  input  logic          mcpl_valid,
  input  logic [TW-1:0] mcpl_tag,
  input  logic          mcpl_fail,

  // host DMA: write (gather) and read (scatter)
  output logic          dma_wvalid,
  input  logic          dma_wready,
  output logic [63:0]   dma_waddr,
  output logic [255:0]  dma_wdata,
  output logic          dma_rvalid,             // read request: one page
  input  logic          dma_rready,
  output logic [63:0]   dma_raddr,
  output logic [31:0]   dma_rlen,               // bytes
  input  logic          dma_rdvalid,            // read data, in order
  output logic          dma_rdready,
  input  logic [255:0]  dma_rdata
);
  logic [31:0]   tbl [TBL];
  always_ff @(posedge clk) if (tbl_we) tbl[tbl_idx] <= tbl_lba;

  // ---------------- command state ----------------
  logic          busy, dir, err;
  logic [63:0]   base;
  logic [$clog2(TBL):0] npages, issued, finished;
  logic [MAXOUT-1:0]    tag_busy;
  logic [$clog2(TBL)-1:0] tag_page [MAXOUT];   // page index each tag carries
  logic [15:0]   tag_beat [MAXOUT];             // gather: next beat of that page

  // free tag (lowest)
  logic [TW-1:0] ftag;
  logic          ftag_ok;
  always_comb begin
    ftag = '0; ftag_ok = 1'b0;
    for (int t = MAXOUT - 1; t >= 0; t--) if (!tag_busy[t]) begin ftag = TW'(t); ftag_ok = 1'b1; end
  end

  // scatter: one page streams from host to media at a time
  logic          sc_active;                     // a page is streaming
  logic          sc_req_sent;                   // its DMA read request was accepted
  logic [$clog2(TBL)-1:0] sc_page;
  logic [15:0]   sc_beat;
  wire  [15:0]   page_beats = 16'd1 << cfg_page_shift;
  wire  [31:0]   page_bytes = 32'd32 << cfg_page_shift;

  // gather issues requests as tags free up; scatter issues the next page's
  // write request only when the previous page has finished streaming
  wire can_issue = busy && (issued < npages) && ftag_ok && (!dir || !sc_active);
  assign mreq_valid = can_issue;
  assign mreq_write = dir;
  assign mreq_lba   = tbl[issued[$clog2(TBL)-1:0]];
  assign mreq_tag   = ftag;
  assign cmd_ready  = !busy;

  // gather data path: each beat straight to its host address
  wire [63:0] g_addr = base + (64'(tag_page[mrd_tag]) << (cfg_page_shift + 4'd5))
                            + (64'(tag_beat[mrd_tag]) << 5);
  assign mrd_ready = !dma_wvalid || dma_wready;

  // scatter data path: host read data -> media write data
  assign dma_rvalid  = busy && dir && sc_active && !sc_req_sent;
  assign dma_raddr   = base + (64'(sc_page) << (cfg_page_shift + 4'd5));
  assign dma_rlen    = page_bytes;
  assign mwr_valid   = busy && dir && sc_active && sc_req_sent && dma_rdvalid;
  assign mwr_data    = dma_rdata;
  assign mwr_last    = (sc_beat == page_beats - 16'd1);
  assign dma_rdready = busy && dir && sc_active && sc_req_sent && mwr_ready;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      busy <= 1'b0; dir <= 1'b0; err <= 1'b0; base <= '0; npages <= '0; issued <= '0; finished <= '0;
      tag_busy <= '0; sc_active <= 1'b0; sc_req_sent <= 1'b0; sc_page <= '0; sc_beat <= '0;
      for (int t = 0; t < MAXOUT; t++) begin tag_page[t] <= '0; tag_beat[t] <= '0; end
      dma_wvalid <= 1'b0; dma_waddr <= '0; dma_wdata <= '0; done <= 1'b0; done_err <= 1'b0;
    end else begin
      automatic logic [MAXOUT-1:0] tb = tag_busy;
      automatic logic [$clog2(TBL):0] fin = finished;
      done <= 1'b0;
      if (dma_wvalid && dma_wready) dma_wvalid <= 1'b0;

      if (cmd_valid && cmd_ready) begin
        busy <= 1'b1; dir <= cmd_dir; base <= cmd_base; npages <= cmd_npages;
        issued <= '0; fin = '0; err <= 1'b0;
      end

      if (mreq_valid && mreq_ready) begin
        tb[ftag] = 1'b1;
        tag_page[ftag] <= issued[$clog2(TBL)-1:0]; tag_beat[ftag] <= '0;
        issued <= issued + 1'b1;
        if (dir) begin
          sc_active <= 1'b1; sc_req_sent <= 1'b0;
          sc_page <= issued[$clog2(TBL)-1:0]; sc_beat <= '0;
        end
      end

      // gather: forward a tagged beat to the host
      if (busy && !dir && mrd_valid && mrd_ready) begin
        dma_wvalid <= 1'b1; dma_waddr <= g_addr; dma_wdata <= mrd_data;
        tag_beat[mrd_tag] <= tag_beat[mrd_tag] + 16'd1;
        if (mrd_last) begin
          tb[mrd_tag] = 1'b0; fin = fin + 1'b1;
          if (mrd_fail) err <= 1'b1;
        end
      end

      // scatter: host page streams into the media write
      if (dma_rvalid && dma_rready) sc_req_sent <= 1'b1;
      if (mwr_valid && mwr_ready) begin
        sc_beat <= sc_beat + 16'd1;
        if (mwr_last) sc_active <= 1'b0;
      end
      if (busy && dir && mcpl_valid) begin
        tb[mcpl_tag] = 1'b0; fin = fin + 1'b1;
        if (mcpl_fail) err <= 1'b1;
      end

      tag_busy <= tb; finished <= fin;
      // finished (registered) counts pages whose last beat has been handed to the
      // DMA register or whose program completed; wait for that register to drain
      if (busy && finished == npages && !dma_wvalid) begin
        busy <= 1'b0; done <= 1'b1; done_err <= err;
      end
    end
  end

endmodule
