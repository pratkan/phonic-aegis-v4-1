#ifndef PA_CORE_H
#define PA_CORE_H

#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#include "pa_fpga_regs.h"
#include "pa_hex37_geom.h"
#include "pa_berktay_lut.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef int (*pa_spi_xfer_fn)(void *ctx, const uint8_t tx[6], uint8_t rx[6]);

typedef struct {
    pa_spi_xfer_fn xfer;
    void          *ctx;
    uint16_t       weights_q10[PA_HEX37_NUM_CH];
    uint16_t       delays_ticks[PA_HEX37_NUM_CH];
    uint16_t       global_duty;
    float          sound_speed_mps;
    float          last_az_deg;
    float          last_el_deg;
    float          last_focus_m;
    bool           use_hann_taper;
} pa_controller_t;

typedef struct {
    float env_ema;
    float noise_floor;
    float alpha_attack;
    float alpha_release;
    float alpha_noise;
    float thresh_ratio;
    bool  voice_active;
} pa_afe_vad_t;

/* Sound speed c(T, RH, P) in moist air (Cramer 1993 simplified, accurate < 0.05 m/s across 0..45 C) */
float pa_sound_speed_mps(float temp_c, float rh_pct, float press_pa);

/* Berktay-PWAM 11-bit duty lookup (u_norm clamped to [0, 1] -> 0..833 ticks) */
uint16_t pa_berktay_duty(float u_norm);

/* Compute 37-element phase delays (0..2499 ticks, 0.144 deg/LSB, center ch18 anchored to 0)
 * focus_m <= 0.0f -> far-field plane wave steering (az_deg in X-Z, el_deg in Y-Z)
 * focus_m >  0.0f -> 3D spherical focal point at range focus_m along (az_deg, el_deg)
 */
void pa_compute_steer_delays(
    float    az_deg,
    float    el_deg,
    float    focus_m,
    float    sound_speed_mps,
    uint16_t delays_out[PA_HEX37_NUM_CH]
);

/* Low-level FPGA register access */
int pa_fpga_write_reg(pa_controller_t *c, uint16_t addr, uint32_t wdata);
int pa_fpga_read_reg(pa_controller_t *c, uint16_t addr, uint32_t *rdata_out);
int pa_fpga_read_status(pa_controller_t *c, pa_fpga_status_t *st_out);
int pa_fpga_commit_and_wait(pa_controller_t *c, uint32_t max_polls);

/* High-level Hex-37 controller operations */
void pa_controller_bind(pa_controller_t *c, pa_spi_xfer_fn xfer, void *ctx);
int  pa_fpga_init_hex37(pa_controller_t *c, bool use_hann_taper, uint16_t initial_duty);
int  pa_fpga_steer_and_commit(pa_controller_t *c, float az_deg, float el_deg, float focus_m);
int  pa_fpga_set_duty_and_commit(pa_controller_t *c, uint16_t duty_ticks);
int  pa_fpga_arm(pa_controller_t *c, bool clear_kill_cause);
int  pa_fpga_sw_estop(pa_controller_t *c, bool assert_estop);
int  pa_fpga_update_env(pa_controller_t *c, float temp_c, float rh_pct, float press_pa, bool recommit);

/* Differential Piezo AFE Vocal-Activity + Berktay Envelope Processor */
void     pa_afe_vad_init(pa_afe_vad_t *v);
uint16_t pa_afe_vad_process_block(pa_afe_vad_t *v, const int32_t *samples_q24, size_t count);

#ifdef __cplusplus
}
#endif

#endif /* PA_CORE_H */
