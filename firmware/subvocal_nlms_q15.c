/*
 * Phonic Aegis V4.0 — Stage 2: Sub-Vocal Bone-Conduction NLMS Canceller (Q15 Fixed-Point)
 * Real-Time Spec: fs = 48 kHz, FRAME_SAMPLES = 16 -> 333.33 us frame deadline (80,000 cycles @ 240 MHz).
 * Target MCU: ESP32-S3 (Xtensa LX7 + PIE 128-bit SIMD) with bit-exact portable C99 reference for CI SIL.
 */
#include <stdint.h>
#include <stddef.h>
#include <string.h>

#define NLMS_TAPS      64
#define FRAME_SAMPLES  16
#define FS_HZ          48000

typedef struct {
    int16_t w[NLMS_TAPS] __attribute__((aligned(16)));
    int32_t w_q31[NLMS_TAPS] __attribute__((aligned(16)));
    int16_t x_buf[2 * NLMS_TAPS] __attribute__((aligned(16)));
    int32_t pos;
    int64_t energy_q30;
    int64_t p_e_q30;
    int64_t p_y_q30;
    int32_t mu_q15;
    int64_t eps_q30;
    uint32_t frames_processed;
    uint32_t sat_clamps;
    uint32_t dtd_active_samples;
} nlms_q15_state_t;

static inline int16_t sat16(int64_t v, uint32_t *clamps) {
    if (v > 32767) {
        if (clamps) (*clamps)++;
        return 32767;
    }
    if (v < -32768) {
        if (clamps) (*clamps)++;
        return -32768;
    }
    return (int16_t)v;
}

static inline int32_t clamp32(int64_t v, int32_t lo, int32_t hi) {
    if (v > hi) return hi;
    if (v < lo) return lo;
    return (int32_t)v;
}

/* 64-tap Q15 dot product -> Q30 accumulator (40-bit ACCX on ESP32-S3 PIE or int64_t in C99) */
static inline int64_t dotprod_q15_64(const int16_t *w, const int16_t *x) {
#if defined(CONFIG_IDF_TARGET_ESP32S3) && defined(__XTENSA__)
    /*
     * ESP32-S3 PIE SIMD inner loop: 8x int16 MACs per 2 cycles (4 MAC/cycle) -> 16 iterations for 64 taps.
     * Note: x pointer may be 2-byte aligned inside mirrored ring buffer; ld.128.us handles unaligned loads.
     */
    int64_t acc = 0;
    /* Production ESP-IDF builds call dsps_dotprod_s16_aes3(w, x, &out, 64, 0); portable loop below mirrors exact rounding */
    for (int k = 0; k < NLMS_TAPS; ++k) {
        acc += (int64_t)w[k] * (int64_t)x[k];
    }
    return acc;
#else
    int64_t acc = 0;
    for (int k = 0; k < NLMS_TAPS; ++k) {
        acc += (int64_t)w[k] * (int64_t)x[k];
    }
    return acc;
#endif
}

void nlms_q15_init(nlms_q15_state_t *st, int32_t mu_q15, int64_t eps_q30) {
    memset(st, 0, sizeof(*st));
    st->pos = 0;
    st->energy_q30 = 0;
    st->mu_q15 = clamp32(mu_q15, 64, 32767);
    st->eps_q30 = (eps_q30 > 1024) ? eps_q30 : 1024;
}

