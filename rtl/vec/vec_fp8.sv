// vec_fp8.sv - near-flash vector engine F4: FP8 KV-cache quantize / dequantize
// (R5 v0, spec S6)
//
// Format: OCP Microscaling MXFP8 E4M3. Every block of 32 elements shares one
// power-of-two scale in E8M0 (bias 127):
//     scale exponent k = floor(log2(max |x|)) - 8      (8 = E4M3's largest exponent)
//     element         = E4M3(x / 2^k), round to nearest even, saturating at +/-448
// A power-of-two scale is exact (an exponent subtract), the block is short
// enough to quantize in one pass at line rate, and the format is a published
// standard that GPUs (Blackwell MXFP8) read directly. A per-page scale
// (one per 16 KiB KV page) needs two passes over a 16 KiB buffer and loses
// accuracy on pages with outliers; MX blocks are the v0 choice.
//
// Quantize (cfg_dir=0): in = 16 x FP16 or BF16 per beat (cfg_bf16), 2 beats per
//   block; out = 16 E4M3 codes per beat in out_data[127:0], with the block's
//   E8M0 scale on out_scale. Streams must be a whole number of blocks.
//   x / 2^k fits E4M3 by construction except where rounding carries past 448
//   (saturates). A zero block gives scale 2^-127 and zero codes. A block with
//   Inf or NaN gives scale 0xFF (NaN) and codes 0x7F, as the MX spec says.
//   k below -127 (tiny BF16 blocks) is clamped to -127.
//   cfg_noclip=1 (not in the MX spec): when x_max / 2^k would round above 448
//   (x_max's significand > 1.8125), use k+1 so the block maximum is not clipped,
//   at the cost of one binade of resolution for the small values in that block.
// Dequantize (cfg_dir=1): in = 16 E4M3 codes in in_data[127:0] plus that
//   block's scale on in_scale; out = 16 x FP16 / BF16. Exact except where the
//   result is below the target format's subnormal range (rounded, nearest even)
//   or, with cfg_noclip on FP16, above 65504 (saturated: Inf would poison attention).
//
// Throughput: one input beat per clock in both directions (16 lanes; 400 MHz:
// 12.8 GB/s of FP16 in, 6.4 GB/s of FP8 out when quantizing).
// E4M3 vs E5M2 is still an open call (S6 item 2); only E4M3 is built.

