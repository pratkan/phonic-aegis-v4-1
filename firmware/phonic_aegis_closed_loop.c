/* Phonic Aegis v4.1 - Deterministic Closed-Loop Pulse-Echo & 200 Hz Haptic Beam-Lock */
#include <stdint.h>
#include <math.h>

#define F_CARRIER_HZ      40000U
#define TX_BURST_CYCLES   8U          /* 200 us burst */
#define BLANK_WINDOW_US   400U        /* R_DMP (82R) ring-down clamp */
#define RX_WINDOW_US      10000U      /* 10 ms capture -> up to 1.71 m range */
#define ADC_SAMPLE_HZ     1000000U    /* 1 MSPS MCP6002 AFE sampling */
#define SPEED_OF_SOUND    343.0f
#define PITCH_M           0.01715f     /* 17.15 mm TCT40-16T pitch */

typedef enum {
    STATE_TX_BURST = 0,
    STATE_DAMP_BLANK,
    STATE_ADC_ECHO_CAPTURE,
    STATE_PHASE_UPDATE
} aegis_state_t;

static volatile aegis_state_t g_state = STATE_TX_BURST;
static uint16_t g_rx_buf[10000];
static uint8_t  g_ch_phase_ticks[8];  /* Timer phase offsets for CH0..CH7 */
static float    g_locked_range_m = 0.250f;

/* Hardware abstraction hooks (bind to STM32 TIM1/TIM2 + ADC1 DMA) */
extern void hw_pwm_enable_8ch(const uint8_t phase_ticks[8], uint16_t cycles);
extern void hw_pwm_tristate_all(void);
extern void hw_adc_dma_start(uint16_t *buf, uint32_t samples, uint32_t fs_hz);
extern void hw_timer_schedule_us(uint32_t delay_us);

void aegis_compute_focal_phases(float z_m, uint16_t timer_period_ticks) {
    const float lambda = SPEED_OF_SOUND / (float)F_CARRIER_HZ;
    for (uint8_t ch = 0; ch < 8; ch++) {
        float x = (-3.5f + (float)ch) * PITCH_M;
        float r_eff = sqrtf(x * x + (0.75f * PITCH_M) * (0.75f * PITCH_M));
        float dl = sqrtf(r_eff * r_eff + z_m * z_m) - z_m;
        float norm = fmodf(dl / lambda, 1.0f);
        if (norm < 0.0f) norm += 1.0f;
        g_ch_phase_ticks[ch] = (uint8_t)(norm * (float)timer_period_ticks);
    }
}

float aegis_detect_echo_range_m(const uint16_t *adc, uint32_t len, uint16_t mid_code, uint16_t thresh) {
    uint32_t peak_idx = 0;
    uint16_t peak_val = 0;
    for (uint32_t i = 0; i < len; i++) {
        uint16_t mag = (adc[i] > mid_code) ? (adc[i] - mid_code) : (mid_code - adc[i]);
        if (mag > thresh && mag > peak_val) {
            peak_val = mag;
            peak_idx = i;
        }
    }
    if (peak_idx == 0) return g_locked_range_m;
    float tof_s = ((float)BLANK_WINDOW_US + (float)peak_idx) * 1e-6f;
    return 0.5f * SPEED_OF_SOUND * tof_s;
}

void aegis_timer_isr(void) {
    switch (g_state) {
        case STATE_TX_BURST:
            hw_pwm_enable_8ch(g_ch_phase_ticks, TX_BURST_CYCLES);
            g_state = STATE_DAMP_BLANK;
            hw_timer_schedule_us(200U);
            break;

        case STATE_DAMP_BLANK:
            hw_pwm_tristate_all(); /* Let 82R R_DMP damp mechanical tail */
            g_state = STATE_ADC_ECHO_CAPTURE;
            hw_timer_schedule_us(BLANK_WINDOW_US);
            break;

        case STATE_ADC_ECHO_CAPTURE:
            hw_adc_dma_start(g_rx_buf, 10000U, ADC_SAMPLE_HZ);
            g_state = STATE_PHASE_UPDATE;
            hw_timer_schedule_us(RX_WINDOW_US);
            break;

        case STATE_PHASE_UPDATE:
            g_locked_range_m = aegis_detect_echo_range_m(g_rx_buf, 10000U, 2048U, 95U);
            aegis_compute_focal_phases(g_locked_range_m, 100U);
            g_state = STATE_TX_BURST;
            hw_timer_schedule_us(50U);
            break;
    }
}
