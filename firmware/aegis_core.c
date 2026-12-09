#include "aegis_core.h"
#include <math.h>
#include <stdlib.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

void aegis_tracker_init(aegis_tracker_t *st, float init_range_m, float blank_us) {
    st->target_range_m = init_range_m;
    st->iir_alpha = 0.25f;
    st->blank_us = blank_us;
    st->locked_frames = 0;
    st->dropout_frames = 0;
}

void aegis_compute_mcpwm_ticks(
    float target_z_m,
    float steer_deg,
    float c_mps,
    uint32_t out_start_ticks[AEGIS_NUM_CHANNELS]
) {
    float theta = steer_deg * ((float)M_PI / 180.0f);
    float sin_t = sinf(theta);
    float cos_t = cosf(theta);
    float lambda = c_mps / (float)AEGIS_CARRIER_HZ;

    for (int ch = 0; ch < AEGIS_NUM_CHANNELS; ch++) {
        float x = ((float)ch - 3.5f) * AEGIS_ARRAY_PITCH_M;
        float dx = x - (target_z_m * sin_t);
        float dz = target_z_m * cos_t;
        float r_i = sqrtf(dx * dx + dz * dz);
        float path_diff = r_i - target_z_m;

        float phase_cycles = fmodf(path_diff / lambda, 1.0f);
        if (phase_cycles < 0.0f) {
            phase_cycles += 1.0f;
        }
        uint32_t tick = (uint32_t)lroundf(phase_cycles * (float)AEGIS_PWM_PERIOD_TICKS);
        out_start_ticks[ch] = tick % AEGIS_PWM_PERIOD_TICKS;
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
    /* 16-us (~0.64-cycle) sliding rectified-envelope peak detector suppresses single-sample EMI spikes */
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

    /* 2/pi rectification factor: sine peak ~ 1.57 * rectified mean; threshold in rectified mean = 115 (~180 peak) */
    if (best_avg >= 115 && best_idx >= 0) {
        /* Unbiased center-of-burst to center-of-echo ToF (removes 0.5*TX_BURST group-delay bias) */
        float tof_us = st->blank_us + (0.5f * AEGIS_TX_BURST_US) + (float)best_idx;
        float z_meas = 0.5f * c_mps * (tof_us * 1e-6f);
        if (z_meas >= 0.08f && z_meas <= 0.55f) {
            st->target_range_m = (1.0f - st->iir_alpha) * st->target_range_m + st->iir_alpha * z_meas;
            st->locked_frames++;
            return st->target_range_m;
        }
    }

    /* Hold last locked focal depth cleanly during acoustic occlusion/dropout */
    st->dropout_frames++;
    return st->target_range_m;
}