#include "pa_core.h"
#include <math.h>
#include <string.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

float pa_sound_speed_mps(float temp_c, float rh_pct, float press_pa) {
    /* Clamp to physical operating bounds */
    if (temp_c < -20.0f) temp_c = -20.0f;
    if (temp_c >  60.0f) temp_c =  60.0f;
    if (rh_pct <   0.0f) rh_pct =   0.0f;
    if (rh_pct > 100.0f) rh_pct = 100.0f;
    if (press_pa < 50000.0f) press_pa = 101325.0f;

    /* Dry-air Cramer polynomial + Buck saturation vapor pressure moisture term */
    float t = temp_c;
    float c_dry = 331.45f + 0.6071f * t - 0.00053f * t * t;
    float p_sat_pa = 611.21f * expf((18.678f - t / 234.5f) * (t / (257.14f + t)));
    float x_w = (rh_pct * 0.01f) * (p_sat_pa / press_pa); /* water vapor mole fraction */
    /* Moist air speed factor: c ~ c_dry * (1 + 0.16 * x_w) */
    return c_dry * (1.0f + 0.16f * x_w);
}

uint16_t pa_berktay_duty(float u_norm) {
    if (u_norm <= 0.0f) return 0U;
    if (u_norm >= 1.0f) return PA_SHE_PWM_MAX_DUTY;
    int idx = (int)lroundf(u_norm * 255.0f);
    if (idx < 0) idx = 0;
    if (idx > 255) idx = 255;
    return PA_BERKTAY_PWAM_LUT[idx];
}

static uint16_t wrap_ticks(int32_t ticks) {
    int32_t m = ticks % (int32_t)PA_PERIOD_TICKS;
    if (m < 0) m += (int32_t)PA_PERIOD_TICKS;
    return (uint16_t)m;
}

void pa_compute_steer_delays(
    float    az_deg,
    float    el_deg,
    float    focus_m,
    float    sound_speed_mps,
    uint16_t delays_out[PA_HEX37_NUM_CH]
) {
    const float deg2rad = (float)(M_PI / 180.0);
    float az = az_deg * deg2rad;
    float el = el_deg * deg2rad;

    /* Steering unit vector matching Stage 03/07 convention:
     * +az steers beam toward +X (elements at +x lag -> positive FPGA delay_ticks)
     * +el steers beam toward +Y
     */
    float ux = sinf(az) * cosf(el);
    float uy = sinf(el);
    float uz = cosf(az) * cosf(el);

    float ticks_per_m = (PA_CARRIER_HZ * (float)PA_PERIOD_TICKS) / sound_speed_mps;

    if (focus_m <= 0.0f) {
        /* Far-field plane wave: tau_i = (x_i * ux + y_i * uy) / c */
        for (uint8_t i = 0; i < PA_HEX37_NUM_CH; ++i) {
            float path_m = PA_HEX37_ELEMS[i].x_m * ux + PA_HEX37_ELEMS[i].y_m * uy;
            int32_t dt = (int32_t)lroundf(path_m * ticks_per_m);
            delays_out[i] = wrap_ticks(dt);
        }
    } else {
        /* Near-field 3D spherical focus at (fx, fy, fz) */
        float fx = focus_m * ux;
        float fy = focus_m * uy;
        float fz = focus_m * uz;
        for (uint8_t i = 0; i < PA_HEX37_NUM_CH; ++i) {
            float dx = fx - PA_HEX37_ELEMS[i].x_m;
            float dy = fy - PA_HEX37_ELEMS[i].y_m;
            float ri = sqrtf(dx * dx + dy * dy + fz * fz);
            /* Closer elements must fire LATER (larger delay) so all wavefronts arrive in phase */
            float path_m = focus_m - ri;
            int32_t dt = (int32_t)lroundf(path_m * ticks_per_m);
            delays_out[i] = wrap_ticks(dt);
        }
    }
}

