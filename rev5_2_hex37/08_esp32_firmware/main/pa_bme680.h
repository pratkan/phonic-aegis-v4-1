#ifndef PA_BME680_H
#define PA_BME680_H

#include <stdint.h>
#include <stdbool.h>
#include "driver/i2c_master.h"

typedef struct {
    i2c_master_dev_handle_t dev;
    /* Factory calibration coefficients (Bosch BME680 datasheet sec. 3.3) */
    uint16_t par_t1;
    int16_t  par_t2;
    int8_t   par_t3;
    uint16_t par_p1;
    int16_t  par_p2, par_p4, par_p5, par_p8, par_p9;
    int8_t   par_p3, par_p6, par_p7;
    uint8_t  par_p10;
    uint16_t par_h1, par_h2;
    int8_t   par_h3, par_h4, par_h5, par_h7;
    uint8_t  par_h6;
    bool     initialized;
} pa_bme680_t;

typedef struct {
    float temp_c;
    float rh_pct;
    float press_pa;
} pa_bme680_reading_t;

esp_err_t pa_bme680_init(pa_bme680_t *bme, i2c_master_bus_handle_t bus, uint8_t i2c_addr);
esp_err_t pa_bme680_read(pa_bme680_t *bme, pa_bme680_reading_t *out);

#endif /* PA_BME680_H */
