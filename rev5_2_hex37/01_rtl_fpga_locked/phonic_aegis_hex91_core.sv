// =============================================================================
// Phonic Aegis Rev 5.1 -- D-Hex91 91-Channel 3-Level PWM Beamformer Core (v4)
// Clock:   100 MHz | Carrier: 40 kHz (2500 ticks/cycle, 0.144 deg/LSB)
// Drive:   3-level BTL (+V=10, 0V=00, -V=01, 11=forbidden)
//          D = 833/1250 = 0.6664 nulls H3 @ 120 kHz to ~0.048% (-66.4 dBc)
// v4 Arch: Dual 128x23 SDP Block RAMs (mem_scan + mem_rd) with 91-bit async-
//          reset ch_written_q mask (zero 91:1 combinational OR-reduction trees)
//          + 5-stage pipelined ST_SCAN (decoupling DP16KD -> MULT18X18D ->
//          edge math -> FF broadcast) + registered next_cnt_q/next_cnt_opp_q
//          for >100 MHz ECP5-45F speed -6 timing closure.
// =============================================================================

`timescale 1ns / 1ps

module hex91_ch_pwm #(
    parameter int          CH_ID          = 0,
    parameter logic [3:0]  DEADTIME_TICKS = 4'd4
) (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        hw_safe_n,
    input  logic        armed_sync,
    input  logic [11:0] next_cnt,
    input  logic [11:0] next_cnt_opp,
    input  logic        scan_en,
    input  logic [6:0]  scan_id,
    input  logic [11:0] scan_p_rise,
    input  logic [11:0] scan_p_fall,
    input  logic        scan_init_p1,
    input  logic        scan_init_n1,
    input  logic        scan_ch_en,
    input  logic        swap_en,
    output logic        pwm_p,
    output logic        pwm_n
);
    /* verilator lint_off WIDTHTRUNC */
    localparam logic [6:0] CH_ID_7 = CH_ID;
    /* verilator lint_on WIDTHTRUNC */
    localparam logic [3:0] DT_LOAD = DEADTIME_TICKS - 4'd1;

    logic [11:0] p_rise_pre_q, p_fall_pre_q;
    logic        init_p1_pre_q, init_n1_pre_q, en_pre_q;
    logic [11:0] p_rise_act_q, p_fall_act_q;
    logic        en_act_q, in_p_q, in_n_q;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            p_rise_pre_q  <= 12'd0;
            p_fall_pre_q  <= 12'd0;
            init_p1_pre_q <= 1'b0;
            init_n1_pre_q <= 1'b0;
            en_pre_q      <= 1'b0;
            p_rise_act_q  <= 12'd0;
            p_fall_act_q  <= 12'd0;
            en_act_q      <= 1'b0;
            in_p_q        <= 1'b0;
            in_n_q        <= 1'b0;
        end else begin
            if (scan_en && (scan_id == CH_ID_7)) begin
                p_rise_pre_q  <= scan_p_rise;
                p_fall_pre_q  <= scan_p_fall;
                init_p1_pre_q <= scan_init_p1;
                init_n1_pre_q <= scan_init_n1;
                en_pre_q      <= scan_ch_en;
            end
            if (swap_en) begin
                p_rise_act_q <= p_rise_pre_q;
                p_fall_act_q <= p_fall_pre_q;
                en_act_q     <= en_pre_q;
                in_p_q       <= init_p1_pre_q;
                in_n_q       <= init_n1_pre_q;
            end else begin
                if (next_cnt == p_rise_act_q)          in_p_q <= en_act_q;
                else if (next_cnt == p_fall_act_q)     in_p_q <= 1'b0;
                if (next_cnt_opp == p_rise_act_q)      in_n_q <= en_act_q;
                else if (next_cnt_opp == p_fall_act_q) in_n_q <= 1'b0;
            end
        end
    end

    logic want_p, want_n, out_p_q, out_n_q;
    logic [3:0] dt_cnt_q;
    assign want_p = in_p_q & armed_sync;
    assign want_n = in_n_q & armed_sync;

    always_ff @(posedge clk or negedge hw_safe_n) begin
        if (!hw_safe_n) begin
            out_p_q  <= 1'b0;
            out_n_q  <= 1'b0;
            dt_cnt_q <= 4'd0;
        end else if (out_p_q) begin
            if (!want_p) begin
                out_p_q  <= 1'b0;
                out_n_q  <= 1'b0;
                dt_cnt_q <= DT_LOAD;
            end
        end else if (out_n_q) begin
            if (!want_n) begin
                out_p_q  <= 1'b0;
                out_n_q  <= 1'b0;
                dt_cnt_q <= DT_LOAD;
            end
        end else if (dt_cnt_q != 4'd0) begin
            dt_cnt_q <= dt_cnt_q - 4'd1;
        end else if (want_p && !want_n) begin
            out_p_q <= 1'b1;
            out_n_q <= 1'b0;
        end else if (want_n && !want_p) begin
            out_p_q <= 1'b0;
            out_n_q <= 1'b1;
        end
    end

    assign pwm_p = out_p_q & hw_safe_n;
    assign pwm_n = out_n_q & hw_safe_n;
endmodule


module phonic_aegis_hex91_core #(
    parameter int          N_CH           = 91,
    parameter logic [11:0] PERIOD_TICKS   = 12'd2500,
    parameter logic [11:0] HALF_TICKS     = 12'd1250,
    parameter logic [3:0]  DEADTIME_TICKS = 4'd4
) (
    input  logic            clk,
    input  logic            rst_n,
    input  logic            en_gate_in,
    input  logic            fault_in,
    input  logic            pll_lock,
    input  logic            reg_wr,
    input  logic            reg_rd,
    input  logic [11:0]     reg_addr,
    input  logic [31:0]     reg_wdata,
    output logic [31:0]     reg_rdata,
    output logic            reg_ready,
    output logic            armed_out,
    output logic            commit_busy_out,
    output logic            hw_safe_n_out,
    output logic [N_CH-1:0] pwm_p,
    output logic [N_CH-1:0] pwm_n
);
    localparam logic [11:0] MAX_DUTY_12 = HALF_TICKS - {7'd0, DEADTIME_TICKS, 1'b0};
    localparam logic [10:0] MAX_DUTY_11 = MAX_DUTY_12[10:0];
    localparam logic [11:0] OPP_INIT    = HALF_TICKS + 12'd1;
    localparam logic [10:0] Q10_ONE     = 11'd1024;
    localparam logic [6:0]  LAST_CH     = 7'd90;

    localparam logic [2:0]  MODE_MUTE     = 3'd0;
    localparam logic [2:0]  MODE_UNIFORM  = 3'd1;
    localparam logic [2:0]  MODE_HANN025  = 3'd2;
    localparam logic [2:0]  MODE_SPARSE16 = 3'd3;
    localparam logic [2:0]  MODE_USER     = 3'd4;

    localparam logic [1:0]  ST_IDLE       = 2'd0;
    localparam logic [1:0]  ST_SCAN       = 2'd1;
    localparam logic [1:0]  ST_DRAIN      = 2'd2;
    localparam logic [1:0]  ST_WAIT_FRAME = 2'd3;

    localparam logic [N_CH-1:0] SEED_SPARSE16_MASK =
        (91'd1 << 0)  | (91'd1 << 5)  | (91'd1 << 9)  | (91'd1 << 14) |
        (91'd1 << 28) | (91'd1 << 35) | (91'd1 << 40) | (91'd1 << 43) |
        (91'd1 << 50) | (91'd1 << 59) | (91'd1 << 62) | (91'd1 << 66) |
        (91'd1 << 76) | (91'd1 << 81) | (91'd1 << 85) | (91'd1 << 90);

    function automatic logic [10:0] hann_weight_q10(input logic [6:0] ch_idx);
        begin
            case (ch_idx)
                7'd0 : hann_weight_q10 = 11'd256; // q=-5, r=+0, S=25
                7'd1 : hann_weight_q10 = 11'd269; // q=-5, r=+1, S=21
                7'd2 : hann_weight_q10 = 11'd287; // q=-5, r=+2, S=19
                7'd3 : hann_weight_q10 = 11'd287; // q=-5, r=+3, S=19
                7'd4 : hann_weight_q10 = 11'd269; // q=-5, r=+4, S=21
                7'd5 : hann_weight_q10 = 11'd256; // q=-5, r=+5, S=25
                7'd6 : hann_weight_q10 = 11'd269; // q=-4, r=-1, S=21
                7'd7 : hann_weight_q10 = 11'd329; // q=-4, r=+0, S=16
                7'd8 : hann_weight_q10 = 11'd394; // q=-4, r=+1, S=13
                7'd9 : hann_weight_q10 = 11'd421; // q=-4, r=+2, S=12
                7'd10: hann_weight_q10 = 11'd394; // q=-4, r=+3, S=13
                7'd11: hann_weight_q10 = 11'd329; // q=-4, r=+4, S=16
                7'd12: hann_weight_q10 = 11'd269; // q=-4, r=+5, S=21
                7'd13: hann_weight_q10 = 11'd287; // q=-3, r=-2, S=19
                7'd14: hann_weight_q10 = 11'd394; // q=-3, r=-1, S=13
                7'd15: hann_weight_q10 = 11'd521; // q=-3, r=+0, S=9
                7'd16: hann_weight_q10 = 11'd605; // q=-3, r=+1, S=7
                7'd17: hann_weight_q10 = 11'd605; // q=-3, r=+2, S=7
                7'd18: hann_weight_q10 = 11'd521; // q=-3, r=+3, S=9
                7'd19: hann_weight_q10 = 11'd394; // q=-3, r=+4, S=13
                7'd20: hann_weight_q10 = 11'd287; // q=-3, r=+5, S=19
                7'd21: hann_weight_q10 = 11'd287; // q=-2, r=-3, S=19
                7'd22: hann_weight_q10 = 11'd421; // q=-2, r=-2, S=12
                7'd23: hann_weight_q10 = 11'd605; // q=-2, r=-1, S=7
                7'd24: hann_weight_q10 = 11'd759; // q=-2, r=+0, S=4
                7'd25: hann_weight_q10 = 11'd818; // q=-2, r=+1, S=3
                7'd26: hann_weight_q10 = 11'd759; // q=-2, r=+2, S=4
                7'd27: hann_weight_q10 = 11'd605; // q=-2, r=+3, S=7
                7'd28: hann_weight_q10 = 11'd421; // q=-2, r=+4, S=12
                7'd29: hann_weight_q10 = 11'd287; // q=-2, r=+5, S=19
                7'd30: hann_weight_q10 = 11'd269; // q=-1, r=-4, S=21
                7'd31: hann_weight_q10 = 11'd394; // q=-1, r=-3, S=13
                7'd32: hann_weight_q10 = 11'd605; // q=-1, r=-2, S=7
                7'd33: hann_weight_q10 = 11'd818; // q=-1, r=-1, S=3
                7'd34: hann_weight_q10 = 11'd951; // q=-1, r=+0, S=1
                7'd35: hann_weight_q10 = 11'd951; // q=-1, r=+1, S=1
                7'd36: hann_weight_q10 = 11'd818; // q=-1, r=+2, S=3
                7'd37: hann_weight_q10 = 11'd605; // q=-1, r=+3, S=7
                7'd38: hann_weight_q10 = 11'd394; // q=-1, r=+4, S=13
                7'd39: hann_weight_q10 = 11'd269; // q=-1, r=+5, S=21
                7'd40: hann_weight_q10 = 11'd256; // q=+0, r=-5, S=25
                7'd41: hann_weight_q10 = 11'd329; // q=+0, r=-4, S=16
                7'd42: hann_weight_q10 = 11'd521; // q=+0, r=-3, S=9
                7'd43: hann_weight_q10 = 11'd759; // q=+0, r=-2, S=4
                7'd44: hann_weight_q10 = 11'd951; // q=+0, r=-1, S=1
                7'd45: hann_weight_q10 = 11'd1024; // q=+0, r=+0, S=0
                7'd46: hann_weight_q10 = 11'd951; // q=+0, r=+1, S=1
                7'd47: hann_weight_q10 = 11'd759; // q=+0, r=+2, S=4
                7'd48: hann_weight_q10 = 11'd521; // q=+0, r=+3, S=9
                7'd49: hann_weight_q10 = 11'd329; // q=+0, r=+4, S=16
                7'd50: hann_weight_q10 = 11'd256; // q=+0, r=+5, S=25
                7'd51: hann_weight_q10 = 11'd269; // q=+1, r=-5, S=21
                7'd52: hann_weight_q10 = 11'd394; // q=+1, r=-4, S=13
                7'd53: hann_weight_q10 = 11'd605; // q=+1, r=-3, S=7
                7'd54: hann_weight_q10 = 11'd818; // q=+1, r=-2, S=3
                7'd55: hann_weight_q10 = 11'd951; // q=+1, r=-1, S=1
                7'd56: hann_weight_q10 = 11'd951; // q=+1, r=+0, S=1
                7'd57: hann_weight_q10 = 11'd818; // q=+1, r=+1, S=3
                7'd58: hann_weight_q10 = 11'd605; // q=+1, r=+2, S=7
                7'd59: hann_weight_q10 = 11'd394; // q=+1, r=+3, S=13
                7'd60: hann_weight_q10 = 11'd269; // q=+1, r=+4, S=21
                7'd61: hann_weight_q10 = 11'd287; // q=+2, r=-5, S=19
                7'd62: hann_weight_q10 = 11'd421; // q=+2, r=-4, S=12
                7'd63: hann_weight_q10 = 11'd605; // q=+2, r=-3, S=7
                7'd64: hann_weight_q10 = 11'd759; // q=+2, r=-2, S=4
                7'd65: hann_weight_q10 = 11'd818; // q=+2, r=-1, S=3
                7'd66: hann_weight_q10 = 11'd759; // q=+2, r=+0, S=4
                7'd67: hann_weight_q10 = 11'd605; // q=+2, r=+1, S=7
                7'd68: hann_weight_q10 = 11'd421; // q=+2, r=+2, S=12
                7'd69: hann_weight_q10 = 11'd287; // q=+2, r=+3, S=19
                7'd70: hann_weight_q10 = 11'd287; // q=+3, r=-5, S=19
                7'd71: hann_weight_q10 = 11'd394; // q=+3, r=-4, S=13
                7'd72: hann_weight_q10 = 11'd521; // q=+3, r=-3, S=9
                7'd73: hann_weight_q10 = 11'd605; // q=+3, r=-2, S=7
                7'd74: hann_weight_q10 = 11'd605; // q=+3, r=-1, S=7
                7'd75: hann_weight_q10 = 11'd521; // q=+3, r=+0, S=9
                7'd76: hann_weight_q10 = 11'd394; // q=+3, r=+1, S=13
                7'd77: hann_weight_q10 = 11'd287; // q=+3, r=+2, S=19
                7'd78: hann_weight_q10 = 11'd269; // q=+4, r=-5, S=21
                7'd79: hann_weight_q10 = 11'd329; // q=+4, r=-4, S=16
                7'd80: hann_weight_q10 = 11'd394; // q=+4, r=-3, S=13
                7'd81: hann_weight_q10 = 11'd421; // q=+4, r=-2, S=12
                7'd82: hann_weight_q10 = 11'd394; // q=+4, r=-1, S=13
                7'd83: hann_weight_q10 = 11'd329; // q=+4, r=+0, S=16
                7'd84: hann_weight_q10 = 11'd269; // q=+4, r=+1, S=21
                7'd85: hann_weight_q10 = 11'd256; // q=+5, r=-5, S=25
                7'd86: hann_weight_q10 = 11'd269; // q=+5, r=-4, S=21
                7'd87: hann_weight_q10 = 11'd287; // q=+5, r=-3, S=19
                7'd88: hann_weight_q10 = 11'd287; // q=+5, r=-2, S=19
                7'd89: hann_weight_q10 = 11'd269; // q=+5, r=-1, S=21
                7'd90: hann_weight_q10 = 11'd256; // q=+5, r=+0, S=25
                default: hann_weight_q10 = 11'd256;
            endcase
        end
    endfunction

    // -------------------------------------------------------------------------
    // Hardware EN_GATE Kill Latch & 2-FF Synchronizers (with sync_valid_q)
    // -------------------------------------------------------------------------
    logic hw_safe_n;
    assign hw_safe_n     = rst_n & en_gate_in & (~fault_in) & pll_lock;
    assign hw_safe_n_out = hw_safe_n;

    logic [1:0] en_gate_meta_q, fault_meta_q, pll_meta_q, sync_valid_q;
    logic       en_gate_sync, fault_sync, pll_lock_sync, hw_safe_sync;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            en_gate_meta_q <= 2'b00;
            fault_meta_q   <= 2'b11;
            pll_meta_q     <= 2'b00;
            sync_valid_q   <= 2'b00;
        end else begin
            en_gate_meta_q <= {en_gate_meta_q[0], en_gate_in};
            fault_meta_q   <= {fault_meta_q[0],   fault_in};
            pll_meta_q     <= {pll_meta_q[0],     pll_lock};
            sync_valid_q   <= {sync_valid_q[0],   1'b1};
        end
    end

    assign en_gate_sync  = en_gate_meta_q[1];
    assign fault_sync    = fault_meta_q[1];
    assign pll_lock_sync = pll_meta_q[1];
    assign hw_safe_sync  = en_gate_sync & (~fault_sync) & pll_lock_sync;

    logic       armed_q, sw_estop_q, arm_req_pulse, clr_cause_pulse;
    logic [3:0] kill_cause_q;

    always_ff @(posedge clk or negedge hw_safe_n) begin
        if (!hw_safe_n)                         armed_q <= 1'b0;
        else if (sw_estop_q)                    armed_q <= 1'b0;
        else if (arm_req_pulse && hw_safe_sync) armed_q <= 1'b1;
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            kill_cause_q <= 4'b0000;
        end else if (sync_valid_q[1]) begin
            if (clr_cause_pulse)
                kill_cause_q <= {sw_estop_q, ~pll_lock_sync, fault_sync, ~en_gate_sync};
            else
                kill_cause_q <= kill_cause_q | {sw_estop_q, ~pll_lock_sync, fault_sync, ~en_gate_sync};
        end
    end
    assign armed_out = armed_q & hw_safe_n;

    // -------------------------------------------------------------------------
    // Master 40 kHz Frame Counter + Registered Broadcast next_cnt_q / opp
    // -------------------------------------------------------------------------
    logic [11:0] master_cnt, next_cnt_q, next_cnt_opp_q;
    logic [31:0] frame_cnt;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            master_cnt     <= 12'd0;
            next_cnt_q     <= 12'd1;
            next_cnt_opp_q <= OPP_INIT;
            frame_cnt      <= 32'd0;
        end else begin
            master_cnt     <= next_cnt_q;
            next_cnt_q     <= (next_cnt_q == (PERIOD_TICKS - 12'd1)) ? 12'd0 : (next_cnt_q + 12'd1);
            next_cnt_opp_q <= (next_cnt_opp_q == (PERIOD_TICKS - 12'd1)) ? 12'd0 : (next_cnt_opp_q + 12'd1);
            if (master_cnt == (PERIOD_TICKS - 12'd1)) frame_cnt <= frame_cnt + 32'd1;
        end
    end

    localparam N_CNT_GRP = 23;
    logic [11:0] next_cnt_rep_q     [0:N_CNT_GRP-1];
    logic [11:0] next_cnt_opp_rep_q [0:N_CNT_GRP-1];
    logic        cnt_wrap_rep_q     [0:N_CNT_GRP-1];

    genvar gr;
    generate
        for (gr = 0; gr < N_CNT_GRP; gr = gr + 1) begin : gen_cnt_rep
            (* keep = "true" *) logic [11:0] cnt_loc_q;
            (* keep = "true" *) logic [11:0] cnt_opp_loc_q;
            (* keep = "true" *) logic        cnt_wrap_loc_q;
            always_ff @(posedge clk or negedge rst_n) begin
                if (!rst_n) begin
                    cnt_loc_q     <= 12'd1;
                    cnt_opp_loc_q  <= OPP_INIT;
                    cnt_wrap_loc_q <= 1'b0;
                end else begin
                    cnt_loc_q     <= (cnt_loc_q == (PERIOD_TICKS - 12'd1)) ? 12'd0 : (cnt_loc_q + 12'd1);
                    cnt_opp_loc_q  <= (cnt_opp_loc_q == (PERIOD_TICKS - 12'd1)) ? 12'd0 : (cnt_opp_loc_q + 12'd1);
                    cnt_wrap_loc_q <= (cnt_loc_q == (PERIOD_TICKS - 12'd1));
                end
            end
            assign next_cnt_rep_q[gr]     = cnt_loc_q;
            assign next_cnt_opp_rep_q[gr] = cnt_opp_loc_q;
            assign cnt_wrap_rep_q[gr]     = cnt_wrap_loc_q;
        end
    endgenerate

    // -------------------------------------------------------------------------
    // Register Address Decode & Dual 128x23 SDP Shadow Block RAMs
    // -------------------------------------------------------------------------
    logic [2:0]      mode_shd, mode_snap, mode_act;
    logic [10:0]     global_duty_shd, gduty_snap, global_duty_act;
    logic [N_CH-1:0] sparse_mask_shd, sparse_mask_snap;
    logic [N_CH-1:0] user_mask_shd, user_mask_snap, ch_written_q;

    logic        wr_aligned, rd_aligned, ch_addr_valid, ch_wr_en;
    logic        ch_hi_bank0, ch_hi_bank1, ch_sub27;
    logic [9:0]  word_addr;
    logic [6:0]  ch_bus_id;
    (* keep = "true" *) logic [5:0]  ch_wr_hi_oh;
    (* keep = "true" *) logic [15:0] ch_wr_lo_oh;
    logic [N_CH-1:0] ch_wr_mask;
    logic [11:0] wr_delay_wrapped;
    logic [10:0] wr_weight_clamped;

    assign wr_aligned        = reg_wr && (reg_addr[1:0] == 2'b00);
    assign rd_aligned        = reg_rd && (reg_addr[1:0] == 2'b00);
    assign word_addr         = reg_addr[11:2];
    assign ch_hi_bank0       = (word_addr[9:6] == 4'b0001);
    assign ch_hi_bank1       = (word_addr[9:6] == 4'b0010);
    assign ch_sub27          = ~word_addr[5] && !(word_addr[4] && word_addr[3] &&
                               (word_addr[2] || (word_addr[1] && word_addr[0])));
    assign ch_addr_valid     = ch_hi_bank0 || (ch_hi_bank1 && ch_sub27);
    assign ch_wr_en          = wr_aligned && ch_addr_valid;
    assign ch_bus_id         = {word_addr[7], word_addr[5:0]};
    assign ch_wr_hi_oh       = {
        ch_wr_en && (ch_bus_id[6:4] == 3'd5),
        ch_wr_en && (ch_bus_id[6:4] == 3'd4),
        ch_wr_en && (ch_bus_id[6:4] == 3'd3),
        ch_wr_en && (ch_bus_id[6:4] == 3'd2),
        ch_wr_en && (ch_bus_id[6:4] == 3'd1),
        ch_wr_en && (ch_bus_id[6:4] == 3'd0)
    };
    assign ch_wr_lo_oh       = {
        (ch_bus_id[3:0] == 4'd15), (ch_bus_id[3:0] == 4'd14),
        (ch_bus_id[3:0] == 4'd13), (ch_bus_id[3:0] == 4'd12),
        (ch_bus_id[3:0] == 4'd11), (ch_bus_id[3:0] == 4'd10),
        (ch_bus_id[3:0] == 4'd9),  (ch_bus_id[3:0] == 4'd8),
        (ch_bus_id[3:0] == 4'd7),  (ch_bus_id[3:0] == 4'd6),
        (ch_bus_id[3:0] == 4'd5),  (ch_bus_id[3:0] == 4'd4),
        (ch_bus_id[3:0] == 4'd3),  (ch_bus_id[3:0] == 4'd2),
        (ch_bus_id[3:0] == 4'd1),  (ch_bus_id[3:0] == 4'd0)
    };

    genvar gw;
    generate
        for (gw = 0; gw < N_CH; gw = gw + 1) begin : gen_ch_wr_mask
            assign ch_wr_mask[gw] = ch_wr_hi_oh[gw / 16] && ch_wr_lo_oh[gw % 16];
        end
    endgenerate
    assign wr_delay_wrapped  = (reg_wdata[11:0] >= PERIOD_TICKS) ?
                               (reg_wdata[11:0] - PERIOD_TICKS) : reg_wdata[11:0];
    assign wr_weight_clamped = (reg_wdata[26:16] > Q10_ONE) ? Q10_ONE : reg_wdata[26:16];

    logic [1:0] fsm_q;
    logic [6:0] scan_idx_q;
    logic       commit_req_pulse, commit_busy;

    assign commit_busy     = (fsm_q != ST_IDLE);
    assign commit_busy_out = commit_busy;

    (* ram_style = "distributed" *) logic [22:0] mem_scan [0:127];
    (* ram_style = "distributed" *) logic [22:0] mem_rd   [0:127];
    logic [22:0] bram_scan_q, bram_rd_q;

    always_ff @(posedge clk) begin
        if (ch_wr_en) begin
            mem_scan[ch_bus_id] <= {wr_weight_clamped, wr_delay_wrapped};
            mem_rd[ch_bus_id]   <= {wr_weight_clamped, wr_delay_wrapped};
        end
        bram_scan_q <= mem_scan[scan_idx_q];
        if (rd_aligned) bram_rd_q <= mem_rd[ch_bus_id];
    end

    // -------------------------------------------------------------------------
    // 5-Stage Pipelined Commit Scan Engine (every stage <=5 ns on ECP5 -6)
    //   S1:  BRAM read + Hann ROM + mask bit lookup
    //   S1B: Mode mux + reset-default override -> pure FF inputs to MULT18X18D
    //   S2:  Dedicated MULT18X18D multiply -> registered product
    //   S3:  Round/clamp duty + lo/hi + ph1 split
    //   S4:  p_rise/p_fall + init_p1/init_n1 -> registered broadcast to 91 ch
    // -------------------------------------------------------------------------
    logic        s1_valid_q, s1_written_q, s1_sparse_en_q, s1_user_en_q;
    logic [6:0]  s1_idx_q;
    logic [10:0] s1_hann_w_q, s1_user_w, s1_w_q10;
    logic [11:0] s1_delay;
    logic        s1_en_comb;

    assign s1_delay  = s1_written_q ? bram_scan_q[11:0]  : 12'd0;
    assign s1_user_w = s1_written_q ? bram_scan_q[22:12] : Q10_ONE;

    always_comb begin
        s1_en_comb = 1'b0;
        s1_w_q10   = 11'd0;
        case (mode_snap)
            MODE_MUTE:     begin s1_en_comb = 1'b0;           s1_w_q10 = 11'd0; end
            MODE_UNIFORM:  begin s1_en_comb = 1'b1;           s1_w_q10 = Q10_ONE; end
            MODE_HANN025:  begin s1_en_comb = 1'b1;           s1_w_q10 = s1_hann_w_q; end
            MODE_SPARSE16: begin s1_en_comb = s1_sparse_en_q; s1_w_q10 = s1_sparse_en_q ? Q10_ONE : 11'd0; end
            MODE_USER:     begin s1_en_comb = s1_user_en_q;   s1_w_q10 = s1_user_en_q   ? s1_user_w : 11'd0; end
            default:       begin s1_en_comb = 1'b0;           s1_w_q10 = 11'd0; end
        endcase
    end

    // Stage 1B regs (clean FF-to-DSP boundary)
    logic        s1b_valid_q, s1b_en_q;
    logic [6:0]  s1b_idx_q;
    logic [11:0] s1b_delay_q;
    logic [10:0] s1b_w_q10_q;
    logic [11:0] ph1_s1b;
    assign ph1_s1b = (s1b_delay_q[11:1] == 11'd0) ? {11'd0, ~s1b_delay_q[0]}
                                                  : ((PERIOD_TICKS + 12'd1) - s1b_delay_q);

    // Stage 2 regs (registered MULT18X18D output)
    logic        s2_valid_q, s2_en_q;
    logic [6:0]  s2_idx_q;
    logic [11:0] s2_delay_q, s2_ph1_q;
    logic [21:0] s2_mul_prod_q;
    /* verilator lint_off UNUSEDSIGNAL */
    logic [21:0] mul_round_s2;
    /* verilator lint_on UNUSEDSIGNAL */
    logic [10:0] duty_s2;
    logic        active_en_s2, ph1_neg_s2;
    logic [11:0] lo_s2, hi_s2, ph1_pos_s2;
    logic [12:0] ph1_diff_s2;

    assign mul_round_s2 = s2_mul_prod_q + 22'd512;
    assign duty_s2      = (mul_round_s2[21:10] > {1'b0, MAX_DUTY_11}) ? MAX_DUTY_11 : mul_round_s2[20:10];
    assign active_en_s2 = s2_en_q && (duty_s2 != 11'd0);
    assign lo_s2        = (HALF_TICKS - {1'b0, duty_s2}) >> 1;
    assign hi_s2        = (HALF_TICKS + {1'b0, duty_s2}) >> 1;
    assign ph1_diff_s2  = {1'b0, s2_ph1_q} - {1'b0, HALF_TICKS};
    assign ph1_neg_s2   = ~ph1_diff_s2[12];
    assign ph1_pos_s2   = ph1_neg_s2 ? ph1_diff_s2[11:0] : s2_ph1_q;

    // Stage 3 regs
    logic        s3_valid_q, s3_active_en_q, s3_ph1_neg_q;
    logic [6:0]  s3_idx_q;
    logic [11:0] s3_delay_q, s3_lo_q, s3_hi_q, s3_ph1_pos_q;
    logic [12:0] p_rise_raw_s3, p_fall_raw_s3;
    logic [11:0] p_rise_s3, p_fall_s3;
    logic        ph1_in_s3, init_p1_s3, init_n1_s3;

    assign p_rise_raw_s3 = {1'b0, s3_delay_q} + {1'b0, s3_lo_q};
    assign p_fall_raw_s3 = {1'b0, s3_delay_q} + {1'b0, s3_hi_q};
    assign p_rise_s3     = (p_rise_raw_s3 >= {1'b0, PERIOD_TICKS}) ? (p_rise_raw_s3[11:0] - PERIOD_TICKS) : p_rise_raw_s3[11:0];
    assign p_fall_s3     = (p_fall_raw_s3 >= {1'b0, PERIOD_TICKS}) ? (p_fall_raw_s3[11:0] - PERIOD_TICKS) : p_fall_raw_s3[11:0];
    assign ph1_in_s3     = s3_active_en_q && (s3_ph1_pos_q >= s3_lo_q) && (s3_ph1_pos_q < s3_hi_q);
    assign init_p1_s3    = ph1_in_s3 && (!s3_ph1_neg_q);
    assign init_n1_s3    = ph1_in_s3 && s3_ph1_neg_q;

    // Stage 4 regs (registered broadcast bus driving all 91 channels)
    logic        s4_valid_q, s4_ch_en_q, s4_init_p1_q, s4_init_n1_q;
    logic [6:0]  s4_idx_q;
    logic [11:0] s4_p_rise_q, s4_p_fall_q;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            sw_estop_q       <= 1'b0;
            arm_req_pulse    <= 1'b0;
            clr_cause_pulse  <= 1'b0;
            commit_req_pulse <= 1'b0;
            mode_shd         <= MODE_MUTE;
            mode_snap        <= MODE_MUTE;
            mode_act         <= MODE_MUTE;
            global_duty_shd  <= 11'd0;
            gduty_snap       <= 11'd0;
            global_duty_act  <= 11'd0;
            sparse_mask_shd  <= SEED_SPARSE16_MASK;
            sparse_mask_snap <= SEED_SPARSE16_MASK;
            user_mask_shd    <= {N_CH{1'b0}};
            user_mask_snap   <= {N_CH{1'b0}};
            ch_written_q     <= {N_CH{1'b0}};
            fsm_q            <= ST_IDLE;
            scan_idx_q       <= 7'd0;
            s1_valid_q       <= 1'b0;
            s1_idx_q         <= 7'd0;
            s1_written_q     <= 1'b0;
            s1_hann_w_q      <= 11'd256;
            s1_sparse_en_q   <= 1'b0;
            s1_user_en_q     <= 1'b0;
            s1b_valid_q      <= 1'b0;
            s1b_idx_q        <= 7'd0;
            s1b_en_q         <= 1'b0;
            s1b_delay_q      <= 12'd0;
            s1b_w_q10_q      <= 11'd0;
            s2_valid_q       <= 1'b0;
            s2_idx_q         <= 7'd0;
            s2_en_q          <= 1'b0;
            s2_delay_q       <= 12'd0;
            s2_ph1_q         <= 12'd1;
            s2_mul_prod_q    <= 22'd0;
            s3_valid_q       <= 1'b0;
            s3_idx_q         <= 7'd0;
            s3_active_en_q   <= 1'b0;
            s3_delay_q       <= 12'd0;
            s3_lo_q          <= 12'd0;
            s3_hi_q          <= 12'd0;
            s3_ph1_neg_q     <= 1'b0;
            s3_ph1_pos_q     <= 12'd0;
            s4_valid_q       <= 1'b0;
            s4_idx_q         <= 7'd0;
            s4_ch_en_q       <= 1'b0;
            s4_p_rise_q      <= 12'd0;
            s4_p_fall_q      <= 12'd0;
            s4_init_p1_q     <= 1'b0;
            s4_init_n1_q     <= 1'b0;
        end else begin
            arm_req_pulse    <= 1'b0;
            clr_cause_pulse  <= 1'b0;
            commit_req_pulse <= 1'b0;

            ch_written_q <= ch_written_q | ch_wr_mask;

            if (wr_aligned && (!ch_addr_valid)) begin
                case (word_addr)
                    10'h000: begin
                        commit_req_pulse <= reg_wdata[0];
                        arm_req_pulse    <= reg_wdata[1];
                        sw_estop_q       <= reg_wdata[2];
                        clr_cause_pulse  <= reg_wdata[3];
                    end
                    10'h002: mode_shd               <= reg_wdata[2:0];
                    10'h003: global_duty_shd        <= (reg_wdata[10:0] > MAX_DUTY_11) ? MAX_DUTY_11 : reg_wdata[10:0];
                    10'h004: sparse_mask_shd[31:0]  <= reg_wdata;
                    10'h005: sparse_mask_shd[63:32] <= reg_wdata;
                    10'h006: sparse_mask_shd[90:64] <= reg_wdata[26:0];
                    10'h007: user_mask_shd[31:0]    <= reg_wdata;
                    10'h008: user_mask_shd[63:32]   <= reg_wdata;
                    10'h009: user_mask_shd[90:64]   <= reg_wdata[26:0];
                    default: ;
                endcase
            end

            // Pipeline advance
            s1_valid_q     <= (fsm_q == ST_SCAN);
            s1_idx_q       <= scan_idx_q;
            s1_written_q   <= ch_written_q[scan_idx_q];
            s1_hann_w_q    <= hann_weight_q10(scan_idx_q);
            s1_sparse_en_q <= sparse_mask_snap[scan_idx_q];
            s1_user_en_q   <= user_mask_snap[scan_idx_q];

            s1b_valid_q    <= s1_valid_q;
            s1b_idx_q      <= s1_idx_q;
            s1b_en_q       <= s1_en_comb;
            s1b_delay_q    <= s1_delay;
            s1b_w_q10_q    <= s1_w_q10;

            s2_valid_q     <= s1b_valid_q;
            s2_idx_q       <= s1b_idx_q;
            s2_en_q        <= s1b_en_q;
            s2_delay_q     <= s1b_delay_q;
            s2_ph1_q       <= ph1_s1b;
            s2_mul_prod_q  <= {11'd0, gduty_snap} * {11'd0, s1b_w_q10_q};

            s3_valid_q     <= s2_valid_q;
            s3_idx_q       <= s2_idx_q;
            s3_active_en_q <= active_en_s2;
            s3_delay_q     <= s2_delay_q;
            s3_lo_q        <= lo_s2;
            s3_hi_q        <= hi_s2;
            s3_ph1_neg_q   <= ph1_neg_s2;
            s3_ph1_pos_q   <= ph1_pos_s2;

            s4_valid_q     <= s3_valid_q;
            s4_idx_q       <= s3_idx_q;
            s4_ch_en_q     <= s3_active_en_q;
            s4_p_rise_q    <= p_rise_s3;
            s4_p_fall_q    <= p_fall_s3;
            s4_init_p1_q   <= init_p1_s3;
            s4_init_n1_q   <= init_n1_s3;

            case (fsm_q)
                ST_IDLE: if (commit_req_pulse) begin
                    mode_snap        <= mode_shd;
                    gduty_snap       <= global_duty_shd;
                    sparse_mask_snap <= sparse_mask_shd;
                    user_mask_snap   <= user_mask_shd;
                    scan_idx_q       <= 7'd0;
                    fsm_q            <= ST_SCAN;
                end
                ST_SCAN: begin
                    if (scan_idx_q == LAST_CH) fsm_q <= ST_DRAIN;
                    else scan_idx_q <= scan_idx_q + 7'd1;
                end
                ST_DRAIN: if (s4_valid_q && (s4_idx_q == LAST_CH)) begin
                    fsm_q <= ST_WAIT_FRAME;
                end
                ST_WAIT_FRAME: if (master_cnt == 12'd0) begin
                    mode_act        <= mode_snap;
                    global_duty_act <= gduty_snap;
                    fsm_q           <= ST_IDLE;
                end
                default: fsm_q <= ST_IDLE;
            endcase
        end
    end

    // Synchronous 1-cycle register readback (channel reads served from mem_rd BRAM)
    logic        rd_is_ch_q, rd_ch_written_q;
    logic [31:0] reg_rdata_ctrl_q;

    assign reg_ready = 1'b1;
    assign reg_rdata = rd_is_ch_q
        ? (rd_ch_written_q ? {5'd0, bram_rd_q[22:12], 4'd0, bram_rd_q[11:0]}
                           : {5'd0, Q10_ONE, 4'd0, 12'd0})
        : reg_rdata_ctrl_q;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rd_is_ch_q       <= 1'b0;
            rd_ch_written_q  <= 1'b0;
            reg_rdata_ctrl_q <= 32'd0;
        end else if (rd_aligned) begin
            rd_is_ch_q <= ch_addr_valid;
            if (ch_addr_valid) rd_ch_written_q <= ch_written_q[ch_bus_id];
            else case (word_addr)
                10'h000: reg_rdata_ctrl_q <= {29'd0, sw_estop_q, 2'b00};
                10'h001: reg_rdata_ctrl_q <= {
                    5'd0, global_duty_act, 1'b0, mode_act, kill_cause_q, 2'b00,
                    hw_safe_sync, pll_lock_sync, fault_sync, en_gate_sync, commit_busy, armed_q
                };
                10'h002: reg_rdata_ctrl_q <= {29'd0, mode_shd};
                10'h003: reg_rdata_ctrl_q <= {21'd0, global_duty_shd};
                10'h004: reg_rdata_ctrl_q <= sparse_mask_shd[31:0];
                10'h005: reg_rdata_ctrl_q <= sparse_mask_shd[63:32];
                10'h006: reg_rdata_ctrl_q <= {5'd0, sparse_mask_shd[90:64]};
                10'h007: reg_rdata_ctrl_q <= user_mask_shd[31:0];
                10'h008: reg_rdata_ctrl_q <= user_mask_shd[63:32];
                10'h009: reg_rdata_ctrl_q <= {5'd0, user_mask_shd[90:64]};
                10'h00A: reg_rdata_ctrl_q <= frame_cnt;
                default: reg_rdata_ctrl_q <= 32'd0;
            endcase
        end
    end

    // -------------------------------------------------------------------------
    // 91x Lightweight Equality-Only Half-Wave Edge Channel Slices
    // -------------------------------------------------------------------------
    logic wait_frame_next;
    logic swap_en_rep_q [0:N_CNT_GRP-1];

    assign wait_frame_next = (fsm_q == ST_WAIT_FRAME) ||
                             ((fsm_q == ST_DRAIN) && s4_valid_q && (s4_idx_q == LAST_CH));

    genvar gs;
    generate
        for (gs = 0; gs < N_CNT_GRP; gs = gs + 1) begin : gen_swap_rep
            (* keep = "true" *) logic swap_loc_q;
            always_ff @(posedge clk or negedge rst_n) begin
                if (!rst_n) swap_loc_q <= 1'b0;
                else        swap_loc_q <= wait_frame_next && cnt_wrap_rep_q[gs];
            end
            assign swap_en_rep_q[gs] = swap_loc_q;
        end
    endgenerate

    genvar g;
    generate
        for (g = 0; g < N_CH; g = g + 1) begin : gen_ch
            hex91_ch_pwm #(.CH_ID(g), .DEADTIME_TICKS(DEADTIME_TICKS)) u_ch (
                .clk          (clk),
                .rst_n        (rst_n),
                .hw_safe_n    (hw_safe_n),
                .armed_sync   (armed_q),
                .next_cnt     (next_cnt_rep_q[g >> 2]),
                .next_cnt_opp (next_cnt_opp_rep_q[g >> 2]),
                .scan_en      (s4_valid_q),
                .scan_id      (s4_idx_q),
                .scan_p_rise  (s4_p_rise_q),
                .scan_p_fall  (s4_p_fall_q),
                .scan_init_p1 (s4_init_p1_q),
                .scan_init_n1 (s4_init_n1_q),
                .scan_ch_en   (s4_ch_en_q),
                .swap_en      (swap_en_rep_q[g >> 2]),
                .pwm_p        (pwm_p[g]),
                .pwm_n        (pwm_n[g])
            );
        end
    endgenerate
endmodule