void pa_controller_bind(pa_controller_t *c, pa_spi_xfer_fn xfer, void *ctx) {
    memset(c, 0, sizeof(*c));
    c->xfer            = xfer;
    c->ctx             = ctx;
    c->global_duty     = PA_SHE_OPT_DUTY_TICKS;
    c->sound_speed_mps = pa_sound_speed_mps(20.0f, 50.0f, 101325.0f);
    c->use_hann_taper  = true;
    for (uint8_t i = 0; i < PA_HEX37_NUM_CH; ++i) {
        c->weights_q10[i]  = PA_HEX37_ELEMS[i].hann_q10;
        c->delays_ticks[i] = 0U;
    }
}

int pa_fpga_write_reg(pa_controller_t *c, uint16_t addr, uint32_t wdata) {
    uint8_t tx[6], rx[6];
    pa_spi_pack_frame(tx, true, addr, wdata);
    return c->xfer(c->ctx, tx, rx);
}

int pa_fpga_read_reg(pa_controller_t *c, uint16_t addr, uint32_t *rdata_out) {
    uint8_t tx[6], rx[6];
    pa_spi_pack_frame(tx, false, addr, 0U);
    int rc = c->xfer(c->ctx, tx, rx);
    if (rc == 0 && rdata_out != NULL) {
        *rdata_out = pa_spi_unpack_rdata(rx);
    }
    return rc;
}

int pa_fpga_read_status(pa_controller_t *c, pa_fpga_status_t *st_out) {
    uint32_t raw = 0U;
    int rc = pa_fpga_read_reg(c, PA_REG_STATUS, &raw);
    if (rc == 0 && st_out != NULL) {
        *st_out = pa_decode_status(raw);
    }
    return rc;
}

int pa_fpga_commit_and_wait(pa_controller_t *c, uint32_t max_polls) {
    int rc = pa_fpga_write_reg(c, PA_REG_CTRL, PA_CTRL_COMMIT);
    if (rc != 0) return rc;
    for (uint32_t p = 0; p < max_polls; ++p) {
        pa_fpga_status_t st;
        rc = pa_fpga_read_status(c, &st);
        if (rc != 0) return rc;
        if (!st.commit_busy) return 0;
    }
    return -2; /* timeout waiting for atomic frame-boundary swap */
}

int pa_fpga_init_hex37(pa_controller_t *c, bool use_hann_taper, uint16_t initial_duty) {
    int rc;
    c->use_hann_taper = use_hann_taper;
    c->global_duty    = (initial_duty > PA_MAX_DUTY_TICKS) ? PA_MAX_DUTY_TICKS : initial_duty;

    /* Select MODE_USER with exact 37-bit mask (ch 0..36 enabled, ch 37..90 disabled) */
    if ((rc = pa_fpga_write_reg(c, PA_REG_MODE,        (uint32_t)PA_MODE_USER))   != 0) return rc;
    if ((rc = pa_fpga_write_reg(c, PA_REG_GLOBAL_DUTY, (uint32_t)c->global_duty)) != 0) return rc;
    if ((rc = pa_fpga_write_reg(c, PA_REG_USER_MASK0,  PA_HEX37_USER_MASK_LO))    != 0) return rc;
    if ((rc = pa_fpga_write_reg(c, PA_REG_USER_MASK1,  PA_HEX37_USER_MASK_MID))   != 0) return rc;
    if ((rc = pa_fpga_write_reg(c, PA_REG_USER_MASK2,  PA_HEX37_USER_MASK_HI))    != 0) return rc;

    for (uint8_t i = 0; i < PA_HEX37_NUM_CH; ++i) {
        c->weights_q10[i]  = use_hann_taper ? PA_HEX37_ELEMS[i].hann_q10 : PA_Q10_ONE;
        c->delays_ticks[i] = 0U;
        uint32_t word = pa_pack_ch_cfg(c->delays_ticks[i], c->weights_q10[i]);
        if ((rc = pa_fpga_write_reg(c, pa_reg_ch_addr(i), word)) != 0) return rc;
    }
    c->last_az_deg  = 0.0f;
    c->last_el_deg  = 0.0f;
    c->last_focus_m = 0.0f;
    return pa_fpga_commit_and_wait(c, 64U);
}

