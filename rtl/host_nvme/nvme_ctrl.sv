// nvme_ctrl.sv - NVMe controller front end, v1 (R2)
//
// Vendor-neutral: talks to the PCIe side through a 32-bit register port (BAR0)
// and a simple DMA master (word streams), which pcie_wrap_agx5 maps onto the
// Agilex 5 hard IP + MCDMA later.
//
// v1 covers: controller enable/disable; the admin queue pair; Identify
// (controller, namespace); Create I/O CQ / SQ for one I/O queue pair (QID 1);
// I/O Read, Write and Flush of up to 32 blocks (MDTS 128 KiB) through PRP1,
// PRP2 and PRP lists; CQ
// posting with phase tag and an interrupt per CQ. Data lands in a small
// on-chip store that stands in for the NAND path (lun_sched) until R6.
// More I/O queues and the scheduler hand-off come next (S2, R6).

module nvme_ctrl #(
  parameter logic [63:0] NSZE         = 64'd2_929_687_500, // 4 KiB blocks reported (~12 TB per FPGA)
  parameter int          STORE_BLOCKS = 64,                // LBA range accepted (on-chip store size when !USE_BLK)
  parameter bit          USE_BLK      = 1'b0               // 1: data goes to the block port (NAND path), not the store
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

  // DMA write: one 32-bit word per beat to addr
  output logic        dma_wr_valid,
  input  logic        dma_wr_ready,
  output logic [63:0] dma_wr_addr,
  output logic [31:0] dma_wr_data,

  output logic        irq,               // MSI-X message
  output logic [15:0] irq_vec,           // vector of the CQ that was posted

  // Block port (USE_BLK=1): one 4 KiB block per request, data as 1024 dwords.
  // Requests may run ahead of data; data moves in request order; done pulses in any order.
  output logic        blk_req_valid,
  input  logic        blk_req_ready,
  output logic        blk_op,            // 1 write, 0 read
  output logic [31:0] blk_lba,
  output logic        blk_wvalid,        // write data, one dword per beat (no backpressure)
  output logic [31:0] blk_wdata,
  input  logic        blk_rvalid,        // read data
  output logic        blk_rready,
  input  logic [31:0] blk_rdata,
  input  logic        blk_done,          // block finished on the media
  input  logic        blk_fail
);
  localparam int NQ = 2;                 // queue 0 = admin, 1 = I/O
  localparam int SDW = USE_BLK ? 1024 : STORE_BLOCKS * 1024;

  // ---------------- registers and queue state ----------------
  logic [31:0] cc, aqa;
  logic        rdy;
  logic [63:0] sq_base [NQ], cq_base [NQ];
  logic [11:0] sq_size [NQ], cq_size [NQ];  // 0-based
  logic [11:0] sq_tail [NQ], sq_head [NQ], cq_tail [NQ], cq_head [NQ];
  logic        phase   [NQ];
  logic [15:0] cq_iv   [NQ];
  logic        sq_ok   [NQ], cq_ok [NQ];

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
        16'h0028: reg_rdata <= sq_base[0][31:0];
        16'h002C: reg_rdata <= sq_base[0][63:32];
        16'h0030: reg_rdata <= cq_base[0][31:0];
        16'h0034: reg_rdata <= cq_base[0][63:32];
        default:  reg_rdata <= '0;
      endcase
    end
  end

  // ---------------- backing store (stand-in for the NAND path) ----------------
  logic [31:0] store [SDW];

  // ---------------- command engine ----------------
  typedef enum logic [3:0] {
    E_IDLE, E_FETCH_REQ, E_FETCH, E_EXEC, E_IDDATA, E_PRPL_REQ, E_PRPL, E_XFER,
    E_RD_REQ, E_RD_DATA, E_WR_DATA, E_BLK_REQ, E_BLK_RD, E_BLK_WAIT, E_CQE, E_IRQ
  } est_t;
  est_t        est;
  logic [31:0] sqe [16];
  logic [4:0]  widx;
  logic [10:0] didx;                     // dword index within a 4 KiB page
  logic [5:0]  pg;                       // page index within an I/O transfer
  logic [63:0] prp_list [31];            // PRP list entries (pages 1..31)
  logic [5:0]  pl_w;                     // dwords of the list received
  logic        q;                        // queue the command came from
  logic [10:0] status;                   // {SCT[2:0], SC[7:0]}
  logic [2:0]  cq_w;
  logic [31:0] base_dw;                  // store dword offset of the current block
  logic        rq_active, blk_fail_r;    // block requests still to issue; any block failed
  logic [5:0]  rq_pg, blk_acc;           // block requests issued / accepted for this command
  logic [6:0]  blk_out;                  // accepted and not yet done

  wire  [7:0]  opc   = sqe[0][7:0];
  wire  [15:0] cid   = sqe[0][31:16];
  wire  [31:0] nsid  = sqe[1];
  wire  [63:0] prp1  = {sqe[7], sqe[6]};
  wire  [63:0] prp2  = {sqe[9], sqe[8]};
  wire  [7:0]  cns   = sqe[10][7:0];
  wire  [15:0] c_qid = sqe[10][15:0];
  wire  [11:0] c_qsz = sqe[10][27:16];
  wire  [15:0] c_cqid = sqe[11][31:16];
  wire  [63:0] slba  = {sqe[11], sqe[10]};
  wire  [15:0] nlb   = sqe[12][15:0];    // 0-based block count
  wire  [5:0]  npages = 6'(nlb) + 6'd1;
  function automatic logic [63:0] page_of(input logic [5:0] i);
    if (i == 0)           return prp1;
    else if (npages == 2) return prp2;
    else                  return prp_list[5'(i - 6'd1)];
  endfunction
  wire  [63:0] page_addr = page_of(pg);

  localparam logic [10:0] ST_OK        = 11'h000;
  localparam logic [10:0] ST_BAD_OPC   = 11'h001;   // generic: Invalid Command Opcode
  localparam logic [10:0] ST_BAD_FIELD = 11'h002;   // generic: Invalid Field in Command
  localparam logic [10:0] ST_BAD_NS    = 11'h00B;   // generic: Invalid Namespace or Format
  localparam logic [10:0] ST_LBA_RANGE = 11'h080;   // generic: LBA Out of Range
  localparam logic [10:0] ST_BAD_CQ    = 11'h100;   // cmd specific: Completion Queue Invalid
  localparam logic [10:0] ST_BAD_QID   = 11'h101;   // cmd specific: Invalid Queue Identifier
  localparam logic [10:0] ST_BAD_QSZ   = 11'h102;   // cmd specific: Invalid Queue Size
  localparam logic [10:0] ST_WR_FAULT  = 11'h280;   // media: Write Fault
  localparam logic [10:0] ST_RD_ERR    = 11'h281;   // media: Unrecovered Read Error

  function automatic logic [31:0] ascii4(input string s, input int i);
    logic [31:0] w; w = 32'h2020_2020;
    for (int k = 0; k < 4; k++) if (i + k < s.len()) w[k*8 +: 8] = s[i + k];
    return w;
  endfunction

  function automatic logic [31:0] ident_dw(input logic [7:0] c, input logic [10:0] d);
    if (c == 8'd1) begin                 // Identify Controller
      if (d == 0)                      return 32'h1AE0_1AE0;           // VID/SSVID (placeholder)
      if (d >= 1 && d <= 5)            return ascii4("FLASHCARD-PROTO-0001", (int'(d) - 1) * 4);
      if (d >= 6 && d <= 15)           return ascii4("FlashCard x16 NVMe prototype            ", (int'(d) - 6) * 4);
      if (d == 16)                     return ascii4("0.1 ", 0);
      if (d == 17)                     return ascii4("    ", 0);
      if (d == 19)                     return 32'h0000_0500;           // MDTS=5 at byte 77
      if (d == 128)                    return 32'h0000_4466;           // SQES 512, CQES 513
      if (d == 129)                    return 32'd1;                   // NN at 516
      return 32'd0;
    end else begin                       // Identify Namespace (CNS 0)
      if (d == 0 || d == 2 || d == 4)  return NSZE[31:0];              // NSZE, NCAP, NUSE
      if (d == 1 || d == 3 || d == 5)  return NSZE[63:32];
      if (d == 32)                     return 32'h000C_0000;           // LBAF0: LBADS=12
      return 32'd0;
    end
  endfunction

  function automatic logic [11:0] inc(input logic [11:0] p, input logic [11:0] sz);
    return (p == sz) ? 12'd0 : p + 12'd1;
  endfunction

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      cc <= '0; aqa <= '0; rdy <= 1'b0;
      for (int i = 0; i < NQ; i++) begin
        sq_base[i] <= '0; cq_base[i] <= '0; sq_size[i] <= '0; cq_size[i] <= '0;
        sq_tail[i] <= '0; sq_head[i] <= '0; cq_tail[i] <= '0; cq_head[i] <= '0;
        phase[i] <= 1'b1; cq_iv[i] <= '0; sq_ok[i] <= 1'b0; cq_ok[i] <= 1'b0;
      end
      est <= E_IDLE; widx <= '0; didx <= '0; pg <= '0; q <= 1'b0; pl_w <= '0;
      for (int i = 0; i < 31; i++) prp_list[i] <= '0;
      blk_req_valid <= 1'b0; blk_op <= 1'b0; blk_lba <= '0; blk_wvalid <= 1'b0; blk_wdata <= '0;
      rq_active <= 1'b0; rq_pg <= '0; blk_acc <= '0; blk_out <= '0; blk_fail_r <= 1'b0;
      status <= '0; cq_w <= '0; base_dw <= '0; irq <= 1'b0; irq_vec <= '0;
      dma_rd_valid <= 1'b0; dma_rd_addr <= '0; dma_rd_len <= '0;
      dma_wr_valid <= 1'b0; dma_wr_addr <= '0; dma_wr_data <= '0;
      for (int i = 0; i < 16; i++) sqe[i] <= '0;
    end else begin
      irq <= 1'b0;
      blk_wvalid <= 1'b0;
      // Block-port request issuer. It runs ahead of the data, so the media side
      // can hold several blocks in flight (one per die); done pulses may come in
      // any order and are only counted.
      if (blk_req_valid && blk_req_ready) begin
        blk_req_valid <= 1'b0; blk_acc <= blk_acc + 6'd1;
      end
      if (rq_active && (!blk_req_valid || blk_req_ready)) begin
        if (rq_pg < npages) begin
          blk_req_valid <= 1'b1; blk_lba <= 32'(slba) + 32'(rq_pg); rq_pg <= rq_pg + 6'd1;
        end else rq_active <= 1'b0;
      end
      blk_out <= blk_out + 7'(blk_req_valid && blk_req_ready) - 7'(blk_done);
      if (blk_done && blk_fail) blk_fail_r <= 1'b1;

      // ---------- register writes ----------
      if (reg_wr) begin
        case (reg_addr)
          16'h0014: begin
            cc <= reg_wdata;
            if (reg_wdata[0] && !cc[0]) begin            // enable: admin queues live
              rdy <= 1'b1;
              sq_size[0] <= aqa[11:0]; cq_size[0] <= aqa[27:16];
              sq_ok[0] <= 1'b1; cq_ok[0] <= 1'b1; sq_ok[1] <= 1'b0; cq_ok[1] <= 1'b0;
              for (int i = 0; i < NQ; i++) begin
                sq_head[i] <= '0; sq_tail[i] <= '0; cq_tail[i] <= '0; cq_head[i] <= '0; phase[i] <= 1'b1;
              end
            end else if (!reg_wdata[0]) begin            // disable: drop all queues
              rdy <= 1'b0; est <= E_IDLE;
              for (int i = 0; i < NQ; i++) begin sq_ok[i] <= 1'b0; cq_ok[i] <= 1'b0; end
            end
          end
          16'h0024: aqa <= reg_wdata;
          16'h0028: sq_base[0][31:0]  <= {reg_wdata[31:12], 12'd0};
          16'h002C: sq_base[0][63:32] <= reg_wdata;
          16'h0030: cq_base[0][31:0]  <= {reg_wdata[31:12], 12'd0};
          16'h0034: cq_base[0][63:32] <= reg_wdata;
          16'h1000: sq_tail[0] <= reg_wdata[11:0];       // doorbells, stride 4
          16'h1004: cq_head[0] <= reg_wdata[11:0];
          16'h1008: sq_tail[1] <= reg_wdata[11:0];
          16'h100C: cq_head[1] <= reg_wdata[11:0];
          default: ;
        endcase
      end

      case (est)
        // ---------- pick a queue (admin first) and fetch one SQE ----------
        E_IDLE: if (rdy) begin
          for (int i = NQ - 1; i >= 0; i--)
            if (sq_ok[i] && sq_head[i] != sq_tail[i] && inc(cq_tail[i], cq_size[i]) != cq_head[i]) begin
              q <= 1'(i);
              dma_rd_valid <= 1'b1;
              dma_rd_addr  <= sq_base[i] + {46'd0, sq_head[i], 6'd0};
              dma_rd_len   <= 16'd64;
              widx <= '0; est <= E_FETCH_REQ;
            end
        end
        E_FETCH_REQ: if (dma_rd_ready) begin dma_rd_valid <= 1'b0; est <= E_FETCH; end
        E_FETCH: if (dma_rd_dvalid) begin
          sqe[widx[3:0]] <= dma_rd_data;
          widx <= widx + 1;
          if (widx == 15) begin
            sq_head[q] <= inc(sq_head[q], sq_size[q]);
            est <= E_EXEC;
          end
        end

        // ---------- decode and execute ----------
        E_EXEC: begin
          status <= ST_OK; cq_w <= '0; est <= E_CQE;           // default: complete now
          if (!q) begin                                        // admin command set
            case (opc)
              8'h06: if (cns == 8'd0 || cns == 8'd1) begin     // Identify
                didx <= '0; dma_wr_addr <= prp1; dma_wr_data <= ident_dw(cns, 11'd0);
                dma_wr_valid <= 1'b1; est <= E_IDDATA;
              end else status <= ST_BAD_FIELD;
              8'h05: begin                                     // Create I/O CQ
                if (c_qid != 16'd1 || cq_ok[1])  status <= ST_BAD_QID;
                else if (c_qsz == 12'd0)         status <= ST_BAD_QSZ;
                else if (!sqe[11][0])            status <= ST_BAD_FIELD;   // physically contiguous only
                else begin
                  cq_base[1] <= {prp1[63:12], 12'd0}; cq_size[1] <= c_qsz; cq_iv[1] <= sqe[11][31:16];
                  cq_tail[1] <= '0; cq_head[1] <= '0; phase[1] <= 1'b1; cq_ok[1] <= 1'b1;
                end
              end
              8'h01: begin                                     // Create I/O SQ
                if (c_qid != 16'd1 || sq_ok[1])  status <= ST_BAD_QID;
                else if (c_cqid != 16'd1 || !cq_ok[1]) status <= ST_BAD_CQ;
                else if (c_qsz == 12'd0)         status <= ST_BAD_QSZ;
                else if (!sqe[11][0])            status <= ST_BAD_FIELD;
                else begin
                  sq_base[1] <= {prp1[63:12], 12'd0}; sq_size[1] <= c_qsz;
                  sq_tail[1] <= '0; sq_head[1] <= '0; sq_ok[1] <= 1'b1;
                end
              end
              default: status <= ST_BAD_OPC;
            endcase
          end else begin                                       // NVM command set
            case (opc)
              8'h00: ;                                         // Flush: store is not volatile
              8'h01, 8'h02: begin                              // Write / Read
                if (nsid != 32'd1)                             status <= ST_BAD_NS;
                else if (nlb > 16'd31)                         status <= ST_BAD_FIELD;  // > MDTS (128 KiB)
                else if (prp1[11:0] != 12'd0)                  status <= ST_BAD_FIELD;  // v1: page-aligned PRP1
                else if (slba + {48'd0, nlb} >= 64'(STORE_BLOCKS)) status <= ST_LBA_RANGE;
                else begin
                  pg <= '0; didx <= '0; base_dw <= 32'(slba) * 32'd1024;
                  if (nlb >= 16'd2) begin                      // 3+ pages: PRP2 points to a list
                    dma_rd_valid <= 1'b1; dma_rd_addr <= prp2;
                    dma_rd_len <= {7'd0, nlb[5:0], 3'b000};   // nlb entries x 8 bytes
                    pl_w <= '0; est <= E_PRPL_REQ;
                  end else est <= E_XFER;
                end
              end
              default: status <= ST_BAD_OPC;
            endcase
          end
        end

        // ---------- Identify data out ----------
        E_IDDATA: if (dma_wr_ready) begin
          if (didx == 11'd1023) begin dma_wr_valid <= 1'b0; cq_w <= '0; est <= E_CQE; end
          else begin
            didx <= didx + 1;
            dma_wr_addr <= dma_wr_addr + 64'd4;
            dma_wr_data <= ident_dw(cns, didx + 1);
          end
        end

        // ---------- PRP list fetch ----------
        E_PRPL_REQ: if (dma_rd_ready) begin dma_rd_valid <= 1'b0; est <= E_PRPL; end
        E_PRPL: if (dma_rd_dvalid) begin
          if (!pl_w[0]) prp_list[pl_w[5:1]][31:0]  <= dma_rd_data;
          else          prp_list[pl_w[5:1]][63:32] <= dma_rd_data;
          pl_w <= pl_w + 1;
          if (pl_w + 6'd1 == {nlb[4:0], 1'b0}) est <= E_XFER;    // 2*nlb dwords received
        end

        // ---------- start the first page ----------
        E_XFER: if (USE_BLK) begin                               // block port: start the issuer
          rq_active <= 1'b1; rq_pg <= '0; blk_acc <= '0; blk_fail_r <= 1'b0;
          blk_op <= (opc == 8'h01); didx <= '0;
          est <= (opc == 8'h01) ? E_BLK_REQ : E_BLK_RD;
        end else if (opc == 8'h01) begin                       // Write: pull host page in
          dma_rd_valid <= 1'b1; dma_rd_addr <= prp1; dma_rd_len <= 16'd4096;
          est <= E_RD_REQ;
        end else begin                                         // Read: push store out
          dma_wr_valid <= 1'b1; dma_wr_addr <= prp1;
          dma_wr_data <= store[base_dw];
          est <= E_WR_DATA;
        end

        // ---------- Write: host page -> store ----------
        E_RD_REQ: if (dma_rd_ready) begin dma_rd_valid <= 1'b0; est <= E_RD_DATA; end
        E_RD_DATA: if (dma_rd_dvalid) begin
          if (USE_BLK) begin blk_wvalid <= 1'b1; blk_wdata <= dma_rd_data; end
          else store[base_dw + {21'd0, didx}] <= dma_rd_data;
          if (didx == 11'd1023) begin
            didx <= '0;
            if (USE_BLK) begin                                    // next block, media keeps working
              if (pg + 6'd1 < npages) begin pg <= pg + 6'd1; est <= E_BLK_REQ; end
              else est <= E_BLK_WAIT;
            end
            else if (pg + 6'd1 < npages) begin                         // next page
              pg <= pg + 6'd1; base_dw <= base_dw + 32'd1024;
              dma_rd_valid <= 1'b1; dma_rd_addr <= page_of(pg + 6'd1); dma_rd_len <= 16'd4096;
              est <= E_RD_REQ;
            end else begin cq_w <= '0; est <= E_CQE; end
          end else didx <= didx + 1;
        end

        // ---------- Read: store -> host page ----------
        E_WR_DATA: if (dma_wr_ready) begin
          if (didx == 11'd1023) begin
            didx <= '0;
            if (pg + 6'd1 < npages) begin
              pg <= pg + 6'd1; base_dw <= base_dw + 32'd1024;
              dma_wr_addr <= page_of(pg + 6'd1); dma_wr_data <= store[base_dw + 32'd1024];
            end else begin dma_wr_valid <= 1'b0; cq_w <= '0; est <= E_CQE; end
          end else begin
            didx <= didx + 1;
            dma_wr_addr <= page_addr + {51'd0, didx + 11'd1, 2'b00};
            dma_wr_data <= store[base_dw + {21'd0, didx + 11'd1}];
          end
        end

        // ---------- block port ----------
        E_BLK_REQ: if (blk_acc > pg) begin                      // write: block pg has a buffer,
          dma_rd_valid <= 1'b1; dma_rd_addr <= page_addr;       // so pull its host page
          dma_rd_len <= 16'd4096; est <= E_RD_REQ;
        end
        E_BLK_RD: begin
          if (dma_wr_valid && dma_wr_ready) dma_wr_valid <= 1'b0;
          if (blk_rvalid && blk_rready) begin
            dma_wr_valid <= 1'b1;
            dma_wr_addr  <= page_addr + {51'd0, didx, 2'b00};
            dma_wr_data  <= blk_rdata;
            if (didx == 11'd1023) begin                         // blocks arrive in LBA order
              didx <= '0;
              if (pg + 6'd1 < npages) pg <= pg + 6'd1; else est <= E_BLK_WAIT;
            end else didx <= didx + 1;
          end
        end
        E_BLK_WAIT: if (!rq_active && !blk_req_valid && blk_out == 7'd0 && (!dma_wr_valid || dma_wr_ready)) begin
          dma_wr_valid <= 1'b0;                                 // every block of the command is done
          if (blk_fail_r) status <= blk_op ? ST_WR_FAULT : ST_RD_ERR;
          cq_w <= '0; est <= E_CQE;
        end

        // ---------- completion: 4 dwords to the queue's CQ ----------
        E_CQE: if (!dma_wr_valid || dma_wr_ready) begin
          if (cq_w == 3'd4) begin
            dma_wr_valid <= 1'b0;
            cq_tail[q] <= inc(cq_tail[q], cq_size[q]);
            if (cq_tail[q] == cq_size[q]) phase[q] <= ~phase[q];
            est <= E_IRQ;
          end else begin
            dma_wr_valid <= 1'b1;
            dma_wr_addr  <= cq_base[q] + {48'd0, cq_tail[q], 4'd0} + {59'd0, cq_w, 2'b00};
            case (cq_w[1:0])
              2'd0: dma_wr_data <= 32'd0;
              2'd1: dma_wr_data <= 32'd0;
              2'd2: dma_wr_data <= {15'd0, q, 4'd0, sq_head[q]};          // SQID | SQHD
              2'd3: dma_wr_data <= {4'd0, status, phase[q], cid};         // SF | P | CID
            endcase
            cq_w <= cq_w + 1;
          end
        end
        E_IRQ: begin irq <= 1'b1; irq_vec <= q ? cq_iv[1] : 16'd0; est <= E_IDLE; end
        default: est <= E_IDLE;
      endcase
    end
  end

  assign blk_rready = (est == E_BLK_RD) && (!dma_wr_valid || dma_wr_ready);

  logic unused_ok;
  assign unused_ok = &{1'b0, cc[31:1], sqe[12][31:16], nlb[15:6]};

endmodule
