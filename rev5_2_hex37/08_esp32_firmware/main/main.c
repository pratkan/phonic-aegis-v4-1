#include <math.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/semphr.h"
#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "driver/i2c_master.h"
#include "driver/i2s_std.h"
#include "esp_log.h"
#include "pa_board_b_pins.h"
#include "pa_core.h"
#include "pa_bme680.h"

static const char *TAG = "PA_HEX37";
static spi_device_handle_t s_spi_dev = NULL;
static i2s_chan_handle_t   s_i2s_rx  = NULL;
static pa_controller_t     s_ctrl;
static pa_bme680_t         s_bme;
static pa_afe_vad_t        s_vad;
static SemaphoreHandle_t   s_spi_mtx = NULL;
static volatile bool       s_afe_loop = false;

static int esp32_spi_xfer(void *ctx, const uint8_t tx[6], uint8_t rx[6]) {
    (void)ctx;
    spi_transaction_t t;
    memset(&t, 0, sizeof(t));
    t.length = 48; t.rxlength = 48; t.tx_buffer = tx; t.rx_buffer = rx;
    xSemaphoreTake(s_spi_mtx, portMAX_DELAY);
    esp_err_t err = spi_device_polling_transmit(s_spi_dev, &t);
    xSemaphoreGive(s_spi_mtx);
    return (err == ESP_OK) ? 0 : -1;
}

static void init_gpio_and_spi(void) {
    gpio_config_t out_cfg = { .pin_bit_mask = (1ULL << PA_PIN_FPGA_RST_N), .mode = GPIO_MODE_OUTPUT };
    gpio_config(&out_cfg);
    gpio_set_level(PA_PIN_FPGA_RST_N, 0);

    gpio_config_t in_cfg = {
        .pin_bit_mask = (1ULL << PA_PIN_FPGA_ARMED) | (1ULL << PA_PIN_FPGA_BUSY) | (1ULL << PA_PIN_FPGA_HW_SAFE_N),
        .mode = GPIO_MODE_INPUT, .pull_down_en = GPIO_PULLDOWN_ENABLE,
    };
    gpio_config(&in_cfg);

    spi_bus_config_t buscfg = {
        .mosi_io_num = PA_PIN_SPI_MOSI, .miso_io_num = PA_PIN_SPI_MISO, .sclk_io_num = PA_PIN_SPI_SCLK,
        .quadwp_io_num = -1, .quadhd_io_num = -1, .max_transfer_sz = 16,
    };
    ESP_ERROR_CHECK(spi_bus_initialize(SPI2_HOST, &buscfg, SPI_DMA_DISABLED));

    spi_device_interface_config_t devcfg = {
        .clock_speed_hz = PA_SPI_CLOCK_HZ, .mode = 0, .spics_io_num = PA_PIN_SPI_CS_N, .queue_size = 2,
    };
    ESP_ERROR_CHECK(spi_bus_add_device(SPI2_HOST, &devcfg, &s_spi_dev));
    vTaskDelay(pdMS_TO_TICKS(10));
    gpio_set_level(PA_PIN_FPGA_RST_N, 1);
    vTaskDelay(pdMS_TO_TICKS(5));
}

static void init_i2s_afe(void) {
    i2s_chan_config_t chan_cfg = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
    if (i2s_new_channel(&chan_cfg, NULL, &s_i2s_rx) != ESP_OK) return;
    i2s_std_config_t std_cfg = {
        .clk_cfg  = I2S_STD_CLK_DEFAULT_CONFIG(48000),
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_MONO),
        .gpio_cfg = {
            .mclk = (PA_PIN_I2S_MCLK_ECO >= 0) ? PA_PIN_I2S_MCLK_ECO : I2S_GPIO_UNUSED,
            .bclk = PA_PIN_I2S_BCK, .ws = PA_PIN_I2S_LRCK, .dout = I2S_GPIO_UNUSED, .din = PA_PIN_I2S_DIN,
        },
    };
    std_cfg.slot_cfg.slot_mask = I2S_STD_SLOT_LEFT;
    if (i2s_channel_init_std_mode(s_i2s_rx, &std_cfg) == ESP_OK && i2s_channel_enable(s_i2s_rx) == ESP_OK) {
        ESP_LOGI(TAG, "PCM1808 I2S RX ready @ 48 kHz mono VINL");
    } else {
        s_i2s_rx = NULL;
    }
}

static void afe_task(void *arg) {
    (void)arg;
    int32_t raw_buf[64], q24_buf[64];
    uint16_t last_duty = 0xFFFFU;
    pa_afe_vad_init(&s_vad);
    for (;;) {
        if (!s_afe_loop || s_i2s_rx == NULL) { vTaskDelay(pdMS_TO_TICKS(20)); continue; }
        size_t bytes_rd = 0;
        if (i2s_channel_read(s_i2s_rx, raw_buf, sizeof(raw_buf), &bytes_rd, pdMS_TO_TICKS(50)) == ESP_OK) {
            size_t n = bytes_rd / sizeof(int32_t);
            for (size_t i = 0; i < n; ++i) q24_buf[i] = raw_buf[i] >> 8;
            uint16_t duty = pa_afe_vad_process_block(&s_vad, q24_buf, n);
            if (duty != last_duty) { pa_fpga_set_duty_and_commit(&s_ctrl, duty); last_duty = duty; }
        }
    }
}

