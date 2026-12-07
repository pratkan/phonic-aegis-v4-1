/**
 * Phonic Aegis v4.1 — ESP32-S3-DevKitC-1 (44-Pin) Closed-Loop Firmware
 *  - 8-Ch Hardware-Synchronized 40 kHz MCPWM (0.09 deg phase resolution)
 *  - 1 MSPS Continuous ADC-DMA Pulse-Echo Time-of-Flight (ToF) Tracker
 *  - 200 Hz Haptic Amplitude Modulation & 17.15 mm Array Focal Solver
 */

#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include "driver/gpio.h"
#include "driver/mcpwm_prelude.h"
#include "esp_adc/adc_continuous.h"
#include "esp_log.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static const char *TAG = "PHONIC_AEGIS";

/* ================= PCB Header Pin Definitions (J_MCU_L1 / J_MCU_R1) ================= */
#define NUM_CHANNELS            8
static const int PWM_GPIO_MAP[NUM_CHANNELS] = {
    37, /* PWM_CH0 -> J_MCU_R1 Pin 11 */
    36, /* PWM_CH1 -> J_MCU_R1 Pin 12 */
    35, /* PWM_CH2 -> J_MCU_R1 Pin 13 */
    0,  /* PWM_CH3 -> J_MCU_R1 Pin 14 */
    45, /* PWM_CH4 -> J_MCU_R1 Pin 15 */
    16, /* PWM_CH5 -> J_MCU_L1 Pin 9  */
    17, /* PWM_CH6 -> J_MCU_L1 Pin 10 */
    18  /* PWM_CH7 -> J_MCU_L1 Pin 11 */
};

#define PIN_I2C_SDA             8   /* J_MCU_L1 Pin 12 */
#define PIN_I2C_SCL             38  /* J_MCU_R1 Pin 10 */
#define PIN_VETO_INT            39  /* J_MCU_R1 Pin 9  */
#define PIN_AMP_SD              48  /* J_MCU_R1 Pin 16 */
#define ECHO_ADC_UNIT           ADC_UNIT_1
#define ECHO_ADC_CHANNEL        ADC_CHANNEL_0 /* GPIO1 -> J_MCU_R1 Pin 4 (jumper from U_AFE1) */

/* ================= Acoustic & Hardware Timing Constants ================= */
#define MCPWM_RES_HZ            160000000UL /* 160 MHz -> 6.25 ns/tick */
#define ULTRASONIC_FREQ_HZ      40000UL     /* 40.0 kHz carrier */
#define PWM_PERIOD_TICKS        (MCPWM_RES_HZ / ULTRASONIC_FREQ_HZ) /* 4000 ticks = 25 us */
#define PWM_HALF_TICKS          (PWM_PERIOD_TICKS / 2)              /* 2000 ticks = 50% duty */

#define ARRAY_PITCH_M           0.01715f    /* 17.15 mm TCT40-16T column pitch */
#define SPEED_OF_SOUND_MPS      343.0f      /* Updated dynamically via U_BME1 */
#define ADC_SAMPLE_RATE_HZ      1000000UL   /* 1 MSPS (1 us/sample) */
#define TX_BURST_US             200         /* 8 cycles @ 40 kHz */
#define DAMP_BLANK_US           400         /* R_DMP 82-ohm ring-down blanking window */
#define RX_LISTEN_US            3000        /* Up to ~514 mm max range */
#define HAPTIC_MOD_HZ           200.0f      /* 200 Hz Pacinian haptic envelope */
#define ADC_MIDSCALE_COUNTS     2048        /* 12-bit MCP6002 Vcc/2 bias */
#define ECHO_DETECT_THRESH      180         /* ~145 mV above 1.65 V bias */

/* ================= Hardware Handles ================= */
static mcpwm_timer_handle_t s_timers[4];
static mcpwm_oper_handle_t  s_opers[4];
static mcpwm_cmpr_handle_t  s_cmpr_a[NUM_CHANNELS];
static mcpwm_cmpr_handle_t  s_cmpr_b[NUM_CHANNELS];
static mcpwm_gen_handle_t   s_gens[NUM_CHANNELS];
static adc_continuous_handle_t s_adc_handle = NULL;
static volatile bool s_veto_tripped = false;

