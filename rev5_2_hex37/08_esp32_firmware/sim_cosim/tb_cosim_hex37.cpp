#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <cmath>
#include <cstring>
#include <vector>

#include "verilated.h"
#include "Vphonic_aegis_hex91_spi_top.h"
#include "pa_core.h"

static inline bool wide_bit(const VlWide<3> &w, int b) {
    return ((w[b / 32] >> (b % 32)) & 1U) != 0U;
}

struct RtlBench {
    Vphonic_aegis_hex91_spi_top *dut;
    uint64_t cycles = 0;
    uint64_t shoot_through_err = 0;
    uint64_t unused_ch_activity = 0;
    bool     check_unused = false;

    void tick() {
        dut->clk = 0;
        dut->eval();
        dut->clk = 1;
        dut->eval();
        cycles++;

        // Hardware invariant on EVERY 100 MHz clock: zero H-bridge shoot-through (11 forbidden)
        for (int w = 0; w < 3; ++w) {
            if (dut->pwm_p[w] & dut->pwm_n[w]) shoot_through_err++;
        }
        if (check_unused) {
            for (int ch = 37; ch < 91; ++ch) {
                if (wide_bit(dut->pwm_p, ch) || wide_bit(dut->pwm_n, ch)) {
                    unused_ch_activity++;
                }
            }
        }
    }

    void run_cycles(uint64_t n) {
        for (uint64_t i = 0; i < n; ++i) tick();
    }
};

// Mode-0 (CPOL=0, CPHA=0) 48-bit SPI Master @ 6.25 MHz (16 core clocks / SCLK period)
static int rtl_spi_xfer(void *ctx, const uint8_t tx[6], uint8_t rx[6]) {
    auto *b = static_cast<RtlBench *>(ctx);
    memset(rx, 0, 6);

    b->dut->spi_sclk = 0;
    b->dut->spi_cs_n = 0;
    b->run_cycles(8);

    for (int bit = 0; bit < 48; ++bit) {
        uint8_t mosi = (tx[bit / 8] >> (7 - (bit % 8))) & 1U;
        b->dut->spi_mosi = mosi;
        b->dut->spi_sclk = 0;
        b->run_cycles(8);

        // Sample MISO at rising edge of SCLK (standard Mode-0 master)
        uint8_t miso = b->dut->spi_miso & 1U;
        if (miso) rx[bit / 8] |= (uint8_t)(1U << (7 - (bit % 8)));

        b->dut->spi_sclk = 1;
        b->run_cycles(8);
    }

    b->dut->spi_sclk = 0;
    b->dut->spi_mosi = 0;
    b->run_cycles(8);
    b->dut->spi_cs_n = 1;
    b->run_cycles(8);
    return 0;
}

// Measure one full 40 kHz frame (2500 ticks): pos/neg pulse widths & pwm_p rising-edge tick
struct FrameMeasure {
    int pos_ticks[37] = {0};
    int neg_ticks[37] = {0};
    int rise_tick[37];
};

static FrameMeasure measure_frame(RtlBench &b) {
    FrameMeasure m;
    for (int i = 0; i < 37; ++i) m.rise_tick[i] = -1;

    bool prev_p[37];
    for (int i = 0; i < 37; ++i) prev_p[i] = wide_bit(b.dut->pwm_p, i);

    for (int t = 0; t < (int)PA_PERIOD_TICKS; ++t) {
        b.tick();
        for (int i = 0; i < 37; ++i) {
            bool p = wide_bit(b.dut->pwm_p, i);
            bool n = wide_bit(b.dut->pwm_n, i);
            if (p) m.pos_ticks[i]++;
            if (n) m.neg_ticks[i]++;
            if (p && !prev_p[i] && m.rise_tick[i] < 0) m.rise_tick[i] = t;
            prev_p[i] = p;
        }
    }
    return m;
}

#define CHECK(cond, msg, ...) do { \
    if (!(cond)) { \
        fprintf(stderr, "FAIL: " msg "\n", ##__VA_ARGS__); \
        return 1; \
    } \
} while (0)

