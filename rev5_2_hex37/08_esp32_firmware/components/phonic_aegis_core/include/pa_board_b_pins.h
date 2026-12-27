#ifndef PA_BOARD_B_PINS_H
#define PA_BOARD_B_PINS_H

/*
 * Phonic Aegis v5.2-Hex37 -- Board B (hex37_carrier) ESP32-S3-WROOM-1 Pin Contract
 * Verified against:
 *   06_kicad_hex37_hardware/02_kicad_libs/phonic_aegis_hex37.kicad_sym
 *   06_kicad_hex37_hardware/03_schematics/b2_compute_fpga.kicad_sch
 *   06_kicad_hex37_hardware/01_spec_and_pinout/hex37_pin_contract.csv
 */

/* Mode-0 SPI Master -> Colorlight i9 v7.2 ECP5-45F (via 22R series R2..R5) */
#define PA_PIN_SPI_CS_N        10  /* Module pin 18 -> SODIMM_058 (N2)  */
#define PA_PIN_SPI_MOSI        11  /* Module pin 19 -> SODIMM_044 (T1)  */
#define PA_PIN_SPI_SCLK        12  /* Module pin 20 -> SODIMM_042 (R1)  */
#define PA_PIN_SPI_MISO        13  /* Module pin 21 -> SODIMM_046 (U1)  */
#define PA_SPI_CLOCK_HZ        10000000 /* 10 MHz max (100 MHz FPGA oversample) */

/* Safety & FPGA Status Telemetry */
#define PA_PIN_FPGA_RST_N       4  /* Module pin 4  -> SODIMM_048 (Y2) & U5 TPS3808 /MR */
#define PA_PIN_FPGA_ARMED       5  /* Module pin 5  <- SODIMM_051 (C18) */
#define PA_PIN_FPGA_BUSY        6  /* Module pin 6  <- SODIMM_054 (M1)  */
#define PA_PIN_FPGA_HW_SAFE_N   7  /* Module pin 7  <- SODIMM_057 (T18) */

/* Environmental Sensor: Bosch BME680 (U4: CSB=+3V3_DIG, SDO=GND -> I2C 0x76) */
#define PA_PIN_I2C_SDA          8  /* Module pin 11 -> U4 pin 3 (4.7k pull-up R8) */
#define PA_PIN_I2C_SCL          9  /* Module pin 12 -> U4 pin 4 (4.7k pull-up R9) */
#define PA_BME680_I2C_ADDR   0x76

/* Differential Piezo AFE ADC: TI PCM1808PWR (U8: MD0=MD1=FMT=GND -> 24-bit I2S Slave, VINL active)
 * REV 5.2 BRING-UP NOTE: On b4_diff_piezo_afe.kicad_sch, U8 pin 6 (SCKI) shares net I2S_BCK (IO15).
 * PCM1808 Slave Mode expects SCKI >= 256*fs while BCK = 64*fs; verify with a dedicated MCLK jumper
 * (e.g. spare ESP32-S3 GPIO outputting 256*fs = 12.288 MHz @ 48 kHz) during Stage 5 AFE bring-up.
 */
#define PA_PIN_I2S_BCK         15  /* Module pin 8  -> U8 pin 8 (BCK)  */
#define PA_PIN_I2S_LRCK        16  /* Module pin 9  -> U8 pin 7 (LRCK) */
#define PA_PIN_I2S_DIN         17  /* Module pin 10 <- U8 pin 9 (DOUT) */
#define PA_PIN_I2S_MCLK_ECO    -1  /* Set to spare GPIO if Rev 5.2 SCKI jumper ECO is fitted */

#endif /* PA_BOARD_B_PINS_H */
