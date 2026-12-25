#ifndef PHONIC_AEGIS_V43_DSP_H
#define PHONIC_AEGIS_V43_DSP_H

#include <stdint.h>
#include <stdbool.h>
#include <math.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    float    current_gain_lin;
    uint32_t last_valid_ms;
    bool     armed;
} pa_interlock_t;

static inline float pa_interlock_step(pa_interlock_t *st, uint32_t now_ms,
                                      float dist_m, bool sensor_ok) {
    if (sensor_ok && dist_m > 0.02f && dist_m < 8.0f) {
        st->last_valid_ms = now_ms;
    }
    const bool stale = (now_ms - st->last_valid_ms) > 30u;
    if (!st->armed || stale || dist_m < 0.35f) {
        st->current_gain_lin = 0.0f;
        return 0.0f;
    }
    float target = 1.0f;
    if (dist_m < 0.75f) {
        target = 0.2512f; /* -12 dB cap */
    } else if (dist_m < 1.00f) {
        target = 0.2512f + ((dist_m - 0.75f) / 0.25f) * (1.0f - 0.2512f);
    }
    st->current_gain_lin += 0.35f * (target - st->current_gain_lin);
    return st->current_gain_lin;
}

typedef struct {
    float env;
    float atk_coeff;
    float rel_coeff;
    float fs_spl_db;
} pa_limiter_t;

static inline void pa_limiter_init(pa_limiter_t *lm, float fs_hz, float fs_spl_db) {
    lm->env = 0.0f;
    lm->atk_coeff = 1.0f - expf(-1.0f / (fs_hz * 0.0002f));
    lm->rel_coeff = 1.0f - expf(-1.0f / (fs_hz * 0.040f));
    lm->fs_spl_db = fs_spl_db;
}

static inline int16_t pa_limiter_process_q15(pa_limiter_t *lm, int16_t s_q15) {
    float x = (float)s_q15 * (1.0f / 32768.0f);
    float ax = fabsf(x);
    lm->env += (ax > lm->env ? lm->atk_coeff : lm->rel_coeff) * (ax - lm->env);
    if (lm->env < 1e-6f) return s_q15;

    float lvl = lm->fs_spl_db + 20.0f * log10f(lm->env);
    float g_db = 0.0f;
    if (lvl > 82.0f && lvl < 88.0f) {
        float d = lvl - 82.0f;
        g_db = -(d * d) / 12.0f;
    } else if (lvl >= 88.0f) {
        g_db = 85.0f - lvl;
    }
    float y = x * powf(10.0f, g_db * 0.05f);
    int32_t out = (int32_t)lrintf(y * 32768.0f);
    if (out > 32767) return 32767;
    if (out < -32768) return -32768;
    return (int16_t)out;
}

#define PA_NLMS_TAPS_16K 512

typedef struct {
    int16_t w_q15[PA_NLMS_TAPS_16K] __attribute__((aligned(16)));
    int32_t w_q31[PA_NLMS_TAPS_16K] __attribute__((aligned(16)));
    int16_t x_hist[PA_NLMS_TAPS_16K * 2] __attribute__((aligned(16)));
    int     head;
    int64_t energy_q30;
    int64_t eps_q30;
    int32_t mu_q15;
    int32_t mu_dtd_q15;
    uint32_t sat_clamps;
} pa_nlms512_t;

static inline int16_t pa_sat16(int64_t v, uint32_t *clamps) {
    if (v > 32767LL)  { (*clamps)++; return 32767; }
    if (v < -32768LL) { (*clamps)++; return -32768; }
    return (int16_t)v;
}

static inline int16_t pa_nlms512_step(pa_nlms512_t *st, int16_t x_ref, int16_t d_in, bool dtd_active) {
    int h = st->head;
    int16_t x_old = st->x_hist[h];
    st->x_hist[h] = x_ref;
    st->x_hist[h + PA_NLMS_TAPS_16K] = x_ref;
    const int16_t *xv = &st->x_hist[h];
    st->head = (h == 0) ? (PA_NLMS_TAPS_16K - 1) : (h - 1);

    st->energy_q30 += (int64_t)x_ref * x_ref - (int64_t)x_old * x_old;
    if (st->energy_q30 < 0) st->energy_q30 = 0;

    int64_t acc = 0;
    for (int k = 0; k < PA_NLMS_TAPS_16K; ++k) {
        acc += (int64_t)st->w_q15[k] * (int64_t)xv[k];
    }
    int16_t y_q15 = pa_sat16((acc + 16384LL) >> 15, &st->sat_clamps);
    int16_t e_q15 = pa_sat16((int64_t)d_in - (int64_t)y_q15, &st->sat_clamps);

    int32_t eff_mu = dtd_active ? st->mu_dtd_q15 : st->mu_q15;
    int64_t num = (int64_t)eff_mu * (int64_t)e_q15 * 8388608LL;
    int64_t den = st->energy_q30 + st->eps_q30;
    int64_t step_q23 = num / den;
    if (step_q23 >  268435455LL) step_q23 =  268435455LL;
    if (step_q23 < -268435455LL) step_q23 = -268435455LL;

    for (int k = 0; k < PA_NLMS_TAPS_16K; ++k) {
        int64_t dw = (step_q23 * (int64_t)xv[k] + 64LL) >> 7;
        int64_t wn = (int64_t)st->w_q31[k] + dw;
        if (wn >  2147483647LL) { wn =  2147483647LL; st->sat_clamps++; }
        if (wn < -2147483647LL) { wn = -2147483647LL; st->sat_clamps++; }
        st->w_q31[k] = (int32_t)wn;
        st->w_q15[k] = pa_sat16((wn + 32768LL) >> 16, &st->sat_clamps);
    }
    return e_q15;
}

#ifdef __cplusplus
}
#endif
#endif /* PHONIC_AEGIS_V43_DSP_H */