int main(int argc, char **argv) {
    Verilated::commandArgs(argc, argv);
    auto *dut = new Vphonic_aegis_hex91_spi_top;
    RtlBench bench{dut};

    // Initial pin states
    dut->rst_n      = 0;
    dut->en_gate_in = 1;
    dut->fault_in   = 0;
    dut->pll_lock   = 1;
    dut->spi_cs_n   = 1;
    dut->spi_sclk   = 0;
    dut->spi_mosi   = 0;
    bench.run_cycles(20);
    dut->rst_n = 1;
    bench.run_cycles(20);

    pa_controller_t ctrl;
    pa_controller_bind(&ctrl, rtl_spi_xfer, &bench);

    // -------------------------------------------------------------------------
    // [C1] Power-on safe default & STATUS decode
    // -------------------------------------------------------------------------
    pa_fpga_status_t st;
    CHECK(pa_fpga_read_status(&ctrl, &st) == 0, "[C1] SPI status read failed");
    CHECK(!st.armed && st.hw_safe && st.kill_cause == 0,
          "[C1] Bad boot status raw=0x%08X", st.raw);
    CHECK(dut->armed_out == 0 && dut->hw_safe_n_out == 1, "[C1] Bad boot pins");
    printf("PASS [C1]: Safe boot STATUS=0x%08X (armed=0, hw_safe=1, kill=0)\n", st.raw);

    // -------------------------------------------------------------------------
    // [C2] Hex-37 Init (MODE_USER 37-ch mask + Hann025), SPI Readback, Zero DC & Isolation
    // -------------------------------------------------------------------------
    CHECK(pa_fpga_init_hex37(&ctrl, true, PA_SHE_OPT_DUTY_TICKS) == 0, "[C2] init_hex37 failed");
    CHECK(pa_fpga_arm(&ctrl, true) == 0, "[C2] arm failed");
    CHECK(pa_fpga_read_status(&ctrl, &st) == 0, "[C2] status read failed");
    CHECK(st.armed && st.mode_act == PA_MODE_USER && st.global_duty_act == 833,
          "[C2] Unexpected armed status raw=0x%08X (mode=%u duty=%u)", st.raw, st.mode_act, st.global_duty_act);

    uint32_t rb0 = 0, rb18 = 0, rb36 = 0;
    CHECK(pa_fpga_read_reg(&ctrl, pa_reg_ch_addr(0),  &rb0)  == 0, "[C2] rd ch0");
    CHECK(pa_fpga_read_reg(&ctrl, pa_reg_ch_addr(18), &rb18) == 0, "[C2] rd ch18");
    CHECK(pa_fpga_read_reg(&ctrl, pa_reg_ch_addr(36), &rb36) == 0, "[C2] rd ch36");
    CHECK(rb0 == pa_pack_ch_cfg(0, 256) && rb18 == pa_pack_ch_cfg(0, 1024) && rb36 == pa_pack_ch_cfg(0, 256),
          "[C2] Readback mismatch: ch0=0x%08X ch18=0x%08X ch36=0x%08X", rb0, rb18, rb36);

    bench.check_unused = true;
    bench.run_cycles(PA_PERIOD_TICKS); // settle 1 frame
    FrameMeasure fm0 = measure_frame(bench);
    CHECK(bench.unused_ch_activity == 0, "[C2] Unused ch 37..90 toggled (%llu)", (unsigned long long)bench.unused_ch_activity);
    CHECK(fm0.pos_ticks[18] == 833 && fm0.neg_ticks[18] == 833,
          "[C2] ch18 duty mismatch: pos=%d neg=%d", fm0.pos_ticks[18], fm0.neg_ticks[18]);
    CHECK(abs(fm0.pos_ticks[0] - 208) <= 1 && fm0.pos_ticks[0] == fm0.neg_ticks[0],
          "[C2] ch0 Hann duty mismatch: pos=%d neg=%d", fm0.pos_ticks[0], fm0.neg_ticks[0]);
    for (int i = 0; i < 37; ++i) {
        CHECK(fm0.pos_ticks[i] == fm0.neg_ticks[i] && fm0.pos_ticks[i] > 0,
              "[C2] ch%d DC imbalance or dead (pos=%d neg=%d)", i, fm0.pos_ticks[i], fm0.neg_ticks[i]);
    }
    printf("PASS [C2]: Hex-37 MODE_USER active (37/37 zero-DC, ch18=%d/%d, ch0=%d/%d, ch37..90=0)\n",
           fm0.pos_ticks[18], fm0.neg_ticks[18], fm0.pos_ticks[0], fm0.neg_ticks[0]);

    // -------------------------------------------------------------------------
    // [C3] +15.0 deg Azimuth Steering -- Bit-Exact Hardware Edge Offset Check
    // -------------------------------------------------------------------------
    CHECK(pa_fpga_steer_and_commit(&ctrl, +15.0f, 0.0f, 0.0f) == 0, "[C3] steer +15 failed");
    CHECK(ctrl.delays_ticks[18] == 0, "[C3] Center ch18 delay must be 0, got %u", ctrl.delays_ticks[18]);
    CHECK(((ctrl.delays_ticks[0] + ctrl.delays_ticks[36]) % PA_PERIOD_TICKS) == 0,
          "[C3] Asymmetric ch0=%u vs ch36=%u", ctrl.delays_ticks[0], ctrl.delays_ticks[36]);

    bench.run_cycles(PA_PERIOD_TICKS);
    FrameMeasure fm15 = measure_frame(bench);
    // Account for symmetric pulse centering: rise_tick_i = (delay_i + (HALF - duty_i)/2) mod PERIOD
    int d_ch18 = fm15.pos_ticks[18];
    int d_ch36 = fm15.pos_ticks[36];
    int expected_shift_36 = (int)((ctrl.delays_ticks[36] + (d_ch18 - d_ch36) / 2 + PA_PERIOD_TICKS) % PA_PERIOD_TICKS);
    int measured_shift_36 = (fm15.rise_tick[36] - fm15.rise_tick[18] + (int)PA_PERIOD_TICKS) % (int)PA_PERIOD_TICKS;
    int edge_err = abs(measured_shift_36 - expected_shift_36);
    if (edge_err > 1250) edge_err = 2500 - edge_err;
    CHECK(edge_err <= 1, "[C3] +15 deg hardware edge shift err=%d (meas=%d exp=%d, delay36=%u)",
          edge_err, measured_shift_36, expected_shift_36, ctrl.delays_ticks[36]);
    printf("PASS [C3]: +15.0 deg steer hardware edge match (c=%.2f m/s, ch36_delay=%u ticks, edge_err=%d tick)\n",
           ctrl.sound_speed_mps, ctrl.delays_ticks[36], edge_err);

    // -------------------------------------------------------------------------
    // [C4] Live BME680 c(T, RH, P) Drift Compensation (20C/50% -> 35C/80%)
    // -------------------------------------------------------------------------
    uint16_t d36_20c = ctrl.delays_ticks[36];
    float c_20c = ctrl.sound_speed_mps;
    CHECK(pa_fpga_update_env(&ctrl, 35.0f, 80.0f, 101325.0f, true) == 0, "[C4] update_env failed");
    uint16_t d36_35c = ctrl.delays_ticks[36];
    CHECK(ctrl.sound_speed_mps > c_20c + 8.0f && d36_35c < d36_20c,
          "[C4] Expected c increase & shorter delay: c=%.2f->%.2f d36=%u->%u",
          c_20c, ctrl.sound_speed_mps, d36_20c, d36_35c);
    uint32_t rb36_hot = 0;
    CHECK(pa_fpga_read_reg(&ctrl, pa_reg_ch_addr(36), &rb36_hot) == 0, "[C4] rd ch36 hot");
    CHECK((rb36_hot & 0xFFFU) == d36_35c, "[C4] Hot delay readback mismatch");
    printf("PASS [C4]: BME680 c(T,RH) compensation %.2f -> %.2f m/s (ch36 delay %u -> %u ticks)\n",
           c_20c, ctrl.sound_speed_mps, d36_20c, d36_35c);

    // -------------------------------------------------------------------------
    // [C5] Differential Piezo AFE VAD -> Berktay-PWAM Modulation -> FPGA Duty
    // -------------------------------------------------------------------------
    pa_afe_vad_t vad;
    pa_afe_vad_init(&vad);
    std::vector<int32_t> blk(64, 0);
    // Quiet floor (small deterministic noise ~1e-4 FS)
    uint16_t duty_quiet = 0;
    for (int k = 0; k < 20; ++k) {
        for (size_t i = 0; i < blk.size(); ++i) blk[i] = ((int32_t)((i * 37 + k * 13) % 17) - 8) * 100;
        duty_quiet = pa_afe_vad_process_block(&vad, blk.data(), blk.size());
    }
    CHECK(!vad.voice_active && duty_quiet == 0, "[C5] False VAD trigger on noise floor (duty=%u)", duty_quiet);

    // Active vocal onset (~200 Hz sinusoid @ ~0.12 FS)
    uint16_t duty_voice = 0;
    for (int k = 0; k < 12; ++k) {
        for (size_t i = 0; i < blk.size(); ++i) {
            double ph = 2.0 * 3.141592653589793 * 200.0 * (double)(k * 64 + i) / 48000.0;
            blk[i] = (int32_t)(0.12 * 8388608.0 * sin(ph));
        }
        duty_voice = pa_afe_vad_process_block(&vad, blk.data(), blk.size());
    }
    CHECK(vad.voice_active && duty_voice > 100 && duty_voice <= PA_SHE_OPT_DUTY_TICKS,
          "[C5] VAD failed to activate on voice burst (active=%d duty=%u)", vad.voice_active, duty_voice);
    CHECK(pa_fpga_set_duty_and_commit(&ctrl, duty_voice) == 0, "[C5] set_duty failed");
    bench.run_cycles(PA_PERIOD_TICKS);
    FrameMeasure fm_vad = measure_frame(bench);
    CHECK(fm_vad.pos_ticks[18] == (int)duty_voice && fm_vad.neg_ticks[18] == (int)duty_voice,
          "[C5] Hardware ch18 duty=%d/%d != Berktay VAD duty=%u",
          fm_vad.pos_ticks[18], fm_vad.neg_ticks[18], duty_voice);
    printf("PASS [C5]: Piezo AFE VAD -> Berktay-PWAM duty=%u verified on ch18 (%d/%d ticks)\n",
           duty_voice, fm_vad.pos_ticks[18], fm_vad.neg_ticks[18]);

    // -------------------------------------------------------------------------
    // [C6] Combinational Zero-Cycle Hardware Kill (en_gate_in=0) & Interlock Recovery
    // -------------------------------------------------------------------------
    CHECK(pa_fpga_set_duty_and_commit(&ctrl, PA_SHE_OPT_DUTY_TICKS) == 0, "[C6] restore duty");
    // Advance until ch18 is actively driving HIGH
    int guard = 0;
    while (!wide_bit(dut->pwm_p, 18) && guard++ < 5000) bench.tick();
    CHECK(wide_bit(dut->pwm_p, 18), "[C6] Failed to catch active pulse on ch18");

    // Drop en_gate_in combinatorially (NO clock edge!)
    dut->en_gate_in = 0;
    dut->eval();
    CHECK(dut->hw_safe_n_out == 0 && dut->armed_out == 0, "[C6] hw_safe_n/armed_out did not drop in 0 cycles");
    CHECK((dut->pwm_p[0] | dut->pwm_p[1] | dut->pwm_p[2] | dut->pwm_n[0] | dut->pwm_n[1] | dut->pwm_n[2]) == 0,
          "[C6] PWM outputs did not zero combinatorially on en_gate_in=0");

    bench.run_cycles(16);
    CHECK(pa_fpga_arm(&ctrl, false) == -1, "[C6] Arm MUST be blocked while en_gate_in=0");

    // Release en_gate_in=1: must remain DISARMED with kill_cause[0] latched
    dut->en_gate_in = 1;
    bench.run_cycles(16);
    CHECK(pa_fpga_read_status(&ctrl, &st) == 0, "[C6] read status post-kill");
    CHECK(!st.armed && st.hw_safe && (st.kill_cause & PA_KILL_EN_GATE),
          "[C6] Expected latched kill_cause[0] & disarmed, got raw=0x%08X", st.raw);
    CHECK(pa_fpga_arm(&ctrl, true) == 0, "[C6] Clean re-arm failed");
    CHECK(pa_fpga_read_status(&ctrl, &st) == 0 && st.armed && st.kill_cause == 0,
          "[C6] Post-recovery status bad raw=0x%08X", st.raw);
    printf("PASS [C6]: Zero-cycle combinational EN_GATE kill, blocked re-arm, latched cause & recovery\n");

    // -------------------------------------------------------------------------
    // [C7] Software SW_ESTOP Latch & Clean Release
    // -------------------------------------------------------------------------
    CHECK(pa_fpga_sw_estop(&ctrl, true) == 0, "[C7] sw_estop assert");
    bench.run_cycles(16);
    CHECK(pa_fpga_read_status(&ctrl, &st) == 0, "[C7] sw_estop status");
    CHECK(!st.armed && (st.kill_cause & PA_KILL_SW_ESTOP), "[C7] SW_ESTOP not latched raw=0x%08X", st.raw);
    CHECK((dut->pwm_p[0] | dut->pwm_p[1] | dut->pwm_n[0] | dut->pwm_n[1]) == 0, "[C7] PWM active under SW_ESTOP");
    CHECK(pa_fpga_sw_estop(&ctrl, false) == 0 && pa_fpga_arm(&ctrl, true) == 0, "[C7] SW_ESTOP clear/re-arm failed");
    printf("PASS [C7]: Software SW_ESTOP latched, muted & cleanly recovered\n");

    CHECK(bench.shoot_through_err == 0, "Shoot-through violations detected: %llu",
          (unsigned long long)bench.shoot_through_err);
    printf("\nCOSIM_ALL_PASS: 7/7 gates GREEN across %llu core cycles (0 shoot-through, 0 unused-ch toggles)\n",
           (unsigned long long)bench.cycles);

    delete dut;
    return 0;
}