module vec_fp8 #(
  parameter int LANES = 16,
  parameter int BLK   = 32                    // elements per scale block (MX: 32)
) (
  input  logic                 clk,
  input  logic                 rst_n,
  input  logic                 cfg_dir,       // 0 quantize, 1 dequantize
  input  logic                 cfg_bf16,      // 0 FP16, 1 BF16
  input  logic                 cfg_noclip,    // 1: raise k by one when the block max would clip at 448

  input  logic                 in_valid,
  output logic                 in_ready,
  input  logic [LANES*16-1:0]  in_data,
  input  logic [7:0]           in_scale,      // dequantize: E8M0 scale of this beat's block
  input  logic                 in_last,

  output logic                 out_valid,
  input  logic                 out_ready,
  output logic [LANES*16-1:0]  out_data,
  output logic [7:0]           out_scale,     // quantize: E8M0 scale of this beat's block
  output logic                 out_last
);
  localparam int BPB = BLK / LANES;           // beats per block

  // ---------------- arithmetic helpers ----------------
  /* verilator lint_off UNUSEDSIGNAL */
  function automatic int msb(input logic [63:0] v);
    int p; p = -1;
    for (int i = 0; i < 64; i++) if (v[i]) p = i;
    return p;
  endfunction

  function automatic logic [63:0] rne_shr(input logic [63:0] v, input int s);  // s >= 0
    logic [63:0] q, rem, half;
    if (s == 0) return v;
    if (s >= 64) return 64'd0;
    q    = v >> s;
    rem  = v & ((64'd1 << s) - 64'd1);
    half = 64'd1 << (s - 1);
    if (rem > half || (rem == half && q[0])) q = q + 64'd1;
    return q;
  endfunction

  // value of an FP16/BF16 code = sig * 2^ex; special = Inf/NaN
  function automatic void decode16(input logic [15:0] x, input logic bf,
                                   output logic [63:0] sig, output int ex, output logic special);
    if (!bf) begin
      special = (x[14:10] == 5'h1F);
      if (x[14:10] == 0) begin sig = 64'(x[9:0]);           ex = -24; end
      else               begin sig = 64'({1'b1, x[9:0]});   ex = int'(x[14:10]) - 25; end
    end else begin
      special = (x[14:7] == 8'hFF);
      if (x[14:7] == 0)  begin sig = 64'(x[6:0]);            ex = -133; end
      else               begin sig = 64'({1'b1, x[6:0]});    ex = int'(x[14:7]) - 134; end
    end
  endfunction

  // E4M3 code for sign * sig * 2^ex (already divided by the scale)
  function automatic logic [7:0] to_e4m3(input logic s, input logic [63:0] sig, input int ex);
    int p, e, sh;
    logic [63:0] q;
    if (sig == 0) return {s, 7'd0};
    p = msb(sig);
    e = p + ex;                                     // unbiased exponent of the leading 1
    if (e >= -6) begin                              // normal: keep 3 fraction bits
      sh = p - 3;
      q  = (sh >= 0) ? rne_shr(sig, sh) : (sig << (-sh));
      if (q == 64'd16) begin q = 64'd8; e = e + 1; end
      if (e > 8 || (e == 8 && q == 64'd15)) return {s, 7'h7E};   // saturate at 448
      return {s, 4'(e + 7), 3'(q - 64'd8)};
    end else begin                                  // subnormal: units of 2^-9
      sh = -(ex + 9);                               // sig * 2^(ex+9), ex + 9 < 0 here
      q  = (sh > 0) ? rne_shr(sig, sh) : (sig << (-sh));
      return {s, 7'(q)};                            // q == 8 is the smallest normal, same code
    end
  endfunction

  // FP16/BF16 code for sign * sig * 2^ex (sig < 16)
  function automatic logic [15:0] to16(input logic s, input logic [63:0] sig, input int ex, input logic bf);
    int p, e, emin, emax, mb, bias, sh;
    logic [63:0] q;
    emin = bf ? -126 : -14; emax = bf ? 127 : 15; mb = bf ? 7 : 10; bias = bf ? 127 : 15;
    if (sig == 0) return {s, 15'd0};
    p = msb(sig);
    e = p + ex;
    if (e > emax) return bf ? {s, 15'h7F7F} : {s, 15'h7BFF};   // saturate, never Inf
    if (e >= emin) begin                            // exact: sig has at most 4 bits
      q = sig << (mb - p);
      if (!bf) return {s, 5'(e + bias), 10'(q)};
      else     return {s, 8'(e + bias), 7'(q)};
    end else begin                                  // subnormal: units of 2^(emin - mb)
      sh = (emin - mb) - ex;
      q  = rne_shr(sig, sh);
      return {s, 15'(q)};                           // carry into the exponent field is correct
    end
  endfunction

  function automatic logic [15:0] from_e4m3(input logic [7:0] c, input int k, input logic nan_scale,
                                            input logic bf);
    logic [63:0] sig; int ex;
    if (nan_scale || c[6:0] == 7'h7F) return bf ? {c[7], 15'h7FC0} : {c[7], 15'h7E00};
    if (c[6:3] == 0) begin sig = 64'(c[2:0]);         ex = -9 + k; end
    else             begin sig = 64'({1'b1, c[2:0]}); ex = int'(c[6:3]) - 10 + k; end
    return to16(c[7], sig, ex, bf);
  endfunction

  /* verilator lint_on UNUSEDSIGNAL */

  // ---------------- quantize: collect a block, convert, drain ----------------
  logic [15:0] cb [BLK];                           // collecting block
  logic [$clog2(BPB+1)-1:0] cb_n;                  // beats collected
  logic        cb_last;
  logic [7:0]  ob [BLK];                           // converted codes
  logic [7:0]  ob_scale;
  logic [$clog2(BPB+1)-1:0] ob_n;                  // beats left to send
  logic        ob_last;

  // conversion of the collected block (combinational)
  logic [7:0]  qc [BLK];
  logic [7:0]  qscale;
  always_comb begin
    automatic logic [15:0] amax = '0;
    automatic logic        spec = 1'b0;
    automatic logic [63:0] sg; automatic int ex; automatic logic sp;
    automatic int k;
    for (int i = 0; i < BLK; i++) begin
      decode16(cb[i], cfg_bf16, sg, ex, sp);
      spec = spec | sp;
      if (cb[i][14:0] > amax[14:0]) amax = {1'b0, cb[i][14:0]};
    end
    decode16(amax, cfg_bf16, sg, ex, sp);
    k = (sg == 0) ? -127 : msb(sg) + ex - 8;
    if (cfg_noclip && sg != 0 && ((sg << (63 - msb(sg))) > 64'hE800_0000_0000_0000)) k = k + 1;
    if (k < -127) k = -127;
    qscale = spec ? 8'hFF : 8'(k + 127);
    for (int i = 0; i < BLK; i++) begin
      decode16(cb[i], cfg_bf16, sg, ex, sp);
      qc[i] = spec ? 8'h7F : to_e4m3(cb[i][15], sg, ex - k);
    end
  end

  wire ob_free  = (ob_n == 0) || (ob_n == 1 && out_valid && out_ready);
  wire cb_full  = (cb_n == BPB[$clog2(BPB+1)-1:0]);
  wire q_load   = !cfg_dir && cb_full && ob_free;

  // ---------------- dequantize: one register stage ----------------
  logic [LANES*16-1:0] dq;
  always_comb begin
    for (int l = 0; l < LANES; l++)
      dq[l*16 +: 16] = from_e4m3(in_data[l*8 +: 8], int'(in_scale) - 127, in_scale == 8'hFF, cfg_bf16);
  end

  assign in_ready = cfg_dir ? (!out_valid || out_ready) : (!cb_full || q_load);

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      for (int i = 0; i < BLK; i++) begin cb[i] <= '0; ob[i] <= '0; end
      cb_n <= '0; cb_last <= 1'b0; ob_n <= '0; ob_last <= 1'b0; ob_scale <= '0;
      out_valid <= 1'b0; out_data <= '0; out_scale <= '0; out_last <= 1'b0;
    end else if (cfg_dir) begin
      // ---- dequantize ----
      if (out_valid && out_ready) out_valid <= 1'b0;
      if (in_valid && in_ready) begin
        out_valid <= 1'b1; out_data <= dq; out_scale <= in_scale; out_last <= in_last;
      end
    end else begin
      // ---- quantize ----
      automatic logic [$clog2(BPB+1)-1:0] n_cb = cb_n;
      automatic logic [$clog2(BPB+1)-1:0] n_ob = ob_n;
      if (out_valid && out_ready) n_ob = n_ob - 1'b1;
      if (q_load) begin                              // block converted: hand it to the drain
        for (int i = 0; i < BLK; i++) ob[i] <= qc[i];
        ob_scale <= qscale; ob_last <= cb_last; n_ob = BPB[$clog2(BPB+1)-1:0]; n_cb = '0;
      end
      if (in_valid && in_ready) begin
        for (int l = 0; l < LANES; l++) cb[int'(n_cb) * LANES + l] <= in_data[l*16 +: 16];
        cb_last <= in_last;
        n_cb = n_cb + 1'b1;
      end
      cb_n <= n_cb; ob_n <= n_ob;
      // present the next beat of the drained block
      if (n_ob != 0) begin
        automatic int b = BPB - int'(n_ob);
        out_valid <= 1'b1;
        out_scale <= q_load ? qscale : ob_scale;
        out_last  <= (q_load ? cb_last : ob_last) && (n_ob == 1);
        out_data  <= '0;
        for (int l = 0; l < LANES; l++)
          out_data[l*8 +: 8] <= q_load ? qc[b * LANES + l] : ob[b * LANES + l];
      end else out_valid <= 1'b0;
    end
  end

endmodule
