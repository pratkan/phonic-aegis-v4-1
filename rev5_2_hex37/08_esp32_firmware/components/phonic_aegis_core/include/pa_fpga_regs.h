#ifndef PA_FPGA_REGS_H
#define PA_FPGA_REGS_H

#include <stdint.h>
#include <stdbool.h>

/*
 * Locked ECP5-45F Register Map (phonic_aegis_hex91_core.sv + phonic_aegis_hex91_spi_top.sv)
 * 48-bit MSB-first Mode-0 SPI Frame (CPOL=0, CPHA=0, SCLK <= 10 MHz @ 100 MHz core clk):
 *   [47]    : rw (1 = WRITE, 0 = READ)
 *   [46:44] : reserved (3'b000)
 *   [43:32] : reg_addr[11:0] (word-aligned byte address, reg_addr[1:0] == 2'b00)
 *   [31:0]  : wdata (write) / rdata (single-transaction read, shifted out on bits 16..47)
 */

#define PA_FPGA_CLK_HZ          100000000U
#define PA_CARRIER_HZ           40000.0f
#define PA_PERIOD_TICKS         2500U   /* 100 MHz / 40 kHz -> 0.144 deg / LSB */
#define PA_HALF_TICKS           1250U
#define PA_DEADTIME_TICKS       4U      /* 40 ns hardware dead-time */
#define PA_MAX_DUTY_TICKS       1242U   /* HALF_TICKS - 2*DEADTIME_TICKS */
#define PA_SHE_OPT_DUTY_TICKS   833U    /* D = 0.6664 -> H3 = -66.3 dBc */
#define PA_Q10_ONE              1024U

/* Control & Status Byte Addresses (word_addr = addr >> 2) */
#define PA_REG_CTRL             0x000U  /* W: [0]commit [1]arm [2]sw_estop [3]clr_cause | R: [2]sw_estop */
#define PA_REG_STATUS           0x004U  /* R: packed live status + active mode/duty + kill_cause */
#define PA_REG_MODE             0x008U  /* RW: [2:0] aperture mode */
#define PA_REG_GLOBAL_DUTY      0x00CU  /* RW: [10:0] global duty ticks (clamped <= 1242) */
#define PA_REG_SPARSE_MASK0     0x010U  /* RW: sparse_mask[31:0] */
#define PA_REG_SPARSE_MASK1     0x014U  /* RW: sparse_mask[63:32] */
#define PA_REG_SPARSE_MASK2     0x018U  /* RW: sparse_mask[90:64] */
#define PA_REG_USER_MASK0       0x01CU  /* RW: user_mask[31:0] */
#define PA_REG_USER_MASK1       0x020U  /* RW: user_mask[63:32] */
#define PA_REG_USER_MASK2       0x024U  /* RW: user_mask[90:64] */
#define PA_REG_FRAME_CNT        0x028U  /* R:  32-bit 40 kHz frame counter */

/* Channel Shadow RAM Byte Addresses:
 *   ch 0..63  -> word_addr = 0x040 + ch       -> byte_addr = 0x100 + 4*ch
 *   ch 64..90 -> word_addr = 0x080 + (ch-64)  -> byte_addr = 0x200 + 4*(ch-64)
 */
static inline uint16_t pa_reg_ch_addr(uint8_t ch) {
    return (ch < 64U) ? (uint16_t)(0x100U + ((uint16_t)ch << 2))
                      : (uint16_t)(0x200U + ((uint16_t)(ch - 64U) << 2));
}

/* REG_CTRL bit masks */
#define PA_CTRL_COMMIT          (1UL << 0)
#define PA_CTRL_ARM             (1UL << 1)
#define PA_CTRL_SW_ESTOP        (1UL << 2)
#define PA_CTRL_CLR_CAUSE       (1UL << 3)

