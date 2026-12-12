#include "aegis_core.h"
#include <math.h>
#include <stdlib.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

static float clamp_safe(float x, float lo, float hi, float fallback, int *fault_counter) {
    if (!isfinite(x)) {
        if (fault_counter) (*fault_counter)++;
        return fallback;
    }
    if (x < lo) {
        if (fault_counter) (*fault_counter)++;
        return lo;
    }
    if (x > hi) {
        if (fault_counter) (*fault_counter)++;
        return hi;
    }
    return x;
}

void aegis_tracker_init(aegis_tracker_t *st, float init_range_m, float blank_us) {
    st->fault_clamps = 0;
    st->target_range_m = clamp_safe(init_range_m, 0.08f, 0.55f, 0.250f, &st->fault_clamps);
    st->iir_alpha = 0.25f;
    st->blank_us = clamp_safe(blank_us, 200.0f, 2000.0f, AEGIS_BLANK_REV42_US, &st->fault_clamps);
    st->locked_frames = 0;
    st->dropout_frames = 0;
}

void aegis_compute_mcpwm_ticks(
    float target_z_m,
    float steer_deg,
    float c_mps,
    uint32_t out_start_ticks[AEGIS_NUM_CHANNELS]
) {
    float z = clamp_safe(target_z_m, 0.08f, 0.55f, 0.250f, NULL);
    float deg = clamp_safe(steer_deg, -14.5f, 14.5f, 0.0f, NULL);
    float c = clamp_safe(c_mps, AEGIS_C_MIN_MPS, AEGIS_C_MAX_MPS, AEGIS_C_NOMINAL_MPS, NULL);

    float theta = deg * ((float)M_PI / 180.0f);
    float sin_t = sinf(theta);
    float cos_t = cosf(theta);
    float lambda = c / (float)AEGIS_CARRIER_HZ;

    for (int ch = 0; ch < AEGIS_NUM_CHANNELS; ch++) {
        float x = ((float)ch - 3.5f) * AEGIS_ARRAY_PITCH_M;
        float dx = x - (z * sin_t);
        float dz = z * cos_t;
        float r_i = sqrtf(dx * dx + dz * dz);
        float path_diff = r_i - z;

        float phase_cycles = fmodf(path_diff / lambda, 1.0f);
        if (phase_cycles < 0.0f) {
            phase_cycles += 1.0f;
        }
        uint32_t tick = (uint32_t)lroundf(phase_cycles * (float)AEGIS_PWM_PERIOD_TICKS);
        out_start_ticks[ch] = tick % AEGIS_PWM_PERIOD_TICKS;
    }
}

void aegis_compute_tukey_burst_duties(
    int num_cycles,
    float tukey_alpha,
    uint32_t *out_duty_ticks
) {
    if (!out_duty_ticks || num_cycles <= 0) return;
    float alpha = clamp_safe(tukey_alpha, 0.0f, 1.0f, 0.5f, NULL);
    /* Fundamental Fourier amplitude of PWM with duty D in [0, 0.5] scales as sin(pi * D).
       Invert sin(pi * D) = w_tukey => D = asin(w_tukey) / pi so acoustic amplitude tracks exact Tukey taper. */
    for (int n = 0; n < num_cycles; n++) {
        float u = (num_cycles > 1) ? ((float)n + 0.5f) / (float)num_cycles : 0.5f;
        float w = 1.0f;
        if (alpha > 1e-4f) {
            if (u < 0.5f * alpha) {
                w = 0.5f * (1.0f - cosf((2.0f * (float)M_PI * u) / alpha));
            } else if (u > 1.0f - 0.5f * alpha) {
                w = 0.5f * (1.0f - cosf((2.0f * (float)M_PI * (1.0f - u)) / alpha));
            }
        }
        if (w < 0.0f) w = 0.0f;
        if (w > 1.0f) w = 1.0f;
        float duty = asinf(w) / (float)M_PI; /* [0.0 .. 0.5] */
        uint32_t ticks = (uint32_t)lroundf(duty * (float)AEGIS_PWM_PERIOD_TICKS);
        if (ticks > (AEGIS_PWM_PERIOD_TICKS / 2U)) ticks = AEGIS_PWM_PERIOD_TICKS / 2U;
        out_duty_ticks[n] = ticks;
    }
}

float aegis_process_adc_frame(
    aegis_tracker_t *st,
    const uint16_t *adc_samples,
    int num_samples,
    float c_mps,
    int *out_peak_env,
    int *out_peak_idx
) {
    if (!st || !adc_samples || num_samples < 16) {
        if (st) st->dropout_frames++;
        return st ? st->target_range_m : 0.250f;
    }

    float c = clamp_safe(c_mps, AEGIS_C_MIN_MPS, AEGIS_C_MAX_MPS, AEGIS_C_NOMINAL_MPS, &st->fault_clamps);

    const int win = 16;
    int running_sum = 0;
    int best_avg = 0;
    int best_idx = -1;

    for (int i = 0; i < num_samples; i++) {
        int rect = abs((int)adc_samples[i] - AEGIS_ADC_MIDSCALE);
        running_sum += rect;
        if (i >= win) {
            running_sum -= abs((int)adc_samples[i - win] - AEGIS_ADC_MIDSCALE);
        }
        if (i >= win - 1) {
            int avg = running_sum / win;
            if (avg > best_avg) {
                best_avg = avg;
                best_idx = i - (win / 2);
            }
        }
    }

    if (out_peak_env) *out_peak_env = best_avg;
    if (out_peak_idx) *out_peak_idx = best_idx;

    if (best_avg >= 115 && best_idx >= 0) {
        float tof_us = st->blank_us + (0.5f * AEGIS_TX_BURST_US) + (float)best_idx;
        float z_meas = 0.5f * c * (tof_us * 1e-6f);
        if (isfinite(z_meas) && z_meas >= 0.08f && z_meas <= 0.55f) {
            st->target_range_m = (1.0f - st->iir_alpha) * st->target_range_m + st->iir_alpha * z_meas;
            st->locked_frames++;
            return st->target_range_m;
        }
    }

    st->dropout_frames++;
    return st->target_range_m;
}