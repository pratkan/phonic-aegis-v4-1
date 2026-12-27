# Stage 08 -- Phonic Aegis v5.2-Hex37 ESP32-S3 Firmware & Verilator RTL Co-Sim

Production ESP-IDF v5.x firmware for Board B (ESP32-S3-WROOM-1) paired with a Verilator C-to-Verilog co-simulation suite running `components/phonic_aegis_core/src/pa_core.c` directly against `01_rtl_fpga_locked/`.

- **MODE_USER Masking:** Hard-mutes channels 37..90 (`user_mask = 0x1FFFFFFFFF`) and loads exact Hex-37 `hann_q10` weights auto-generated from `hex37_geometry.csv`.
- **Board B Pins (`pa_board_b_pins.h`):** SPI2 (`IO10/11/12/13`), Safety (`IO4/5/6/7`), BME680 @ `0x76` (`IO8/9`), PCM1808 I2S (`IO15/16/17`; Rev 5.2 Stage-5 note: verify dedicated `256*fs` MCLK jumper if needed).
- **Co-Sim Gate:** `./sim_cosim/run_cosim.sh` (7/7 gates `[C1]..[C7]`).
- **Build & Flash:** `idf.py set-target esp32s3 && idf.py build flash monitor`.
