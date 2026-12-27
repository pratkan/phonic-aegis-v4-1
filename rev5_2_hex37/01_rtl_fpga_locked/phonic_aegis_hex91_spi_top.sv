// =============================================================================
// Phonic Aegis Rev 5.1 -- D-Hex91 4-Pin Mode-0 SPI-Slave Top Wrapper
// Drops external I/O from 269 pins -> 194 pins (182 piezo + 4 SPI + 8 ctrl/stat)
// Frame (48 bits, MSB-first, CPOL=0, CPHA=0, SCLK <= 10 MHz @ 100 MHz clk):
//   [47]    : rw (1 = WRITE, 0 = READ)
//   [46:44] : reserved (3'b000)
//   [43:32] : reg_addr[11:0] (word-aligned byte address)
//   [31:0]  : wdata (write) / rdata (single-transaction read, no dummy byte)
// Point-to-point push-pull MISO (add tri-state IOBUF if sharing the SPI bus).
// =============================================================================

`timescale 1ns / 1ps

module phonic_aegis_hex91_spi_top #(
    parameter int          N_CH           = 91,
    parameter logic [11:0] PERIOD_TICKS   = 12'd2500,
    parameter logic [11:0] HALF_TICKS     = 12'd1250,
    parameter logic [3:0]  DEADTIME_TICKS = 4'd4
) (
    input  logic            clk,
    input  logic            rst_n,

    // Hardware safety interlock inputs
    input  logic            en_gate_in,
    input  logic            fault_in,
    input  logic            pll_lock,

    // 4-pin Mode-0 SPI slave interface
    input  logic            spi_cs_n,
    input  logic            spi_sclk,
    input  logic            spi_mosi,
    output logic            spi_miso,

    // Safety / status telemetry pins
    output logic            armed_out,
    output logic            commit_busy_out,
    output logic            hw_safe_n_out,

    // 91x 3-level BTL H-bridge drive outputs
    output logic [N_CH-1:0] pwm_p,
    output logic [N_CH-1:0] pwm_n
);
    // Oversampled SPI input synchronizers inside 100 MHz clk domain
    logic [1:0] cs_n_meta_q;
    logic [2:0] sclk_meta_q;
    logic [1:0] mosi_meta_q;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            cs_n_meta_q <= 2'b11;
            sclk_meta_q <= 3'b000;
            mosi_meta_q <= 2'b00;
        end else begin
            cs_n_meta_q <= {cs_n_meta_q[0], spi_cs_n};
            sclk_meta_q <= {sclk_meta_q[1:0], spi_sclk};
            mosi_meta_q <= {mosi_meta_q[0], spi_mosi};
        end
    end

    logic cs_n_sync, mosi_sync, sclk_rise, sclk_fall;
    assign cs_n_sync = cs_n_meta_q[1];
    assign mosi_sync = mosi_meta_q[1];
    assign sclk_rise = sclk_meta_q[1] & (~sclk_meta_q[2]);
    assign sclk_fall = (~sclk_meta_q[1]) & sclk_meta_q[2];

    logic [5:0]  bit_cnt_q;
    logic [30:0] shift_rx_q;
    logic [31:0] tx_shift_q;
    logic        rw_q;
    logic        tx_valid_q;
    logic        rd_wait_q;
    logic        rd_cap_q;

    logic        reg_wr_q;
    logic        reg_rd_q;
    logic [11:0] reg_addr_q;
    logic [31:0] reg_wdata_q;
    logic [31:0] reg_rdata;
    /* verilator lint_off UNUSEDSIGNAL */
    logic        reg_ready;
    /* verilator lint_on UNUSEDSIGNAL */

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            bit_cnt_q   <= 6'd0;
            shift_rx_q  <= 31'd0;
            tx_shift_q  <= 32'd0;
            rw_q        <= 1'b0;
            tx_valid_q  <= 1'b0;
            rd_wait_q   <= 1'b0;
            rd_cap_q    <= 1'b0;
            reg_wr_q    <= 1'b0;
            reg_rd_q    <= 1'b0;
            reg_addr_q  <= 12'd0;
            reg_wdata_q <= 32'd0;
        end else begin
            reg_wr_q <= 1'b0;
            reg_rd_q <= 1'b0;

            if (cs_n_sync) begin
                bit_cnt_q  <= 6'd0;
                shift_rx_q <= 31'd0;
                rw_q       <= 1'b0;
                tx_valid_q <= 1'b0;
                rd_wait_q  <= 1'b0;
                rd_cap_q   <= 1'b0;
            end else begin
                // 2-cycle readback capture pipeline (core registers reg_rdata in 1 clk)
                if (rd_wait_q) begin
                    rd_wait_q <= 1'b0;
                    rd_cap_q  <= 1'b1;
                end else if (rd_cap_q) begin
                    rd_cap_q   <= 1'b0;
                    tx_shift_q <= reg_rdata;
                    tx_valid_q <= 1'b1;
                end

                if (sclk_rise) begin
                    if (bit_cnt_q < 6'd48) begin
                        shift_rx_q <= {shift_rx_q[29:0], mosi_sync};
                        bit_cnt_q  <= bit_cnt_q + 6'd1;

                        if (bit_cnt_q == 6'd15) begin
                            rw_q       <= shift_rx_q[14];
                            reg_addr_q <= {shift_rx_q[10:0], mosi_sync};
                            if (!shift_rx_q[14]) begin
                                reg_rd_q  <= 1'b1;
                                rd_wait_q <= 1'b1;
                            end
                        end else if (bit_cnt_q == 6'd47) begin
                            if (rw_q) begin
                                reg_wdata_q <= {shift_rx_q[30:0], mosi_sync};
                                reg_wr_q    <= 1'b1;
                            end
                        end
                    end
                end else if (sclk_fall) begin
                    if (tx_valid_q && (bit_cnt_q >= 6'd17) && (bit_cnt_q < 6'd48)) begin
                        tx_shift_q <= {tx_shift_q[30:0], 1'b0};
                    end
                end
            end
        end
    end

    assign spi_miso = (!cs_n_sync && tx_valid_q) ? tx_shift_q[31] : 1'b0;

    phonic_aegis_hex91_core #(
        .N_CH           (N_CH),
        .PERIOD_TICKS   (PERIOD_TICKS),
        .HALF_TICKS     (HALF_TICKS),
        .DEADTIME_TICKS (DEADTIME_TICKS)
    ) u_core (
        .clk             (clk),
        .rst_n           (rst_n),
        .en_gate_in      (en_gate_in),
        .fault_in        (fault_in),
        .pll_lock        (pll_lock),
        .reg_wr          (reg_wr_q),
        .reg_rd          (reg_rd_q),
        .reg_addr        (reg_addr_q),
        .reg_wdata       (reg_wdata_q),
        .reg_rdata       (reg_rdata),
        .reg_ready       (reg_ready),
        .armed_out       (armed_out),
        .commit_busy_out (commit_busy_out),
        .hw_safe_n_out   (hw_safe_n_out),
        .pwm_p           (pwm_p),
        .pwm_n           (pwm_n)
    );
endmodule
