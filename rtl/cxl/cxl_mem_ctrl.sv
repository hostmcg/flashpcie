// cxl_mem_ctrl.sv - CXL.mem (Type 3) memory mode: flash behind a DRAM page cache (spec S17, M1 s6)
//
// The host sees a byte-addressable memory region (an HDM range). Each 64-byte
// CXL.mem request is decoded to a device physical address (DPA) and served
// from a page cache held in the card's DRAM. A miss evicts a page (writing it
// back to flash if dirty), fills the page from flash, then serves the request.
//
// This block is the device-side back end only. The CXL link, transaction and
// CXL.io layers come from the vendor CXL IP (Versal Premium Gen 2 or Agilex 7
// R-tile hard IP); Agilex 5 has none, so on the stage-0/1 board this block is
// simulation-only. The M2S/S2M ports below are a simplified view of the CXL.mem
// channels:
//   M2S Req/RwD -> m2s_*  (MemRd, MemWr full line, MemWrPtl with byte enables)
//   S2M DRS     -> drs_*  (data response, with poison)
//   S2M NDR     -> ndr_*  (no-data response, Cmp for writes)
//
// v0 is blocking: one request at a time (a miss stalls the next request). The
// v1 plan (S17 s5) adds miss-status registers so hits proceed under misses.
// Cache: WAYS-way set associative, PAGE_LINES x 64 B pages, round-robin victim.
// Tags live in registers here; at full size they go to block RAM or DRAM (S17 s3).
// cfg_flush walks the cache and writes back every dirty page: this is the hook
// for CXL Global Persistent Flush and for the power-fail path (PLP, S7).