static void env_task(void *arg) {
    (void)arg;
    pa_bme680_reading_t r;
    for (;;) {
        if (s_bme.initialized && pa_bme680_read(&s_bme, &r) == ESP_OK) {
            float prev_c = s_ctrl.sound_speed_mps;
            float new_c  = pa_sound_speed_mps(r.temp_c, r.rh_pct, r.press_pa);
            pa_fpga_update_env(&s_ctrl, r.temp_c, r.rh_pct, r.press_pa, fabsf(new_c - prev_c) >= 0.25f);
        }
        vTaskDelay(pdMS_TO_TICKS(5000));
    }
}

static void print_status(void) {
    pa_fpga_status_t st; uint32_t fcnt = 0;
    if (pa_fpga_read_status(&s_ctrl, &st) == 0 && pa_fpga_read_reg(&s_ctrl, PA_REG_FRAME_CNT, &fcnt) == 0) {
        printf("STATUS=0x%08lX armed=%d busy=%d hw_safe=%d kill=0x%X mode=%u duty=%u fcnt=%lu c=%.2fm/s afe=%d\n",
               (unsigned long)st.raw, st.armed, st.commit_busy, st.hw_safe, st.kill_cause,
               st.mode_act, st.global_duty_act, (unsigned long)fcnt, s_ctrl.sound_speed_mps, s_afe_loop ? 1 : 0);
    }
}

static void cli_loop(void) {
    char line[128];
    printf("\n=== PHONIC AEGIS v5.2-HEX37 CLI ===\n");
    for (;;) {
        if (fgets(line, sizeof(line), stdin) == NULL) { vTaskDelay(pdMS_TO_TICKS(20)); continue; }
        if (strncmp(line, "status", 6) == 0) print_status();
        else if (strncmp(line, "init", 4) == 0) { s_afe_loop = false; printf("init rc=%d\n", pa_fpga_init_hex37(&s_ctrl, true, PA_SHE_OPT_DUTY_TICKS)); }
        else if (strncmp(line, "arm", 3) == 0) printf("arm rc=%d\n", pa_fpga_arm(&s_ctrl, true));
        else if (strncmp(line, "estop", 5) == 0) { s_afe_loop = false; pa_fpga_sw_estop(&s_ctrl, true); printf("SW_ESTOP\n"); }
        else if (strncmp(line, "steer", 5) == 0) {
            float az = 0.0f, el = 0.0f, foc = 0.0f;
            int n = sscanf(line + 5, "%f %f %f", &az, &el, &foc);
            if (n >= 1) printf("steer rc=%d\n", pa_fpga_steer_and_commit(&s_ctrl, az, (n >= 2) ? el : 0.0f, (n >= 3) ? foc : 0.0f));
        } else if (strncmp(line, "duty", 4) == 0) {
            unsigned d = 0;
            if (sscanf(line + 4, "%u", &d) == 1) { s_afe_loop = false; printf("duty rc=%d\n", pa_fpga_set_duty_and_commit(&s_ctrl, (uint16_t)d)); }
        } else if (strncmp(line, "afe on", 6) == 0) { pa_afe_vad_init(&s_vad); s_afe_loop = true; printf("AFE ON\n"); }
        else if (strncmp(line, "afe off", 7) == 0) { s_afe_loop = false; pa_fpga_set_duty_and_commit(&s_ctrl, PA_SHE_OPT_DUTY_TICKS); printf("AFE OFF\n"); }
        else if (strncmp(line, "sweep", 5) == 0) {
            for (int a = -15; a <= 15; a += 3) { pa_fpga_steer_and_commit(&s_ctrl, (float)a, 0.0f, 0.0f); vTaskDelay(pdMS_TO_TICKS(150)); }
            pa_fpga_steer_and_commit(&s_ctrl, 0.0f, 0.0f, 0.0f); printf("sweep done\n");
        }
    }
}

void app_main(void) {
    s_spi_mtx = xSemaphoreCreateMutex();
    init_gpio_and_spi();
    pa_controller_bind(&s_ctrl, esp32_spi_xfer, NULL);
    i2c_master_bus_config_t i2c_cfg = {
        .i2c_port = I2C_NUM_0, .sda_io_num = PA_PIN_I2C_SDA, .scl_io_num = PA_PIN_I2C_SCL,
        .clk_source = I2C_CLK_SRC_DEFAULT, .glitch_ignore_cnt = 7,
    };
    i2c_master_bus_handle_t i2c_bus = NULL;
    if (i2c_new_master_bus(&i2c_cfg, &i2c_bus) == ESP_OK) (void)pa_bme680_init(&s_bme, i2c_bus, PA_BME680_I2C_ADDR);
    init_i2s_afe();
    pa_fpga_init_hex37(&s_ctrl, true, PA_SHE_OPT_DUTY_TICKS);
    xTaskCreate(env_task, "env_bme680", 4096, NULL, 3, NULL);
    xTaskCreate(afe_task, "afe_pcm1808", 4096, NULL, 5, NULL);
    cli_loop();
}