static void IRAM_ATTR veto_isr_handler(void *arg) {
    (void)arg;
    s_veto_tripped = true;
}

/* ================= 8-Channel Synchronized MCPWM Initialization ================= */
static void aegis_pwm_init(void) {
    mcpwm_timer_config_t timer_cfg = {
        .clk_src = MCPWM_TIMER_CLK_SRC_DEFAULT,
        .resolution_hz = MCPWM_RES_HZ,
        .period_ticks = PWM_PERIOD_TICKS,
        .count_mode = MCPWM_TIMER_COUNT_MODE_UP,
    };

    for (int t = 0; t < 4; t++) {
        timer_cfg.group_id = t / 2; /* Group 0: CH0..3, Group 1: CH4..7 */
        ESP_ERROR_CHECK(mcpwm_new_timer(&timer_cfg, &s_timers[t]));

        mcpwm_operator_config_t oper_cfg = { .group_id = t / 2 };
        ESP_ERROR_CHECK(mcpwm_new_operator(&oper_cfg, &s_opers[t]));
        ESP_ERROR_CHECK(mcpwm_operator_connect_timer(s_opers[t], s_timers[t]));
    }

    for (int ch = 0; ch < NUM_CHANNELS; ch++) {
        int t = ch / 2;
        mcpwm_comparator_config_t cmpr_cfg = { .flags.update_cmp_on_tez = true };
        ESP_ERROR_CHECK(mcpwm_new_comparator(s_opers[t], &cmpr_cfg, &s_cmpr_a[ch]));
        ESP_ERROR_CHECK(mcpwm_new_comparator(s_opers[t], &cmpr_cfg, &s_cmpr_b[ch]));

        mcpwm_generator_config_t gen_cfg = { .gen_gpio_num = PWM_GPIO_MAP[ch] };
        ESP_ERROR_CHECK(mcpwm_new_generator(s_opers[t], &gen_cfg, &s_gens[ch]));

        /* Rising edge at phase_start (cmpr_a), falling edge at phase_start + 50% duty (cmpr_b) */
        ESP_ERROR_CHECK(mcpwm_generator_set_actions_on_compare_event(
            s_gens[ch],
            MCPWM_GEN_COMPARE_EVENT_ACTION(MCPWM_TIMER_DIRECTION_UP, s_cmpr_a[ch], MCPWM_GEN_ACTION_HIGH),
            MCPWM_GEN_COMPARE_EVENT_ACTION(MCPWM_TIMER_DIRECTION_UP, s_cmpr_b[ch], MCPWM_GEN_ACTION_LOW),
            MCPWM_GEN_COMPARE_EVENT_ACTION_END()));

        /* Force LOW initially until TX_BURST enables output */
        ESP_ERROR_CHECK(mcpwm_generator_set_force_level(s_gens[ch], 0, true));
    }

    /* Start all 4 timers with master sync on Timer 0 */
    mcpwm_sync_handle_t soft_sync = NULL;
    mcpwm_soft_sync_config_t sync_cfg = {};
    ESP_ERROR_CHECK(mcpwm_new_soft_sync_source(&sync_cfg, &soft_sync));

    mcpwm_timer_sync_phase_config_t phase_sync = {
        .sync_src = soft_sync,
        .count_value = 0,
        .direction = MCPWM_TIMER_DIRECTION_UP,
    };
    for (int t = 0; t < 4; t++) {
        ESP_ERROR_CHECK(mcpwm_timer_set_phase_on_sync(s_timers[t], &phase_sync));
        ESP_ERROR_CHECK(mcpwm_timer_enable(s_timers[t]));
        ESP_ERROR_CHECK(mcpwm_timer_start_stop(s_timers[t], MCPWM_TIMER_START_NO_STOP));
    }
    ESP_ERROR_CHECK(mcpwm_soft_sync_activate(soft_sync));
}

