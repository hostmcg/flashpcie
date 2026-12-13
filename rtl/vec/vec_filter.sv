// vec_filter.sv - near-flash vector engine F1: predicate filter (R5 v0, spec S6)
//
// Streams fixed-width 32-bit records (a column: int32 or fp32), LANES per
// beat, and evaluates up to 4 predicates per record, combined with AND or OR.
// Output, per cfg_mode:
//   0 SELECT: the matching records, compacted into full LANES-wide beats
//             (the last beat may be partial: out_count says how many lanes).
//   1 BITMAP: one bit per input record (bit i of the stream = record i),
//             packed 32 records per output lane, LANES*32 records per beat.
// Counters: records seen and records matched since the last start.
//
// Comparisons are on an order-preserving key: int32 flips the sign bit;
// fp32 flips all bits of negatives and the sign bit of positives, so
// -0.0 < +0.0 and NaNs sort beyond +/-inf (documented, not IEEE semantics).
// int64 records are v1.
//
// Throughput: one input beat per cycle (LANES*4 bytes/clk: 8 lanes at 400 MHz =
// 12.8 GB/s), except one extra cycle at the end of a SELECT stream to flush.

module vec_filter #(
  parameter int LANES = 8
) (
  input  logic                  clk,
  input  logic                  rst_n,

  // configuration (hold stable while a stream runs)
  input  logic                  cfg_fp32,       // 0 int32, 1 fp32
  input  logic                  cfg_mode,       // 0 SELECT, 1 BITMAP
  input  logic                  cfg_or,         // combine enabled predicates: 0 AND, 1 OR
  input  logic [4*3-1:0]        cfg_op,         // 4 predicates x {0 off, 1 EQ, 2 NE, 3 LT, 4 LE, 5 GT, 6 GE, 7 RANGE [lo, hi]}
  input  logic [4*32-1:0]       cfg_lo,         // operand per predicate (RANGE: low bound)
  input  logic [4*32-1:0]       cfg_hi,         // RANGE: high bound per predicate
  input  logic                  start,          // clear counters and bitmap/compaction state

  // record stream in
  input  logic                  in_valid,
  output logic                  in_ready,
  input  logic [LANES*32-1:0]   in_data,
  input  logic [$clog2(LANES):0] in_count,      // valid lanes in this beat (LANES except the last)
  input  logic                  in_last,

  // results out
  output logic                  out_valid,
  input  logic                  out_ready,
  output logic [LANES*32-1:0]   out_data,
  output logic [$clog2(LANES):0] out_count,     // valid lanes in this beat
  output logic                  out_last,

  output logic [47:0]           cnt_records,
  output logic [47:0]           cnt_matches
);
  localparam int LW = $clog2(LANES);

  // ---------------- predicate evaluation (combinational, per lane) ----------------
  function automatic logic [31:0] okey(input logic [31:0] v, input logic fp);
    if (!fp)        return v ^ 32'h8000_0000;
    else if (v[31]) return ~v;
    else            return v ^ 32'h8000_0000;
  endfunction

  function automatic logic pred(input logic [2:0] op, input logic [31:0] k,
                                input logic [31:0] lo, input logic [31:0] hi);
    case (op)
      3'd1: return k == lo;
      3'd2: return k != lo;
      3'd3: return k <  lo;
      3'd4: return k <= lo;
      3'd5: return k >  lo;
      3'd6: return k >= lo;
      3'd7: return (k >= lo) && (k <= hi);
      default: return 1'b0;
    endcase
  endfunction

  logic [31:0]     klo [4], khi [4];
  logic [2:0]      op [4];
  logic            any_on;
  always_comb begin
    any_on = 1'b0;
    for (int p = 0; p < 4; p++) begin
      op[p]  = cfg_op[p*3 +: 3];
      klo[p] = okey(cfg_lo[p*32 +: 32], cfg_fp32);
      khi[p] = okey(cfg_hi[p*32 +: 32], cfg_fp32);
      if (op[p] != 3'd0) any_on = 1'b1;
    end
  end

  logic [LANES-1:0] hit;
  always_comb begin
    for (int l = 0; l < LANES; l++) begin
      automatic logic [31:0] k = okey(in_data[l*32 +: 32], cfg_fp32);
      automatic logic acc = !cfg_or;                    // AND starts true, OR starts false
      for (int p = 0; p < 4; p++) begin
        if (op[p] != 3'd0) begin
          if (cfg_or) acc = acc | pred(op[p], k, klo[p], khi[p]);
          else        acc = acc & pred(op[p], k, klo[p], khi[p]);
        end
      end
      hit[l] = any_on && acc && (LW'(l) < in_count[LW-1:0] || in_count == (LW+1)'(LANES));
    end
  end

  // ---------------- output staging ----------------
  // SELECT: res holds 0..LANES-1 leftover matches; a beat with k matches makes
  // res+k entries, of which a full LANES are sent when there are enough.
  // BITMAP: bits accumulate in bm; a full LANES*32 bits are sent.
  logic [31:0]      res [LANES];
  logic [LW:0]      res_n;
  logic [LANES*32-1:0] bm;
  logic [$clog2(LANES*32):0] bm_n;
  logic             flush;                              // a last partial beat still to send

  wire  take = in_valid && in_ready;
  assign in_ready = !flush && (!out_valid || out_ready);

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      for (int i = 0; i < LANES; i++) res[i] <= '0;
      res_n <= '0; bm <= '0; bm_n <= '0; flush <= 1'b0;
      out_valid <= 1'b0; out_data <= '0; out_count <= '0; out_last <= 1'b0;
      cnt_records <= '0; cnt_matches <= '0;
    end else begin
      if (out_valid && out_ready) out_valid <= 1'b0;

      if (start) begin
        res_n <= '0; bm <= '0; bm_n <= '0; flush <= 1'b0;
        cnt_records <= '0; cnt_matches <= '0;
      end else if (flush && (!out_valid || out_ready)) begin
        out_valid <= 1'b1; out_last <= 1'b1; flush <= 1'b0;
        if (!cfg_mode) begin
          for (int i = 0; i < LANES; i++) out_data[i*32 +: 32] <= (i < int'(res_n)) ? res[i] : 32'd0;
          out_count <= res_n; res_n <= '0;
        end else begin
          out_data <= bm; out_count <= (LW+1)'((int'(bm_n) + 31) / 32); bm <= '0; bm_n <= '0;
        end
      end else if (take) begin
        automatic int k = 0;
        cnt_records <= cnt_records + 48'(in_count);
        for (int l = 0; l < LANES; l++) k += int'(hit[l]);
        cnt_matches <= cnt_matches + 48'(k);

        if (!cfg_mode) begin                            // SELECT: compact res ++ matches
          automatic logic [31:0] st [2*LANES];
          automatic int n = int'(res_n);
          for (int i = 0; i < 2*LANES; i++) st[i] = (i < LANES) ? res[i] : 32'd0;
          for (int l = 0; l < LANES; l++)
            if (hit[l]) begin st[n] = in_data[l*32 +: 32]; n++; end
          if (n >= LANES) begin                         // a full beat goes out now
            for (int i = 0; i < LANES; i++) out_data[i*32 +: 32] <= st[i];
            out_valid <= 1'b1; out_count <= (LW+1)'(LANES);
            out_last <= in_last && (n == LANES);
            for (int i = 0; i < LANES; i++) res[i] <= st[i + LANES];
            res_n <= (LW+1)'(n - LANES);
            if (in_last && n > LANES) begin flush <= 1'b1; end
          end else begin
            for (int i = 0; i < LANES; i++) res[i] <= st[i];
            res_n <= (LW+1)'(n);
            if (in_last) begin                          // send what there is (maybe 0 lanes)
              for (int i = 0; i < LANES; i++) out_data[i*32 +: 32] <= (i < n) ? st[i] : 32'd0;
              out_valid <= 1'b1; out_count <= (LW+1)'(n); out_last <= 1'b1; res_n <= '0;
            end
          end
        end else begin                                  // BITMAP: append in_count bits
          automatic logic [LANES*32-1:0] b = bm;
          automatic int n = int'(bm_n);
          automatic int cnt = (in_count == (LW+1)'(LANES)) ? LANES : int'(in_count[LW-1:0]);
          for (int l = 0; l < LANES; l++)
            if (l < cnt) begin b[n] = hit[l]; n++; end
          if (n == LANES * 32 || in_last) begin
            out_data <= b; out_valid <= 1'b1; out_last <= in_last;
            out_count <= (LW+1)'((n + 31) / 32);
            bm <= '0; bm_n <= '0;
          end else begin
            bm <= b; bm_n <= ($clog2(LANES*32)+1)'(n);
          end
        end
      end
    end
  end

endmodule