module cxl_mem_ctrl #(
  parameter int SETS       = 4,                 // power of two, at least 2
  parameter int WAYS       = 2,                 // power of two, at least 2
  parameter int PAGE_LINES = 4,                 // 64-byte lines per cache page (64 for 4 KiB), power of two
  parameter int DPA_LINE_W = 34,                // DPA space in lines (2^34 x 64 B = 1 TiB)
  localparam int SET_W  = (SETS > 1) ? $clog2(SETS) : 1,
  localparam int WAY_W  = (WAYS > 1) ? $clog2(WAYS) : 1,
  localparam int PL_W   = (PAGE_LINES > 1) ? $clog2(PAGE_LINES) : 1,
  localparam int SLOTS  = SETS * WAYS,
  localparam int SLOT_W = (SLOTS > 1) ? $clog2(SLOTS) : 1,
  localparam int PAGE_W = DPA_LINE_W - PL_W,    // DPA page number width
  localparam int TAG_W  = PAGE_W - SET_W
) (
  input  logic         clk,
  input  logic         rst_n,

  // configuration (HDM decoder + feature gate from S11)
  input  logic         cfg_enable,
  input  logic [51:0]  cfg_hdm_base,           // host physical address of DPA 0, 64-byte aligned
  input  logic [51:0]  cfg_hdm_size,           // bytes
  input  logic         cfg_flush,              // pulse: write back every dirty page
  output logic         flush_done,             // pulse when the flush walk ends

  // M2S request (MemRd / MemWr / MemWrPtl)
  input  logic         m2s_valid,
  output logic         m2s_ready,
  input  logic         m2s_write,
  input  logic [51:0]  m2s_addr,               // host physical address, 64-byte aligned
  input  logic [15:0]  m2s_tag,
  input  logic [511:0] m2s_data,
  input  logic [63:0]  m2s_be,                 // byte enables (all ones for a full MemWr)

  // S2M data response (reads)
  output logic         drs_valid,
  input  logic         drs_ready,
  output logic [15:0]  drs_tag,
  output logic [511:0] drs_data,
  output logic         drs_poison,

  // S2M no-data response (write completion)
  output logic         ndr_valid,
  input  logic         ndr_ready,
  output logic [15:0]  ndr_tag,

  // DRAM port (line addressed, one request at a time; write is posted)
  output logic         dram_req_valid,
  input  logic         dram_req_ready,
  output logic         dram_req_write,
  output logic [SLOT_W+PL_W-1:0] dram_req_line,
  output logic [511:0] dram_req_wdata,
  output logic [63:0]  dram_req_wbe,
  input  logic         dram_rsp_valid,
  input  logic [511:0] dram_rsp_rdata,

  // flash page port (to the FTL / NAND path)
  output logic         fl_req_valid,
  input  logic         fl_req_ready,
  output logic         fl_req_write,
  output logic [PAGE_W-1:0] fl_req_page,
  input  logic         fl_rd_valid,            // fill data, PAGE_LINES beats in order
  output logic         fl_rd_ready,
  input  logic [511:0] fl_rd_data,
  input  logic         fl_rd_last,
  input  logic         fl_rd_fail,             // with fl_rd_last: page read failed
  output logic         fl_wr_valid,            // write-back data, PAGE_LINES beats in order
  input  logic         fl_wr_ready,
  output logic [511:0] fl_wr_data,
  output logic         fl_wr_last,
  input  logic         fl_cpl_valid,           // write-back completion
  input  logic         fl_cpl_fail,

  // statistics
  output logic [31:0]  st_hit,
  output logic [31:0]  st_miss,
  output logic [31:0]  st_wb,
  output logic [31:0]  st_err                  // out-of-range or disabled accesses, failed fills, failed write-backs
);

  typedef enum logic [4:0] {
    S_IDLE, S_LOOKUP, S_WB_REQ, S_WB_RD, S_WB_RDW, S_WB_SEND, S_WB_CPL, S_FILL_REQ, S_FILL_DATA, S_FILL_WR,
    S_DRAM_RD, S_DRAM_RDW, S_DRAM_WR, S_RESP_DRS, S_RESP_NDR, S_FLUSH_SCAN
  } state_t;
  state_t st;

  // tag store
  logic [TAG_W-1:0] tag_q   [SLOTS];
  logic             valid_q [SLOTS];
  logic             dirty_q [SLOTS];
  logic [WAY_W-1:0] rr_q    [SETS];

  // current request
  logic         r_write;
  logic [15:0]  r_tag;
  logic [511:0] r_data;
  logic [63:0]  r_be;
  logic [PAGE_W-1:0] r_page;
  logic [PL_W-1:0]   r_off;
  logic [SET_W-1:0]  r_set;
  logic [SLOT_W-1:0] r_slot;                    // slot that holds (or will hold) the page
  logic         r_err;                          // complete with an error response
  logic         in_flush;                       // write-back belongs to a flush walk
  logic         flush_pend;                     // cfg_flush seen, walk not started yet
  logic [SLOT_W:0]   fl_slot;                   // flush walk position
  logic [PL_W:0]     beat;
  logic [511:0] buf_q;

  // decode of the incoming request
  logic [51:0] dpa_b;
  logic        in_range;
  assign dpa_b    = m2s_addr - cfg_hdm_base;
  assign in_range = cfg_enable && (m2s_addr >= cfg_hdm_base) && (dpa_b < cfg_hdm_size) &&
                    ((dpa_b >> 6) < (52'd1 << DPA_LINE_W));

  // lookup in the current set
  logic             hit;
  logic [WAY_W-1:0] hit_way;
  always_comb begin
    hit = 1'b0;
    hit_way = '0;
    for (int w = 0; w < WAYS; w++) begin
      if (valid_q[{r_set, WAY_W'(w)}] && tag_q[{r_set, WAY_W'(w)}] == r_page[PAGE_W-1:SET_W]) begin
        hit = 1'b1;
        hit_way = WAY_W'(w);
      end
    end
  end

  function automatic logic [PAGE_W-1:0] slot_page(input logic [SLOT_W-1:0] s);
    return {tag_q[s], s[SLOT_W-1:WAY_W]};          // slot = {set, way}
  endfunction

  assign m2s_ready = (st == S_IDLE) && !cfg_flush && !flush_pend;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      st <= S_IDLE;
      for (int i = 0; i < SLOTS; i++) begin
        valid_q[i] <= 1'b0;
        dirty_q[i] <= 1'b0;
        tag_q[i]   <= '0;
      end
      for (int i = 0; i < SETS; i++) rr_q[i] <= '0;
      {r_write, r_tag, r_data, r_be, r_page, r_off, r_set, r_slot, r_err} <= '0;
      in_flush <= 1'b0;
      flush_pend <= 1'b0;
      fl_slot  <= '0;
      beat     <= '0;
      buf_q    <= '0;
      flush_done <= 1'b0;
      st_hit <= '0; st_miss <= '0; st_wb <= '0; st_err <= '0;
    end else begin
      flush_done <= 1'b0;
      if (cfg_flush) flush_pend <= 1'b1;
      case (st)
        S_IDLE: begin
          if (cfg_flush || flush_pend) begin
            flush_pend <= 1'b0;
            in_flush <= 1'b1;
            fl_slot  <= '0;
            st       <= S_FLUSH_SCAN;
          end else if (m2s_valid) begin
            r_write  <= m2s_write;
            r_tag    <= m2s_tag;
            r_data   <= m2s_data;
            r_be     <= m2s_be;
            r_page   <= PAGE_W'(dpa_b >> (6 + PL_W));
            r_off    <= PL_W'(dpa_b >> 6);
            r_set    <= SET_W'(dpa_b >> (6 + PL_W));
            if (!in_range) begin
              r_err  <= 1'b1;
              st_err <= st_err + 1;
              st     <= m2s_write ? S_RESP_NDR : S_RESP_DRS;
            end else begin
              r_err <= 1'b0;
              st    <= S_LOOKUP;
            end
          end
        end

        S_LOOKUP: begin
          if (hit) begin
            r_slot <= {r_set, hit_way};
            st_hit <= st_hit + 1;
            st     <= r_write ? S_DRAM_WR : S_DRAM_RD;
          end else begin
            r_slot  <= {r_set, rr_q[r_set]};
            st_miss <= st_miss + 1;
            if (valid_q[{r_set, rr_q[r_set]}] && dirty_q[{r_set, rr_q[r_set]}])
              st <= S_WB_REQ;
            else
              st <= S_FILL_REQ;
          end
        end

        // ---- write-back of r_slot (miss eviction or flush) ----
        S_WB_REQ: if (fl_req_ready) begin
          beat <= '0;
          st   <= S_WB_RD;
        end
        S_WB_RD:   if (dram_req_ready) st <= S_WB_RDW;
        S_WB_RDW:  if (dram_rsp_valid) begin
          buf_q <= dram_rsp_rdata;
          st    <= S_WB_SEND;
        end
        S_WB_SEND: if (fl_wr_ready) begin
          if (beat == (PL_W+1)'(PAGE_LINES - 1)) st <= S_WB_CPL;
          else begin
            beat <= beat + 1;
            st   <= S_WB_RD;
          end
        end
        S_WB_CPL: if (fl_cpl_valid) begin
          st_wb <= st_wb + 1;
          if (fl_cpl_fail) st_err <= st_err + 1;
          dirty_q[r_slot] <= 1'b0;
          if (in_flush) begin
            fl_slot <= fl_slot + 1;
            st      <= S_FLUSH_SCAN;
          end else
            st <= S_FILL_REQ;
        end

        // ---- fill r_slot with r_page ----
        S_FILL_REQ: if (fl_req_ready) begin
          valid_q[r_slot] <= 1'b0;
          dirty_q[r_slot] <= 1'b0;
          beat <= '0;
          st   <= S_FILL_DATA;
        end
        S_FILL_DATA: if (fl_rd_valid) begin
          buf_q <= fl_rd_data;
          if (fl_rd_last && fl_rd_fail) begin
            r_err    <= 1'b1;
            st_err   <= st_err + 1;
            st       <= r_write ? S_RESP_NDR : S_RESP_DRS;
          end else
            st <= S_FILL_WR;
        end
        S_FILL_WR: if (dram_req_ready) begin
          if (beat == (PL_W+1)'(PAGE_LINES - 1)) begin
            valid_q[r_slot] <= 1'b1;
            tag_q[r_slot]   <= r_page[PAGE_W-1:SET_W];
            rr_q[r_set]     <= rr_q[r_set] + 1;
            st              <= r_write ? S_DRAM_WR : S_DRAM_RD;
          end else begin
            beat <= beat + 1;
            st   <= S_FILL_DATA;
          end
        end

        // ---- serve from DRAM ----
        S_DRAM_RD:  if (dram_req_ready) st <= S_DRAM_RDW;
        S_DRAM_RDW: if (dram_rsp_valid) begin
          buf_q <= dram_rsp_rdata;
          st    <= S_RESP_DRS;
        end
        S_DRAM_WR: if (dram_req_ready) begin
          dirty_q[r_slot] <= 1'b1;
          st <= S_RESP_NDR;
        end

        S_RESP_DRS: if (drs_ready) st <= S_IDLE;
        S_RESP_NDR: if (ndr_ready) st <= S_IDLE;

        // ---- flush walk ----
        S_FLUSH_SCAN: begin
          if (fl_slot == (SLOT_W+1)'(SLOTS)) begin
            in_flush   <= 1'b0;
            flush_done <= 1'b1;
            st         <= S_IDLE;
          end else if (valid_q[SLOT_W'(fl_slot)] && dirty_q[SLOT_W'(fl_slot)]) begin
            r_slot <= SLOT_W'(fl_slot);
            st     <= S_WB_REQ;
          end else
            fl_slot <= fl_slot + 1;
        end
        default: st <= S_IDLE;
      endcase
    end
  end

  // ---- outputs ----
  logic [SLOT_W+PL_W-1:0] line_req, line_wb, line_fill;
  assign line_req  = {r_slot, r_off};
  assign line_wb   = {r_slot, beat[PL_W-1:0]};
  assign line_fill = {r_slot, beat[PL_W-1:0]};

  always_comb begin
    dram_req_valid = 1'b0;
    dram_req_write = 1'b0;
    dram_req_line  = line_req;
    dram_req_wdata = r_data;
    dram_req_wbe   = r_be;
    case (st)
      S_WB_RD:   begin dram_req_valid = 1'b1; dram_req_line = line_wb; end
      S_FILL_WR: begin dram_req_valid = 1'b1; dram_req_write = 1'b1; dram_req_line = line_fill;
                       dram_req_wdata = buf_q; dram_req_wbe = '1; end
      S_DRAM_RD: begin dram_req_valid = 1'b1; end
      S_DRAM_WR: begin dram_req_valid = 1'b1; dram_req_write = 1'b1; end
      default: ;
    endcase
  end

  assign fl_req_valid = (st == S_WB_REQ) || (st == S_FILL_REQ);
  assign fl_req_write = (st == S_WB_REQ);
  assign fl_req_page  = (st == S_WB_REQ) ? slot_page(r_slot) : r_page;
  assign fl_rd_ready  = (st == S_FILL_DATA);
  assign fl_wr_valid  = (st == S_WB_SEND);
  assign fl_wr_data   = buf_q;
  assign fl_wr_last   = (st == S_WB_SEND) && (beat == (PL_W+1)'(PAGE_LINES - 1));

  assign drs_valid  = (st == S_RESP_DRS);
  assign drs_tag    = r_tag;
  assign drs_data   = r_err ? '0 : buf_q;
  assign drs_poison = r_err;
  assign ndr_valid  = (st == S_RESP_NDR);
  assign ndr_tag    = r_tag;

endmodule
