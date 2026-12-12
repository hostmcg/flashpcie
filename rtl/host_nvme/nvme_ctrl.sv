// nvme_ctrl.sv - NVMe controller front end, v0 (R2)
//
// Vendor-neutral: talks to the PCIe side through a 32-bit register port (BAR0)
// and a simple DMA master (word streams), which pcie_wrap_agx5 maps onto the
// Agilex 5 hard IP + MCDMA later. v0 covers controller enable/disable, the
// admin queue pair (SQ fetch, CQ post with phase tag, interrupt), and admin
// commands Identify (controller, namespace) with errors for the rest.
// IO queues, PRP lists and the hand-off to the scheduler come next (S2).

module nvme_ctrl #(
  parameter logic [63:0] NSZE = 64'd2_929_687_500   // 4 KiB blocks (~12 TB per FPGA)
) (
  input  logic        clk,
  input  logic        rst_n,

  // BAR0 register port (32-bit accesses, byte address)
  input  logic        reg_wr,
  input  logic        reg_rd,
  input  logic [15:0] reg_addr,
  input  logic [31:0] reg_wdata,
  output logic [31:0] reg_rdata,       // valid the cycle after reg_rd

  // DMA read: request len bytes at addr; data returns as 32-bit words
  output logic        dma_rd_valid,
  input  logic        dma_rd_ready,
  output logic [63:0] dma_rd_addr,
  output logic [15:0] dma_rd_len,
  input  logic        dma_rd_dvalid,
  input  logic [31:0] dma_rd_data,

  // DMA write: one 32-bit word per beat to addr (incrementing)
  output logic        dma_wr_valid,
  input  logic        dma_wr_ready,
  output logic [63:0] dma_wr_addr,
  output logic [31:0] dma_wr_data,

  output logic        irq                // MSI-X vector 0 (admin CQ)
);
  // ---------------- registers ----------------
  logic [31:0] cc, aqa;
  logic [63:0] asq, acq;
  logic        rdy;
  logic [11:0] sq_tail, sq_head, cq_tail, cq_head;
  logic        phase;
  wire  [11:0] sq_size = aqa[11:0];      // 0-based
  wire  [11:0] cq_size = aqa[27:16];

  // CAP: MQES=1023, CQR=1, TO=10 (5 s), DSTRD=0, CSS=NVM, MPSMIN=0 (4 KiB)
  localparam logic [63:0] CAP = 64'd1023               // MQES [15:0]
                              | (64'd1  << 16)         // CQR
                              | (64'd10 << 24)         // TO [31:24]
                              | (64'd1  << 37);        // CSS: NVM command set

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) reg_rdata <= '0;
    else if (reg_rd) begin
      case (reg_addr)
        16'h0000: reg_rdata <= CAP[31:0];
        16'h0004: reg_rdata <= CAP[63:32];
        16'h0008: reg_rdata <= 32'h0002_0000;      // VS 2.0
        16'h0014: reg_rdata <= cc;
        16'h001C: reg_rdata <= {31'd0, rdy};       // CSTS
        16'h0024: reg_rdata <= aqa;
        16'h0028: reg_rdata <= asq[31:0];
        16'h002C: reg_rdata <= asq[63:32];
        16'h0030: reg_rdata <= acq[31:0];
        16'h0034: reg_rdata <= acq[63:32];
        default:  reg_rdata <= '0;
      endcase
    end
  end

  // ---------------- command engine ----------------
  typedef enum logic [3:0] {E_IDLE, E_FETCH_REQ, E_FETCH, E_EXEC, E_DATA, E_CQE, E_IRQ} est_t;
  est_t        est;
  logic [31:0] sqe [16];
  logic [4:0]  widx;
  logic [10:0] didx;                     // dword index within a 4 KiB data page
  logic [7:0]  sc;                       // status code (generic)
  logic [3:0]  cq_w;

  wire  [7:0]  opc  = sqe[0][7:0];
  wire  [15:0] cid  = sqe[0][31:16];
  wire  [63:0] prp1 = {sqe[7], sqe[6]};
  wire  [7:0]  cns  = sqe[10][7:0];

  // Identify data, one dword at a time (little-endian bytes)
  function automatic logic [31:0] ascii4(input string s, input int i);
    logic [31:0] w; w = 32'h2020_2020;
    for (int k = 0; k < 4; k++) if (i + k < s.len()) w[k*8 +: 8] = s[i + k];
    return w;
  endfunction

  function automatic logic [31:0] ident_dw(input logic [7:0] c, input logic [10:0] d);
    if (c == 8'd1) begin                 // Identify Controller
      if (d == 0)                      return 32'h1AE0_1AE0;           // VID/SSVID (placeholder)
      if (d >= 1 && d <= 5)            return ascii4("FLASHCARD-PROTO-0001", (int'(d) - 1) * 4);  // SN 4..23
      if (d >= 6 && d <= 15)           return ascii4("FlashCard x16 NVMe prototype            ", (int'(d) - 6) * 4); // MN 24..63
      if (d == 16)                     return ascii4("0.1 ", 0);       // FR 64..67
      if (d == 17)                     return ascii4("    ", 0);       // FR 68..71
      if (d == 19)                     return 32'h0000_0500;           // MDTS=5 at byte 77
      if (d == 128)                    return 32'h0000_4466;           // SQES 512, CQES 513
      if (d == 129)                    return 32'd1;                   // NN at 516
      return 32'd0;
    end else begin                       // Identify Namespace (CNS 0)
      if (d == 0)                      return NSZE[31:0];
      if (d == 1)                      return NSZE[63:32];
      if (d == 2)                      return NSZE[31:0];              // NCAP
      if (d == 3)                      return NSZE[63:32];
      if (d == 4)                      return NSZE[31:0];              // NUSE
      if (d == 5)                      return NSZE[63:32];
      if (d == 32)                     return 32'h000C_0000;           // LBAF0: LBADS=12 (4 KiB)
      return 32'd0;
    end
  endfunction

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      cc <= '0; aqa <= '0; asq <= '0; acq <= '0; rdy <= 1'b0;
      sq_tail <= '0; sq_head <= '0; cq_tail <= '0; cq_head <= '0; phase <= 1'b1;
      est <= E_IDLE; widx <= '0; didx <= '0; sc <= '0; cq_w <= '0; irq <= 1'b0;
      dma_rd_valid <= 1'b0; dma_rd_addr <= '0; dma_rd_len <= '0;
      dma_wr_valid <= 1'b0; dma_wr_addr <= '0; dma_wr_data <= '0;
      for (int i = 0; i < 16; i++) sqe[i] <= '0;
    end else begin
      irq <= 1'b0;

      // register writes
      if (reg_wr) begin
        case (reg_addr)
          16'h0014: begin
            cc <= reg_wdata;
            if (reg_wdata[0] && !cc[0]) begin            // enable
              rdy <= 1'b1; sq_head <= '0; sq_tail <= '0; cq_tail <= '0; cq_head <= '0; phase <= 1'b1;
            end else if (!reg_wdata[0]) begin            // disable / reset queues
              rdy <= 1'b0; est <= E_IDLE;
            end
          end
          16'h0024: aqa <= reg_wdata;
          16'h0028: asq[31:0]  <= {reg_wdata[31:12], 12'd0};
          16'h002C: asq[63:32] <= reg_wdata;
          16'h0030: acq[31:0]  <= {reg_wdata[31:12], 12'd0};
          16'h0034: acq[63:32] <= reg_wdata;
          16'h1000: sq_tail <= reg_wdata[11:0];          // SQ0 tail doorbell
          16'h1004: cq_head <= reg_wdata[11:0];          // CQ0 head doorbell
          default: ;
        endcase
      end

      case (est)
        E_IDLE: if (rdy && sq_head != sq_tail &&
                    ((cq_tail == cq_size) ? 12'd0 : cq_tail + 1) != cq_head) begin  // CQ not full
          dma_rd_valid <= 1'b1;
          dma_rd_addr  <= asq + {46'd0, sq_head, 6'd0};  // 64-byte entries
          dma_rd_len   <= 16'd64;
          widx <= '0; est <= E_FETCH_REQ;
        end
        E_FETCH_REQ: if (dma_rd_ready) begin dma_rd_valid <= 1'b0; est <= E_FETCH; end
        E_FETCH: if (dma_rd_dvalid) begin
          sqe[widx[3:0]] <= dma_rd_data;
          widx <= widx + 1;
          if (widx == 15) begin
            sq_head <= (sq_head == sq_size) ? 12'd0 : sq_head + 1;
            est <= E_EXEC;
          end
        end
        E_EXEC: begin
          if (opc == 8'h06 && (cns == 8'd0 || cns == 8'd1)) begin
            sc <= 8'h00; didx <= '0;
            dma_wr_addr <= prp1; dma_wr_data <= ident_dw(cns, 11'd0); dma_wr_valid <= 1'b1;
            est <= E_DATA;
          end else begin
            sc <= (opc == 8'h06) ? 8'h02 /*Invalid Field*/ : 8'h01 /*Invalid Opcode*/;
            cq_w <= '0; est <= E_CQE;
          end
        end
        E_DATA: if (dma_wr_ready) begin                  // 1024 dwords = 4 KiB page
          if (didx == 11'd1023) begin
            dma_wr_valid <= 1'b0; cq_w <= '0; est <= E_CQE;
          end else begin
            didx <= didx + 1;
            dma_wr_addr <= dma_wr_addr + 64'd4;
            dma_wr_data <= ident_dw(cns, didx + 1);
          end
        end
        E_CQE: begin                                       // 4 dwords of the CQE
          if (!dma_wr_valid || dma_wr_ready) begin
            if (cq_w == 4) begin
              dma_wr_valid <= 1'b0;
              cq_tail <= (cq_tail == cq_size) ? 12'd0 : cq_tail + 1;
              if (cq_tail == cq_size) phase <= ~phase;
              est <= E_IRQ;
            end else begin
              dma_wr_valid <= 1'b1;
              dma_wr_addr  <= acq + {48'd0, cq_tail, 4'd0} + {60'd0, cq_w[1:0], 2'b00};
              case (cq_w[1:0])
                2'd0: dma_wr_data <= 32'd0;                               // DW0
                2'd1: dma_wr_data <= 32'd0;                               // DW1
                2'd2: dma_wr_data <= {16'd0 /*SQID*/, 4'd0, sq_head};     // DW2: SQHD
                2'd3: dma_wr_data <= {7'd0, sc, phase, cid};              // DW3: SF|P|CID
              endcase
              cq_w <= cq_w + 1;
            end
          end
        end
        E_IRQ: begin irq <= 1'b1; est <= E_IDLE; end
        default: est <= E_IDLE;
      endcase
    end
  end

  logic unused_ok;
  assign unused_ok = &{1'b0, cc[31:1]};

endmodule
