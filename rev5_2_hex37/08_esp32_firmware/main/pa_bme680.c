#include "pa_bme680.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define BME680_REG_CHIP_ID   0xD0
#define BME680_CHIP_ID_VAL   0x61
#define BME680_REG_RESET     0xE0
#define BME680_REG_CTRL_HUM  0x72
#define BME680_REG_CTRL_MEAS 0x74
#define BME680_REG_CONFIG    0x75
#define BME680_REG_STATUS    0x1D
#define BME680_REG_DATA      0x1F

static esp_err_t bme_rd(pa_bme680_t *b, uint8_t reg, uint8_t *buf, size_t len) {
    return i2c_master_transmit_receive(b->dev, &reg, 1, buf, len, 50);
}

static esp_err_t bme_wr(pa_bme680_t *b, uint8_t reg, uint8_t val) {
    uint8_t tx[2] = { reg, val };
    return i2c_master_transmit(b->dev, tx, 2, 50);
}

esp_err_t pa_bme680_init(pa_bme680_t *bme, i2c_master_bus_handle_t bus, uint8_t i2c_addr) {
    bme->initialized = false;
    i2c_device_config_t dcfg = {
        .dev_addr_length = I2C_ADDR_BIT_LEN_7,
        .device_address  = i2c_addr,
        .scl_speed_hz    = 400000,
    };
    esp_err_t err = i2c_master_bus_add_device(bus, &dcfg, &bme->dev);
    if (err != ESP_OK) return err;

    uint8_t id = 0;
    if ((err = bme_rd(bme, BME680_REG_CHIP_ID, &id, 1)) != ESP_OK) return err;
    if (id != BME680_CHIP_ID_VAL) return ESP_ERR_INVALID_RESPONSE;

    (void)bme_wr(bme, BME680_REG_RESET, 0xB6);
    vTaskDelay(pdMS_TO_TICKS(10));

    uint8_t c1[25] = {0}, c2[16] = {0};
    if ((err = bme_rd(bme, 0x89, c1, sizeof(c1))) != ESP_OK) return err;
    if ((err = bme_rd(bme, 0xE1, c2, sizeof(c2))) != ESP_OK) return err;

    bme->par_t1  = (uint16_t)(((uint16_t)c2[9]  << 8) | c2[8]);
    bme->par_t2  = (int16_t) (((uint16_t)c1[2]  << 8) | c1[1]);
    bme->par_t3  = (int8_t)  c1[3];

    bme->par_p1  = (uint16_t)(((uint16_t)c1[6]  << 8) | c1[5]);
    bme->par_p2  = (int16_t) (((uint16_t)c1[8]  << 8) | c1[7]);
    bme->par_p3  = (int8_t)  c1[9];
    bme->par_p4  = (int16_t) (((uint16_t)c1[12] << 8) | c1[11]);
    bme->par_p5  = (int16_t) (((uint16_t)c1[14] << 8) | c1[13]);
    bme->par_p6  = (int8_t)  c1[16];
    bme->par_p7  = (int8_t)  c1[15];
    bme->par_p8  = (int16_t) (((uint16_t)c1[20] << 8) | c1[19]);
    bme->par_p9  = (int16_t) (((uint16_t)c1[22] << 8) | c1[21]);
    bme->par_p10 = c1[23];

    bme->par_h1  = (uint16_t)(((uint16_t)c2[2] << 4) | (c2[1] & 0x0F));
    bme->par_h2  = (uint16_t)(((uint16_t)c2[0] << 4) | (c2[1] >> 4));
    bme->par_h3  = (int8_t)  c2[3];
    bme->par_h4  = (int8_t)  c2[4];
    bme->par_h5  = (int8_t)  c2[5];
    bme->par_h6  = c2[6];
    bme->par_h7  = (int8_t)  c2[7];

    bme->initialized = true;
    return ESP_OK;
}