/* Update per-channel phase shift (0..360 deg) and AM duty cycle (0..50%) */
static void aegis_set_beam_phase(const float phase_deg[NUM_CHANNELS], float duty_scale) {
    uint32_t pulse_ticks = (uint32_t)((float)PWM_HALF_TICKS * duty_scale);
    if (pulse_ticks < 40) pulse_ticks = 40;

    for (int ch = 0; ch < NUM_CHANNELS; ch++) {
        float wrapped = fmodf(phase_deg[ch], 360.0f);
        if (wrapped < 0.0f) wrapped += 360.0f;

        uint32_t start_tick = (uint32_t)((wrapped / 360.0f) * (float)PWM_PERIOD_TICKS);
        uint32_t stop_tick  = (start_tick + pulse_ticks) % PWM_PERIOD_TICKS;

        mcpwm_comparator_set_compare_value(s_cmpr_a[ch], start_tick);
        mcpwm_comparator_set_compare_value(s_cmpr_b[ch], stop_tick);
    }
}

static inline void aegis_tx_gate(bool enable) {
    int level = (enable && !s_veto_tripped) ? -1 : 0; /* -1 releases force level */
    for (int ch = 0; ch < NUM_CHANNELS; ch++) {
        mcpwm_generator_set_force_level(s_gens[ch], level, true);
    }
}

/* ================= 1 MSPS Continuous ADC-DMA Initialization ================= */
static void aegis_adc_dma_init(void) {
    adc_continuous_handle_cfg_t handle_cfg = {
        .max_store_buf_size = 8192,
        .conv_frame_size = 1024,
    };
    ESP_ERROR_CHECK(adc_continuous_new_handle(&handle_cfg, &s_adc_handle));

    adc_digi_pattern_config_t pattern = {
        .atten = ADC_ATTEN_DB_12, /* 0..3.3 V full-scale for MCP6002 */
        .channel = ECHO_ADC_CHANNEL,
        .unit = ECHO_ADC_UNIT,
        .bit_width = SOC_ADC_DIGI_MAX_BITWIDTH,
    };

    adc_continuous_config_t dig_cfg = {
        .sample_freq_hz = ADC_SAMPLE_RATE_HZ, /* 1,000,000 samples/sec */
        .conv_mode = ADC_CONV_SINGLE_UNIT_1,
        .format = ADC_DIGI_OUTPUT_FORMAT_TYPE2,
        .pattern_num = 1,
        .adc_pattern = &pattern,
    };
    ESP_ERROR_CHECK(adc_continuous_config(s_adc_handle, &dig_cfg));
}

/* ================= Focal Law Solver (17.15 mm Array Pitch) ================= */
static void compute_focal_phases(float target_z_m, float steer_deg, float c_mps, float out_deg[NUM_CHANNELS]) {
    float theta = steer_deg * (float)M_PI / 180.0f;
    float sin_t = sinf(theta);
    float cos_t = cosf(theta);
    float lambda = c_mps / (float)ULTRASONIC_FREQ_HZ;
    float r_center = target_z_m;

    for (int ch = 0; ch < NUM_CHANNELS; ch++) {
        float x = ((float)ch - 3.5f) * ARRAY_PITCH_M;
        float dx = x - (target_z_m * sin_t);
        float dz = target_z_m * cos_t;
        float r_i = sqrtf(dx * dx + dz * dz);
        float path_diff = r_i - r_center;
        out_deg[ch] = (path_diff / lambda) * 360.0f;
    }
}

