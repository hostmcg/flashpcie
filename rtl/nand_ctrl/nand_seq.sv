// nand_seq.sv - NAND channel sequencer, v0 (R3)
//
// Vendor-neutral, microcoded ONFI sequencer for one NAND channel.
// Commands, addresses, status and ID always use the ONFI asynchronous (SDR)
// cycles. Page data (U_DIN / U_DOUT) can instead run source-synchronous DDR
// (ddr_en=1, NV-DDR2/3 style): program data goes out with the controller
// toggling DQS (center-aligned: data changes on clk rise, DQS on clk fall), and
// read data comes back with the NAND toggling DQS for each RE# edge. One byte
// per t_ddr cycles in each direction (vs t_wp+t_wh or t_rp+t_reh for SDR).
// This is the cycle-level behaviour; the I/O PHY on the FPGA (SERDES, DQS
// delay training, ODT, preamble/postamble timing) sits below it and moves
// several bytes per fabric clock at 800-1600 MT/s.
//
// Each host op runs a short microprogram (see uop_rom). Supported ops:
//   RESET, READ_ID, READ_PAGE, PROGRAM_PAGE, ERASE_BLOCK, READ_STATUS
//   and split-phase ops for die interleaving: READ_ISSUE / READ_XFER,
//   PROGRAM_ISSUE, ERASE_ISSUE, and 2-plane READ_MP_ISSUE / READ_XFER_P. An *_ISSUE op releases the bus as soon as the
//   die goes busy, so the scheduler can start work on another die; it then
//   polls READ_STATUS (or the die's R/B#) and fetches data with READ_XFER.
// Timing is in clk cycles and runtime-programmable (loaded from the ONFI
// parameter page or a vendor table by firmware).