esp_err_t pa_bme680_read(pa_bme680_t *bme, pa_bme680_reading_t *out) {
    if (!bme->initialized) return ESP_ERR_INVALID_STATE;
    /* 2x oversampling T/P/H, forced mode (no gas heater to avoid self-heating c(T,RH)) */
    esp_err_t err;
    if ((err = bme_wr(bme, BME680_REG_CTRL_HUM,  0x02)) != ESP_OK) return err;
    if ((err = bme_wr(bme, BME680_REG_CONFIG,    0x04)) != ESP_OK) return err;
    if ((err = bme_wr(bme, BME680_REG_CTRL_MEAS, (0x02 << 5) | (0x02 << 2) | 0x01)) != ESP_OK) return err;

    vTaskDelay(pdMS_TO_TICKS(25));
    uint8_t d[8] = {0};
    if ((err = bme_rd(bme, BME680_REG_DATA, d, sizeof(d))) != ESP_OK) return err;

    uint32_t adc_p = ((uint32_t)d[0] << 12) | ((uint32_t)d[1] << 4) | (d[2] >> 4);
    uint32_t adc_t = ((uint32_t)d[3] << 12) | ((uint32_t)d[4] << 4) | (d[5] >> 4);
    uint16_t adc_h = ((uint16_t)d[6] << 8)  | d[7];

    /* Floating-point Bosch compensation formulas */
    double var1 = (((double)adc_t / 16384.0) - ((double)bme->par_t1 / 1024.0)) * (double)bme->par_t2;
    double var2 = ((((double)adc_t / 131072.0) - ((double)bme->par_t1 / 8192.0)) *
                   (((double)adc_t / 131072.0) - ((double)bme->par_t1 / 8192.0))) * ((double)bme->par_t3 * 16.0);
    double t_fine = var1 + var2;
    double temp_c = t_fine / 5120.0;

    var1 = (t_fine / 2.0) - 64000.0;
    var2 = var1 * var1 * ((double)bme->par_p6 / 131072.0);
    var2 = var2 + (var1 * (double)bme->par_p5 * 2.0);
    var2 = (var2 / 4.0) + ((double)bme->par_p4 * 65536.0);
    var1 = ((((double)bme->par_p3 * var1 * var1) / 16384.0) + ((double)bme->par_p2 * var1)) / 524288.0;
    var1 = (1.0 + (var1 / 32768.0)) * (double)bme->par_p1;
    double press_pa = 101325.0;
    if (var1 > 1e-6) {
        double p = 1048576.0 - (double)adc_p;
        p = ((p - (var2 / 4096.0)) * 6250.0) / var1;
        var1 = ((double)bme->par_p9 * p * p) / 2147483648.0;
        var2 = p * ((double)bme->par_p8 / 32768.0);
        double var3 = (p / 256.0) * (p / 256.0) * (p / 256.0) * ((double)bme->par_p10 / 131072.0);
        press_pa = p + (var1 + var2 + var3 + ((double)bme->par_p7 * 128.0)) / 16.0;
    }

    double h_v1 = (double)adc_h - (((double)bme->par_h1 * 16.0) + (((double)bme->par_h3 / 2.0) * temp_c));
    double h_v2 = h_v1 * (((double)bme->par_h2 / 262144.0) *
                  (1.0 + (((double)bme->par_h4 / 16384.0) * temp_c) +
                         (((double)bme->par_h5 / 1048576.0) * temp_c * temp_c)));
    double h_v3 = (double)bme->par_h6 / 16384.0;
    double h_v4 = (double)bme->par_h7 / 2097152.0;
    double rh   = h_v2 + ((h_v3 + (h_v4 * temp_c)) * h_v2 * h_v2);
    if (rh > 100.0) rh = 100.0;
    if (rh < 0.0)   rh = 0.0;

    out->temp_c   = (float)temp_c;
    out->rh_pct   = (float)rh;
    out->press_pa = (float)press_pa;
    return ESP_OK;
}