int pa_fpga_steer_and_commit(pa_controller_t *c, float az_deg, float el_deg, float focus_m) {
    int rc;
    pa_compute_steer_delays(az_deg, el_deg, focus_m, c->sound_speed_mps, c->delays_ticks);
    for (uint8_t i = 0; i < PA_HEX37_NUM_CH; ++i) {
        uint32_t word = pa_pack_ch_cfg(c->delays_ticks[i], c->weights_q10[i]);
        if ((rc = pa_fpga_write_reg(c, pa_reg_ch_addr(i), word)) != 0) return rc;
    }
    c->last_az_deg  = az_deg;
    c->last_el_deg  = el_deg;
    c->last_focus_m = focus_m;
    return pa_fpga_commit_and_wait(c, 64U);
}

int pa_fpga_set_duty_and_commit(pa_controller_t *c, uint16_t duty_ticks) {
    if (duty_ticks > PA_MAX_DUTY_TICKS) duty_ticks = PA_MAX_DUTY_TICKS;
    c->global_duty = duty_ticks;
    int rc = pa_fpga_write_reg(c, PA_REG_GLOBAL_DUTY, (uint32_t)duty_ticks);
    if (rc != 0) return rc;
    return pa_fpga_commit_and_wait(c, 64U);
}

int pa_fpga_arm(pa_controller_t *c, bool clear_kill_cause) {
    uint32_t ctrl = PA_CTRL_ARM | (clear_kill_cause ? PA_CTRL_CLR_CAUSE : 0UL);
    int rc = pa_fpga_write_reg(c, PA_REG_CTRL, ctrl);
    if (rc != 0) return rc;
    pa_fpga_status_t st;
    rc = pa_fpga_read_status(c, &st);
    if (rc != 0) return rc;
    return st.armed ? 0 : -1; /* -1 if hardware interlock (hw_safe_n) blocked arming */
}

int pa_fpga_sw_estop(pa_controller_t *c, bool assert_estop) {
    uint32_t ctrl = assert_estop ? PA_CTRL_SW_ESTOP : PA_CTRL_CLR_CAUSE;
    return pa_fpga_write_reg(c, PA_REG_CTRL, ctrl);
}

int pa_fpga_update_env(pa_controller_t *c, float temp_c, float rh_pct, float press_pa, bool recommit) {
    c->sound_speed_mps = pa_sound_speed_mps(temp_c, rh_pct, press_pa);
    if (recommit) {
        return pa_fpga_steer_and_commit(c, c->last_az_deg, c->last_el_deg, c->last_focus_m);
    }
    return 0;
}

void pa_afe_vad_init(pa_afe_vad_t *v) {
    v->env_ema       = 0.0f;
    v->noise_floor   = 1e-4f;
    v->alpha_attack  = 0.25f;
    v->alpha_release = 0.05f;
    v->alpha_noise   = 0.005f;
    v->thresh_ratio  = 3.5f;
    v->voice_active  = false;
}

uint16_t pa_afe_vad_process_block(pa_afe_vad_t *v, const int32_t *samples_q24, size_t count) {
    if (count == 0U || samples_q24 == NULL) return 0U;
    double sum_sq = 0.0;
    const double inv_fs = 1.0 / 8388608.0; /* 2^23 full scale for signed 24-bit */
    for (size_t i = 0; i < count; ++i) {
        double x = (double)samples_q24[i] * inv_fs;
        sum_sq += x * x;
    }
    float rms = (float)sqrt(sum_sq / (double)count);
    float alpha = (rms > v->env_ema) ? v->alpha_attack : v->alpha_release;
    v->env_ema = (1.0f - alpha) * v->env_ema + alpha * rms;

    /* Track slow background noise floor only when below threshold */
    if (v->env_ema < v->noise_floor * v->thresh_ratio) {
        v->noise_floor = (1.0f - v->alpha_noise) * v->noise_floor + v->alpha_noise * rms;
        if (v->noise_floor < 1e-5f) v->noise_floor = 1e-5f;
    }

    float snr = v->env_ema / v->noise_floor;
    v->voice_active = (snr >= v->thresh_ratio);
    if (!v->voice_active) return 0U;

    /* Normalize dynamic range above threshold into [0, 1] for Berktay-PWAM LUT */
    float u = (v->env_ema - v->noise_floor) / 0.25f;
    return pa_berktay_duty(u);
}