module nand_seq #(
  parameter int NUM_CE = 4
) (
  input  logic              clk,
  input  logic              rst_n,

  // Timing registers (clk cycles, each >= 1)
  input  logic [7:0]        t_wp,    // WE# low
  input  logic [7:0]        t_wh,    // WE# high
  input  logic [7:0]        t_rp,    // RE# low
  input  logic [7:0]        t_reh,   // RE# high
  input  logic [7:0]        t_whr,   // WE# high to RE# low (cmd/addr -> data out)
  input  logic [7:0]        t_wb,    // WE# high to R/B# low
  input  logic              ddr_en,  // page data phases in DDR (NV-DDR) mode
  input  logic [7:0]        t_ddr,   // cycles per DDR byte (>= 1)
  input  logic [7:0]        t_cmd,   // NV-DDR: WE# low and high cycles for command/address bytes (0: use t_wp/t_wh)

  // Op descriptor (from scheduler)
  input  logic              op_valid,
  output logic              op_ready,
  input  logic [3:0]        op_code,
  input  logic [$clog2(NUM_CE)-1:0] op_ce,
  input  logic [15:0]       op_col,
  input  logic [23:0]       op_row,
  input  logic [15:0]       op_len,
  input  logic [4:0]        op_plane_shift,  // row bit that selects plane 1 (log2 pages/block)

  // Program data in
  input  logic              din_valid,
  output logic              din_ready,
  input  logic [7:0]        din_data,

  // Read data out (no backpressure in v0)
  output logic              dout_valid,
  output logic [7:0]        dout_data,
  output logic              dout_last,

  // Completion
  output logic              done,
  output logic [7:0]        done_status,

  // NAND pins (async interface)
  output logic [NUM_CE-1:0] ce_n,
  output logic              cle,
  output logic              ale,
  output logic              we_n,
  output logic              re_n,
  output logic [7:0]        dq_o,
  output logic              dq_oe,
  input  logic [7:0]        dq_i,
  input  logic [NUM_CE-1:0] rb_n,     // one R/B# per CE
  output logic              dqs_o,    // DDR data-in strobe (controller -> NAND)
  output logic              dqs_oe,
  input  logic              dqs_i     // DDR data-out strobe (NAND -> controller)
);

  // ---------------- op codes ----------------
  localparam logic [3:0] OP_RESET      = 4'd0;
  localparam logic [3:0] OP_READ_ID    = 4'd1;
  localparam logic [3:0] OP_READ       = 4'd2;
  localparam logic [3:0] OP_PROGRAM    = 4'd3;
  localparam logic [3:0] OP_ERASE      = 4'd4;
  localparam logic [3:0] OP_STATUS     = 4'd5;
  localparam logic [3:0] OP_READ_ISSUE = 4'd6;   // 00h addr 30h, no wait
  localparam logic [3:0] OP_READ_XFER  = 4'd7;   // 05h col E0h, data out
  localparam logic [3:0] OP_PROG_ISSUE = 4'd8;   // 80h addr data 10h, no wait
  localparam logic [3:0] OP_ERASE_ISSUE= 4'd9;   // 60h row D0h, no wait
  localparam logic [3:0] OP_READ_MP_ISSUE = 4'd10; // 2-plane: 00h row 32h, wait tDBSY, 00h row2 30h
  localparam logic [3:0] OP_READ_XFER_P   = 4'd11; // 06h col row E0h, data out (plane by row)
  localparam logic [3:0] OP_STATUS_ROW    = 4'd12; // 78h row: status of the plane/LUN that row names

  // ---------------- micro-ops ----------------
  typedef enum logic [3:0] {
    U_CMD,        // command byte = arg
    U_ADDR_IMM,   // single address byte = arg
    U_COL,        // 2 column address cycles from op_col
    U_ROW,        // 3 row address cycles from op_row
    U_ROW2,       // 3 row address cycles for the plane-1 row
    U_WAIT_WHR,   // wait t_whr
    U_WAIT_RB,    // wait t_wb, then wait for R/B# high
    U_DIN,        // op_len data-in cycles from din stream
    U_DOUT,       // op_len data-out cycles to dout stream
    U_STAT,       // 1 data-out cycle captured into status
    U_END
  } ukind_t;

  typedef struct packed { ukind_t kind; logic [7:0] arg; } uop_t;

  function automatic uop_t uop_rom(input logic [3:0] op, input logic [3:0] pc);
    uop_t u; u = '{U_END, 8'h00};
    unique case (op)
      OP_RESET: case (pc)
        0: u = '{U_CMD, 8'hFF};  1: u = '{U_WAIT_RB, 8'h00};
        default: u = '{U_END, 8'h00};
      endcase
      OP_READ_ID: case (pc)
        0: u = '{U_CMD, 8'h90};  1: u = '{U_ADDR_IMM, 8'h00};
        2: u = '{U_WAIT_WHR, 8'h00}; 3: u = '{U_DOUT, 8'h00};
        default: u = '{U_END, 8'h00};
      endcase
      OP_READ: case (pc)
        0: u = '{U_CMD, 8'h00};  1: u = '{U_COL, 8'h00};  2: u = '{U_ROW, 8'h00};
        3: u = '{U_CMD, 8'h30};  4: u = '{U_WAIT_RB, 8'h00};
        5: u = '{U_DOUT, 8'h00};
        default: u = '{U_END, 8'h00};
      endcase
      OP_PROGRAM: case (pc)
        0: u = '{U_CMD, 8'h80};  1: u = '{U_COL, 8'h00};  2: u = '{U_ROW, 8'h00};
        3: u = '{U_DIN, 8'h00};  4: u = '{U_CMD, 8'h10};  5: u = '{U_WAIT_RB, 8'h00};
        6: u = '{U_CMD, 8'h70};  7: u = '{U_WAIT_WHR, 8'h00}; 8: u = '{U_STAT, 8'h00};
        default: u = '{U_END, 8'h00};
      endcase
      OP_ERASE: case (pc)
        0: u = '{U_CMD, 8'h60};  1: u = '{U_ROW, 8'h00};  2: u = '{U_CMD, 8'hD0};
        3: u = '{U_WAIT_RB, 8'h00}; 4: u = '{U_CMD, 8'h70}; 5: u = '{U_WAIT_WHR, 8'h00};
        6: u = '{U_STAT, 8'h00};
        default: u = '{U_END, 8'h00};
      endcase
      OP_STATUS: case (pc)
        0: u = '{U_CMD, 8'h70};  1: u = '{U_WAIT_WHR, 8'h00}; 2: u = '{U_STAT, 8'h00};
        default: u = '{U_END, 8'h00};
      endcase
      OP_READ_ISSUE: case (pc)
        0: u = '{U_CMD, 8'h00};  1: u = '{U_COL, 8'h00};  2: u = '{U_ROW, 8'h00};
        3: u = '{U_CMD, 8'h30};
        default: u = '{U_END, 8'h00};
      endcase
      OP_READ_XFER: case (pc)
        0: u = '{U_CMD, 8'h05};  1: u = '{U_COL, 8'h00};  2: u = '{U_CMD, 8'hE0};
        3: u = '{U_WAIT_WHR, 8'h00}; 4: u = '{U_DOUT, 8'h00};
        default: u = '{U_END, 8'h00};
      endcase
      OP_PROG_ISSUE: case (pc)
        0: u = '{U_CMD, 8'h80};  1: u = '{U_COL, 8'h00};  2: u = '{U_ROW, 8'h00};
        3: u = '{U_DIN, 8'h00};  4: u = '{U_CMD, 8'h10};
        default: u = '{U_END, 8'h00};
      endcase
      OP_ERASE_ISSUE: case (pc)
        0: u = '{U_CMD, 8'h60};  1: u = '{U_ROW, 8'h00};  2: u = '{U_CMD, 8'hD0};
        default: u = '{U_END, 8'h00};
      endcase
      OP_READ_MP_ISSUE: case (pc)
        0: u = '{U_CMD, 8'h00};  1: u = '{U_COL, 8'h00};  2: u = '{U_ROW, 8'h00};
        3: u = '{U_CMD, 8'h32};  4: u = '{U_WAIT_RB, 8'h00};
        5: u = '{U_CMD, 8'h00};  6: u = '{U_COL, 8'h00};  7: u = '{U_ROW2, 8'h00};
        8: u = '{U_CMD, 8'h30};
        default: u = '{U_END, 8'h00};
      endcase
      OP_READ_XFER_P: case (pc)
        0: u = '{U_CMD, 8'h06};  1: u = '{U_COL, 8'h00};  2: u = '{U_ROW, 8'h00};
        3: u = '{U_CMD, 8'hE0};  4: u = '{U_WAIT_WHR, 8'h00}; 5: u = '{U_DOUT, 8'h00};
        default: u = '{U_END, 8'h00};
      endcase
      OP_STATUS_ROW: case (pc)                             // read status enhanced
        0: u = '{U_CMD, 8'h78};  1: u = '{U_ROW, 8'h00};  2: u = '{U_WAIT_WHR, 8'h00};
        3: u = '{U_STAT, 8'h00};
        default: u = '{U_END, 8'h00};
      endcase
      default: u = '{U_END, 8'h00};
    endcase
    return u;
  endfunction

  // ---------------- state ----------------
  typedef enum logic [3:0] {
    S_IDLE, S_FETCH, S_WLOW, S_WHIGH, S_RLOW, S_RHIGH, S_WAIT, S_WAIT_RB, S_DIN_GET, S_END,
    S_DDR_IN, S_DDR_OUT, S_DDR_POST
  } state_t;

  state_t      st;
  logic [3:0]  pc;
  logic [7:0]  cnt;
  logic [15:0] idx;          // byte index within a multi-byte micro-op
  /* verilator lint_off UNUSEDSIGNAL */
  uop_t        cur;          // only .kind is used after fetch
  /* verilator lint_on UNUSEDSIGNAL */
  logic [3:0]  r_op;
  logic [$clog2(NUM_CE)-1:0] r_ce;
  logic [15:0] r_col, r_len;
  logic [23:0] r_row, r_row2;
  logic        r_cle, r_ale;
  logic [7:0]  r_byte;
  logic        rb_phase;     // 0: waiting t_wb, 1: polling R/B#
  logic        din_ready_r;
  logic        dqs_req;      // toggle DQS at the next clk fall (center of the data eye)
  logic        dqs_prev;     // last DQS level seen from the NAND
  logic [15:0] ddr_rx;       // DDR bytes received
  logic [7:0]  ddr_cnt;

  // DDR data-in takes a byte every t_ddr cycles, so ready is combinational there
  // command/address cycles run faster in NV-DDR mode (ONFI tCAS-class timing)
  wire       fast_ca = ddr_en && (t_cmd != 8'd0);
  wire [7:0] ca_lo   = fast_ca ? t_cmd : t_wp;
  wire [7:0] ca_hi   = fast_ca ? t_cmd : t_wh;

  wire ddr_take = (st == S_DDR_IN) && (ddr_cnt == 0) && (idx < r_len) && din_valid;
  assign din_ready = din_ready_r | ddr_take;

  always_ff @(negedge clk or negedge rst_n) begin
    if (!rst_n) dqs_o <= 1'b0;
    else if (dqs_req) dqs_o <= ~dqs_o;
  end

  assign op_ready = (st == S_IDLE);
  assign cle      = r_cle;
  assign ale      = r_ale;
  assign dq_o     = r_byte;

  always_comb begin
    ce_n = '1;
    if (st != S_IDLE) ce_n[r_ce] = 1'b0;
  end

  // byte to send for multi-byte address micro-ops
  function automatic logic [7:0] addr_byte(input ukind_t k, input logic [15:0] i,
                                           input logic [15:0] col, input logic [23:0] row,
                                           input logic [23:0] row2);
    logic [23:0] r;
    r = (k == U_ROW2) ? row2 : row;
    if (k == U_COL) return (i == 0) ? col[7:0] : col[15:8];
    else            return (i == 0) ? r[7:0] : (i == 1) ? r[15:8] : r[23:16];
  endfunction

  function automatic logic [15:0] ucount(input ukind_t k, input logic [15:0] len);
    case (k)
      U_COL:         return 16'd2;
      U_ROW, U_ROW2: return 16'd3;
      U_DIN, U_DOUT: return len;
      default:       return 16'd1;
    endcase
  endfunction

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      st <= S_IDLE; pc <= '0; cnt <= '0; idx <= '0; cur <= '{U_END, 8'h00};
      r_op <= '0; r_ce <= '0; r_col <= '0; r_row <= '0; r_row2 <= '0; r_len <= '0;
      r_cle <= 1'b0; r_ale <= 1'b0; r_byte <= '0; rb_phase <= 1'b0;
      we_n <= 1'b1; re_n <= 1'b1; dq_oe <= 1'b0;
      din_ready_r <= 1'b0; dqs_req <= 1'b0; dqs_oe <= 1'b0; dqs_prev <= 1'b0; ddr_rx <= '0; ddr_cnt <= '0;
      dout_valid <= 1'b0; dout_data <= '0; dout_last <= 1'b0;
      done <= 1'b0; done_status <= '0;
    end else begin
      din_ready_r <= 1'b0;
      dqs_req    <= 1'b0;
      dout_valid <= 1'b0;
      dout_last  <= 1'b0;
      done       <= 1'b0;

      unique case (st)
        S_IDLE: if (op_valid) begin
          r_op <= op_code; r_ce <= op_ce; r_col <= op_col; r_row <= op_row; r_len <= op_len;
          r_row2 <= op_row | (24'd1 << op_plane_shift);
          pc <= '0; idx <= '0; done_status <= '0;
          st <= S_FETCH;
        end

        S_FETCH: begin
          cur <= uop_rom(r_op, pc);
          unique case (uop_rom(r_op, pc).kind)
            U_CMD: begin
              r_cle <= 1'b1; r_ale <= 1'b0; r_byte <= uop_rom(r_op, pc).arg;
              dq_oe <= 1'b1; we_n <= 1'b0; cnt <= ca_lo - 1; st <= S_WLOW;
            end
            U_ADDR_IMM: begin
              r_cle <= 1'b0; r_ale <= 1'b1; r_byte <= uop_rom(r_op, pc).arg;
              dq_oe <= 1'b1; we_n <= 1'b0; cnt <= ca_lo - 1; st <= S_WLOW;
            end
            U_COL, U_ROW, U_ROW2: begin
              r_cle <= 1'b0; r_ale <= 1'b1;
              r_byte <= addr_byte(uop_rom(r_op, pc).kind, idx, r_col, r_row, r_row2);
              dq_oe <= 1'b1; we_n <= 1'b0; cnt <= ca_lo - 1; st <= S_WLOW;
            end
            U_DIN: begin
              r_cle <= 1'b0; r_ale <= 1'b0;
              if (ddr_en) begin dq_oe <= 1'b1; dqs_oe <= 1'b1; ddr_cnt <= '0; st <= S_DDR_IN; end
              else st <= S_DIN_GET;
            end
            U_DOUT: if (ddr_en) begin
              r_cle <= 1'b0; r_ale <= 1'b0; dq_oe <= 1'b0;
              dqs_prev <= dqs_i; ddr_rx <= '0; ddr_cnt <= '0; st <= S_DDR_OUT;
            end else begin
              r_cle <= 1'b0; r_ale <= 1'b0; dq_oe <= 1'b0;
              re_n <= 1'b0; cnt <= t_rp - 1; st <= S_RLOW;
            end
            U_STAT: begin
              r_cle <= 1'b0; r_ale <= 1'b0; dq_oe <= 1'b0;
              re_n <= 1'b0; cnt <= t_rp - 1; st <= S_RLOW;
            end
            U_WAIT_WHR: begin cnt <= t_whr - 1; st <= S_WAIT; end
            U_WAIT_RB:  begin cnt <= t_wb - 1; rb_phase <= 1'b0; st <= S_WAIT_RB; end
            default:    st <= S_END;
          endcase
        end

        S_DIN_GET: if (din_valid) begin
          din_ready_r <= 1'b1; r_byte <= din_data;
          dq_oe <= 1'b1; we_n <= 1'b0; cnt <= t_wp - 1; st <= S_WLOW;
        end

        S_WLOW: if (cnt == 0) begin
          we_n <= 1'b1; cnt <= ((cur.kind == U_DIN) ? t_wh : ca_hi) - 1; st <= S_WHIGH;   // NAND latches on WE# rising
        end else cnt <= cnt - 1;

        S_WHIGH: if (cnt == 0) begin
          r_cle <= 1'b0; r_ale <= 1'b0; dq_oe <= 1'b0;
          if (idx + 1 < ucount(cur.kind, r_len)) begin
            idx <= idx + 1;
            if (cur.kind == U_DIN) st <= S_DIN_GET;
            else begin
              r_ale <= 1'b1; r_byte <= addr_byte(cur.kind, idx + 1, r_col, r_row, r_row2);
              dq_oe <= 1'b1; we_n <= 1'b0; cnt <= ca_lo - 1; st <= S_WLOW;
            end
          end else begin
            idx <= '0; pc <= pc + 1; st <= S_FETCH;
          end
        end else cnt <= cnt - 1;

        S_RLOW: if (cnt == 0) begin
          re_n <= 1'b1;                                     // sample at RE# rising
          if (cur.kind == U_STAT) done_status <= dq_i;
          else begin
            dout_valid <= 1'b1; dout_data <= dq_i;
            dout_last  <= (idx + 1 == ucount(cur.kind, r_len));
          end
          cnt <= t_reh - 1; st <= S_RHIGH;
        end else cnt <= cnt - 1;

        S_RHIGH: if (cnt == 0) begin
          if (idx + 1 < ucount(cur.kind, r_len)) begin
            idx <= idx + 1; re_n <= 1'b0; cnt <= t_rp - 1; st <= S_RLOW;
          end else begin
            idx <= '0; pc <= pc + 1; st <= S_FETCH;
          end
        end else cnt <= cnt - 1;

        S_WAIT: if (cnt == 0) begin pc <= pc + 1; st <= S_FETCH; end
                else cnt <= cnt - 1;

        S_WAIT_RB: begin
          if (!rb_phase) begin
            if (cnt == 0) rb_phase <= 1'b1; else cnt <= cnt - 1;
          end else if (rb_n[r_ce]) begin
            pc <= pc + 1; st <= S_FETCH;
          end
        end

        S_END: begin done <= 1'b1; st <= S_IDLE; end

        // ---- DDR data in: byte on dq at clk rise, DQS edge at clk fall ----
        S_DDR_IN: begin
          if (ddr_cnt != 0) ddr_cnt <= ddr_cnt - 1;
          else if (idx < r_len) begin
            if (din_valid) begin
              r_byte <= din_data; dqs_req <= 1'b1; idx <= idx + 1; ddr_cnt <= t_ddr - 1;
            end
          end else begin                                    // postamble: let the last edge land
            st <= S_DDR_POST;
          end
        end

        // ---- DDR data out: toggle RE# once per byte; NAND answers with a DQS edge ----
        S_DDR_OUT: begin
          if (ddr_cnt != 0) ddr_cnt <= ddr_cnt - 1;
          else if (idx < r_len) begin
            re_n <= ~re_n; idx <= idx + 1; ddr_cnt <= t_ddr - 1;
          end
          if (dqs_i != dqs_prev) begin                      // a byte arrived
            dqs_prev <= dqs_i;
            dout_valid <= 1'b1; dout_data <= dq_i;
            dout_last  <= (ddr_rx + 1 == r_len);
            ddr_rx <= ddr_rx + 1;
            if (ddr_rx + 1 == r_len) begin re_n <= 1'b1; st <= S_DDR_POST; end
          end
        end

        S_DDR_POST: begin
          dq_oe <= 1'b0; dqs_oe <= 1'b0; re_n <= 1'b1;
          idx <= '0; pc <= pc + 1; st <= S_FETCH;
        end

        default: st <= S_IDLE;
      endcase
    end
  end

endmodule