/* REG_MODE values */
typedef enum {
    PA_MODE_MUTE     = 0,
    PA_MODE_UNIFORM  = 1,
    PA_MODE_HANN025  = 2, /* Note: built-in ROM is Hex-91 centered at ch45; Hex-37 uses PA_MODE_USER */
    PA_MODE_SPARSE16 = 3,
    PA_MODE_USER     = 4,
} pa_aperture_mode_t;

/* REG_STATUS bit layout:
 *   [0]     armed_q
 *   [1]     commit_busy
 *   [2]     en_gate_sync
 *   [3]     fault_sync
 *   [4]     pll_lock_sync
 *   [5]     hw_safe_sync
 *   [7:6]   reserved (2'b00)
 *   [11:8]  kill_cause_q = {sw_estop, ~pll_lock, fault, ~en_gate}
 *   [14:12] mode_act
 *   [15]    reserved (1'b0)
 *   [26:16] global_duty_act
 *   [31:27] reserved (5'd0)
 */
#define PA_KILL_EN_GATE         (1U << 0)
#define PA_KILL_FAULT           (1U << 1)
#define PA_KILL_PLL_UNLOCK      (1U << 2)
#define PA_KILL_SW_ESTOP        (1U << 3)

typedef struct {
    uint32_t raw;
    bool     armed;
    bool     commit_busy;
    bool     en_gate;
    bool     fault;
    bool     pll_lock;
    bool     hw_safe;
    uint8_t  kill_cause;
    uint8_t  mode_act;
    uint16_t global_duty_act;
} pa_fpga_status_t;

static inline pa_fpga_status_t pa_decode_status(uint32_t raw) {
    pa_fpga_status_t s;
    s.raw             = raw;
    s.armed           = (raw & (1UL << 0)) != 0U;
    s.commit_busy     = (raw & (1UL << 1)) != 0U;
    s.en_gate         = (raw & (1UL << 2)) != 0U;
    s.fault           = (raw & (1UL << 3)) != 0U;
    s.pll_lock        = (raw & (1UL << 4)) != 0U;
    s.hw_safe         = (raw & (1UL << 5)) != 0U;
    s.kill_cause      = (uint8_t)((raw >> 8) & 0x0FU);
    s.mode_act        = (uint8_t)((raw >> 12) & 0x07U);
    s.global_duty_act = (uint16_t)((raw >> 16) & 0x7FFU);
    return s;
}

/* Pack per-channel word: [26:16] = weight_q10 (0..1024), [11:0] = delay_ticks (0..2499) */
static inline uint32_t pa_pack_ch_cfg(uint16_t delay_ticks, uint16_t weight_q10) {
    uint16_t d = (uint16_t)(delay_ticks % PA_PERIOD_TICKS);
    uint16_t w = (weight_q10 > PA_Q10_ONE) ? PA_Q10_ONE : weight_q10;
    return (((uint32_t)w & 0x7FFUL) << 16) | ((uint32_t)d & 0xFFFUL);
}

/* Pack 48-bit Mode-0 SPI transaction into 6 big-endian bytes */
static inline void pa_spi_pack_frame(uint8_t tx[6], bool is_write, uint16_t reg_addr, uint32_t wdata) {
    uint16_t hdr = (uint16_t)((is_write ? 0x8000U : 0x0000U) | (reg_addr & 0x0FFFU));
    tx[0] = (uint8_t)(hdr >> 8);
    tx[1] = (uint8_t)(hdr & 0xFFU);
    tx[2] = (uint8_t)((wdata >> 24) & 0xFFU);
    tx[3] = (uint8_t)((wdata >> 16) & 0xFFU);
    tx[4] = (uint8_t)((wdata >>  8) & 0xFFU);
    tx[5] = (uint8_t)( wdata        & 0xFFU);
}

static inline uint32_t pa_spi_unpack_rdata(const uint8_t rx[6]) {
    return ((uint32_t)rx[2] << 24) |
           ((uint32_t)rx[3] << 16) |
           ((uint32_t)rx[4] <<  8) |
           ((uint32_t)rx[5]);
}

#endif /* PA_FPGA_REGS_H */