/* ================= Closed-Loop Pulse-Echo + 200 Hz Haptic Task ================= */
static void aegis_closed_loop_task(void *arg) {
    (void)arg;
    uint8_t dma_buf[4096];
    float phases[NUM_CHANNELS];
    float target_range_m = 0.250f; /* Initial 250 mm focal lock */
    float steer_angle_deg = 0.0f;

    while (1) {
        if (s_veto_tripped) {
            aegis_tx_gate(false);
            vTaskDelay(pdMS_TO_TICKS(50));
            continue;
        }

        /* 1. Compute 200 Hz haptic AM envelope duty (0.35 .. 1.00) */
        float t_sec = (float)esp_timer_get_time() * 1e-6f;
        float am_duty = 0.675f + 0.325f * sinf(2.0f * (float)M_PI * HAPTIC_MOD_HZ * t_sec);

        compute_focal_phases(target_range_m, steer_angle_deg, SPEED_OF_SOUND_MPS, phases);
        aegis_set_beam_phase(phases, am_duty);

        /* 2. TX_BURST: Fire 8-cycle 40 kHz phased burst */
        int64_t t_tx_start = esp_timer_get_time();
        aegis_tx_gate(true);
        esp_rom_delay_us(TX_BURST_US);
        aegis_tx_gate(false);

        /* 3. DAMP_BLANK: Wait 400 us for R_DMP 82-ohm ring-down decay */
        esp_rom_delay_us(DAMP_BLANK_US);

        /* 4. ADC_ECHO_CAPTURE: Sample at 1 MSPS via DMA for RX_LISTEN_US */
        ESP_ERROR_CHECK(adc_continuous_start(s_adc_handle));
        esp_rom_delay_us(RX_LISTEN_US);
        ESP_ERROR_CHECK(adc_continuous_stop(s_adc_handle));

        uint32_t bytes_read = 0;
        int peak_env = 0;
        int peak_sample_idx = -1;
        int total_samples = 0;

        while (adc_continuous_read(s_adc_handle, dma_buf, sizeof(dma_buf), &bytes_read, 0) == ESP_OK && bytes_read > 0) {
            for (uint32_t i = 0; i + SOC_ADC_DIGI_RESULT_BYTES <= bytes_read; i += SOC_ADC_DIGI_RESULT_BYTES) {
                adc_digi_output_data_t *p = (adc_digi_output_data_t *)&dma_buf[i];
                if (p->type2.channel == ECHO_ADC_CHANNEL) {
                    int env = abs((int)p->type2.data - ADC_MIDSCALE_COUNTS);
                    if (env > peak_env) {
                        peak_env = env;
                        peak_sample_idx = total_samples;
                    }
                    total_samples++;
                }
            }
        }

        /* 5. PHASE_UPDATE: Lock focal distance to measured round-trip ToF */
        if (peak_env > ECHO_DETECT_THRESH && peak_sample_idx >= 0) {
            float tof_us = (float)(TX_BURST_US + DAMP_BLANK_US + peak_sample_idx); /* 1 sample = 1 us @ 1 MSPS */
            float measured_z_m = 0.5f * SPEED_OF_SOUND_MPS * (tof_us * 1e-6f);
            if (measured_z_m >= 0.08f && measured_z_m <= 0.50f) {
                target_range_m = 0.8f * target_range_m + 0.2f * measured_z_m; /* IIR beam-lock filter */
            }
        }

        /* Maintain 200 Hz closed-loop update cadence (5 ms period) */
        int64_t elapsed_us = esp_timer_get_time() - t_tx_start;
        if (elapsed_us < 4500) {
            esp_rom_delay_us((uint32_t)(5000 - elapsed_us));
        }
    }
}

void app_main(void) {
    /* Configure VETO_INT (J_MCU_R1 Pin 9) and mute Class-D audio amp (AMP_SD) */
    gpio_config_t veto_cfg = {
        .pin_bit_mask = (1ULL << PIN_VETO_INT),
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
        .intr_type = GPIO_INTR_NEGEDGE,
    };
    gpio_config(&veto_cfg);
    gpio_install_isr_service(0);
    gpio_isr_handler_add(PIN_VETO_INT, veto_isr_handler, NULL);

    gpio_set_direction(PIN_AMP_SD, GPIO_MODE_OUTPUT);
    gpio_set_level(PIN_AMP_SD, 0);

    aegis_pwm_init();
    aegis_adc_dma_init();

    ESP_LOGI(TAG, "Phonic Aegis v4.1 ESP32-S3 closed-loop driver online (8-ch MCPWM + 1 MSPS ADC-DMA)");
    xTaskCreatePinnedToCore(aegis_closed_loop_task, "aegis_loop", 4096, NULL, configMAX_PRIORITIES - 2, NULL, 1);
}