`timescale 1ns / 1ps
module phonic_aegis_hex37_i9_top (
    input  logic        clk_25m_in,
    input  logic        rst_n,
    input  logic        en_gate_in,
    input  logic        fault_in,
    input  logic        spi_cs_n,
    input  logic        spi_sclk,
    input  logic        spi_mosi,
    output logic        spi_miso,
    output logic        armed_out,
    output logic        commit_busy_out,
    output logic        hw_safe_n_out,
    output logic        dbg_hb_led,
    output logic [36:0] pwm_p,
    output logic [36:0] pwm_n
);
    logic clk_100m, pll_lock_int;

    ecp5_pll_25_to_100 u_pll (
        .clki   (clk_25m_in),
        .clko   (clk_100m),
        .locked (pll_lock_int)
    );

    logic [25:0] hb_cnt_q;
    always_ff @(posedge clk_100m or negedge rst_n) begin
        if (!rst_n) hb_cnt_q <= 26'd0;
        else        hb_cnt_q <= hb_cnt_q + 26'd1;
    end
    assign dbg_hb_led = pll_lock_int & hb_cnt_q[25];

    logic [90:0] full_pwm_p, full_pwm_n;
    phonic_aegis_hex91_spi_top #(
        .N_CH           (91),
        .PERIOD_TICKS   (12'd2500),
        .HALF_TICKS     (12'd1250),
        .DEADTIME_TICKS (4'd4)
    ) u_spi_top (
        .clk             (clk_100m),
        .rst_n           (rst_n),
        .en_gate_in      (en_gate_in),
        .fault_in        (fault_in),
        .pll_lock        (pll_lock_int),
        .spi_cs_n        (spi_cs_n),
        .spi_sclk        (spi_sclk),
        .spi_mosi        (spi_mosi),
        .spi_miso        (spi_miso),
        .armed_out       (armed_out),
        .commit_busy_out (commit_busy_out),
        .hw_safe_n_out   (hw_safe_n_out),
        .pwm_p           (full_pwm_p),
        .pwm_n           (full_pwm_n)
    );

    assign pwm_p = full_pwm_p[36:0];
    assign pwm_n = full_pwm_n[36:0];
endmodule
