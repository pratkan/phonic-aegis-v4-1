#ifndef AEGIS_CORE_H
#define AEGIS_CORE_H

#include <stdbool.h>
#include <stdint.h>

#define AEGIS_NUM_CHANNELS       8
#define AEGIS_MCPWM_RES_HZ       160000000UL /* 6.25 ns / tick */
#define AEGIS_CARRIER_HZ         40000UL     /* 40.0 kHz */
#define AEGIS_PWM_PERIOD_TICKS   4000U       /* 25.0 us period (0.09 deg/tick) */
#define AEGIS_ARRAY_PITCH_M      0.01715f    /* 17.15 mm vertical column pitch */
#define AEGIS_TX_BURST_US        200.0f      /* 8 cycles @ 40 kHz */
#define AEGIS_BLANK_REV42_US     800.0f      /* 3-sigma -30 dB ring-down safe */
#define AEGIS_ADC_MIDSCALE       2048
#define AEGIS_ECHO_THRESH_COUNTS 180
#define AEGIS_C_MIN_MPS          320.0f      /* -18 C physical air floor */
#define AEGIS_C_MAX_MPS          370.0f      /* +64 C physical air ceiling */
#define AEGIS_C_NOMINAL_MPS      343.2f      /* 20 C fallback on BME280 NaN/fault */

typedef struct {
    float target_range_m;
    float iir_alpha;
    float blank_us;
    int   locked_frames;
    int   dropout_frames;
    int   fault_clamps;
} aegis_tracker_t;

void aegis_tracker_init(aegis_tracker_t *st, float init_range_m, float blank_us);

void aegis_compute_mcpwm_ticks(
    float target_z_m,
    float steer_deg,
    float c_mps,
    uint32_t out_start_ticks[AEGIS_NUM_CHANNELS]
);

void aegis_compute_tukey_burst_duties(
    int num_cycles,
    float tukey_alpha,
    uint32_t *out_duty_ticks
);

float aegis_process_adc_frame(
    aegis_tracker_t *st,
    const uint16_t *adc_samples,
    int num_samples,
    float c_mps,
    int *out_peak_env,
    int *out_peak_idx
);

#endif