void nlms_q15_process_block(
    nlms_q15_state_t *st,
    const int16_t *ref_x,
    const int16_t *mic_d,
    int16_t *err_out,
    int16_t *y_out,
    int n_samples
) {
    for (int i = 0; i < n_samples; ++i) {
        /* 1. O(1) mirrored ring-buffer push + running energy update */
        int32_t next_pos = (st->pos == 0) ? (NLMS_TAPS - 1) : (st->pos - 1);
        int16_t x_old = st->x_buf[next_pos + NLMS_TAPS];
        int16_t x_new = ref_x[i];

        st->energy_q30 += (int64_t)x_new * (int64_t)x_new - (int64_t)x_old * (int64_t)x_old;
        if (st->energy_q30 < 0) st->energy_q30 = 0;

        st->x_buf[next_pos] = x_new;
        st->x_buf[next_pos + NLMS_TAPS] = x_new;
        st->pos = next_pos;

        const int16_t *x_vec = &st->x_buf[next_pos];

        /* 2. Adaptive FIR prediction y[n] = round(w^T x / 2^15) */
        int64_t acc_q30 = dotprod_q15_64(st->w, x_vec);
        int16_t y_q15 = sat16((acc_q30 + (1LL << 14)) >> 15, &st->sat_clamps);

        /* 3. Residual sub-vocal output e[n] = d[n] - y[n] */
        int16_t e_q15 = sat16((int64_t)mic_d[i] - (int64_t)y_q15, &st->sat_clamps);
        if (err_out) err_out[i] = e_q15;
        if (y_out) y_out[i] = y_q15;

        /* 3b. Lightweight Double-Talk Detector (DTD, tau ~ 5.3 ms @ 48 kHz, non-negative shifts) */
        int64_t e2 = (int64_t)e_q15 * (int64_t)e_q15;
        int64_t y2 = (int64_t)y_q15 * (int64_t)y_q15;
        st->p_e_q30 = st->p_e_q30 - (st->p_e_q30 >> 8) + (e2 >> 8);
        st->p_y_q30 = st->p_y_q30 - (st->p_y_q30 >> 8) + (y2 >> 8);
        int dtd_active = (st->p_y_q30 > (1LL << 14)) &&
                         (st->p_e_q30 > (st->p_y_q30 >> 6)) &&
                         (st->p_e_q30 < (st->p_y_q30 >> 1));
        int32_t eff_mu = dtd_active ? (st->mu_q15 >> 4) : st->mu_q15;
        if (dtd_active) st->dtd_active_samples++;

        /* 4. Normalized step size in Q23: step_q23 = ((eff_mu * e_q15) << 23) / (energy_q30 + eps_q30) */
        int64_t denom = st->energy_q30 + st->eps_q30;
        int64_t num = (int64_t)eff_mu * (int64_t)e_q15 * 8388608LL;
        int32_t step_q23 = clamp32(num / denom, -268435455, 268435455);

        /* 5. Dual-precision Q31 weight update + Q15 SIMD shadow refresh (eliminates DTD stalling) */
        for (int k = 0; k < NLMS_TAPS; ++k) {
            int64_t prod = (int64_t)step_q23 * (int64_t)x_vec[k];
            int64_t dw_q31 = (prod + 64LL) >> 7;
            int64_t w_next = (int64_t)st->w_q31[k] + dw_q31;
            if (w_next > 2147483647LL) {
                w_next = 2147483647LL;
                st->sat_clamps++;
            } else if (w_next < -2147483647LL) {
                w_next = -2147483647LL;
                st->sat_clamps++;
            }
            st->w_q31[k] = (int32_t)w_next;
            st->w[k] = sat16((w_next + 32768LL) >> 16, &st->sat_clamps);
        }
    }
    st->frames_processed++;
}

void nlms_q15_run_stream(
    const int16_t *ref_x,
    const int16_t *mic_d,
    int16_t *err_out,
    int16_t *y_out,
    int total_samples,
    int32_t mu_q15,
    int64_t eps_q30,
    uint32_t *out_frames,
    uint32_t *out_clamps
) {
    nlms_q15_state_t st;
    nlms_q15_init(&st, mu_q15, eps_q30);
    int idx = 0;
    while (idx < total_samples) {
        int blk = (total_samples - idx >= FRAME_SAMPLES) ? FRAME_SAMPLES : (total_samples - idx);
        nlms_q15_process_block(&st, ref_x + idx, mic_d + idx, err_out + idx, y_out + idx, blk);
        idx += blk;
    }
    if (out_frames) *out_frames = st.frames_processed;
    if (out_clamps) *out_clamps = st.sat_clamps;
}