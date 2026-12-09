# Phonic Aegis — Engineering Errata & Design Hardening Report (Rev 4.1 → Rev 4.2)

**Audit Method:** Automated Hardware-as-Code verification gates executed directly against `phonic_aegis_v4_1.kicad_pcb` (`KiCad 9`), `ngspice`/BVD Monte Carlo dispersion (`500` runs), and 3D Bessel-piston wave propagation (`Z = 150 mm`).  
**Key Lesson:** Standard `kicad-cli` ERC (`0` errors) and DRC (`0` violations) passed Rev 4.1 cleanly while **9 hardware/physics defects** remained latent in copper and firmware timing. Every defect below now has a permanent automated CI gate to prevent regression in Rev 4.2+.

---

## 1. Defect Registry (Rev 4.1 Red Baseline)

| ID | Severity | Domain | Rev 4.1 Defect (Verified in Copper/Sim) | Automated Gate / Evidence | Rev 4.2 Corrective Action |
| :--- | :---: | :--- | :--- | :--- | :--- |
| **ERR-01** | **P0 Fatal** | Power / Silicon | `PWR_5V` routed to `J_MCU_L1` Pin 3 (`RST/EN`, 3.3 V max rating) | `silicon_audit.py` (`OVERVOLTAGE_5V_COLLISION`) | Relocate `PWR_5V` to `J_MCU_L1` Pin 21 (`5V`); leave Pin 3 (`RST`) isolated or RC-reset to `3V3`. |
| **ERR-02** | **P0 Fatal** | Memory Bus | `PWM_CH0..2` routed to `J_MCU_R1` Pins 11–13 (`GPIO37/36/35`), colliding with internal Octal SPI Flash/PSRAM on `N16R8`/`N32R16V` modules | `silicon_audit.py` (`OCTAL_PSRAM_CONFLICT` ×3) | Relocate `PWM_CH0..2` to `J_MCU_L1` Pins 16–18 (`GPIO10/11/12`). |
| **ERR-03** | **P0 Fatal** | Boot / Silicon | `PWM_CH3..4` routed to `J_MCU_R1` Pins 14–15 (`GPIO0/45`), driving boot-strapping pins (download-mode lock / 1.8 V `VDD_SPI` hazard) | `silicon_audit.py` (`STRAPPING_PIN_HAZARD` ×2) | Relocate `PWM_CH3..4` to `J_MCU_L1` Pins 19–20 (`GPIO13/14`). |
| **ERR-04** | **P0 Fatal** | Closed Loop | `U_AFE1` (`MCP6002`) echo output is not routed to any `ADC1`-capable header pin on `J_MCU_L1` / `J_MCU_R1` | `silicon_audit.py` (`OPEN_CLOSED_LOOP_PATH`) | Route `AFE_ECHO_OUT` to `J_MCU_R1` Pin 4 (`GPIO1 / ADC1_CH0`), physically opposite all 8 PWM pins on `J_MCU_L1`. |
| **ERR-05** | **P0 Physics** | Array Copper | `TCT1..TCT32` wired as `2×4` horizontal half-rows (`51.45 mm = 6.0 λ` per channel along X), causing `1.30 λ` Fresnel self-cancellation at `Z = 150 mm` (`3.6 dB` boresight null, `-4.5°` squint, `+0.86 dB` PSLL) | `compare_array_topology.py` (`array_topology_audit.json`) | Rewire `HV_40KHZ_CH0..7` as `8×1` vertical columns (4 rows/ch), cutting intra-channel curvature to `0.226 λ`, lifting `0°` SPL by `+7.91 dB` (`136.80 → 144.71 dB`), and restoring `0.0°` squint across `±14.49°` FOV. |
| **ERR-06** | **P1 Timing** | Firmware / BVD | Nominal `400 µs` TX blanking window fails 3-sigma worst-case `TCT40-16T` ring-down (`τ = 229.7 µs`, `-20 dB` @ `529.0 µs`, `-30 dB` @ `793.5 µs`) | `monte_carlo_bvd.py` (`monte_carlo_bvd.json`, 500 runs) | Increase `DAMP_BLANK_US` from `400 µs` to `800 µs` (`-30 dB` safe across 3-sigma corners; blind zone `137 mm`, safely below `250 mm` nominal focus). |
| **ERR-07** | **P2 Contention** | Peripheral | `I2C_SCL` (`J_MCU_R1` Pin 10, `GPIO38`) and `AMP_SD` (`J_MCU_R1` Pin 16, `GPIO48`) collide with onboard WS2812 RGB LEDs on DevKitC-1 v1.1 and v1.0 | `silicon_audit.py` (`ONBOARD_RGB_CONTENTION` ×2) | Relocate `I2C_SCL` → `J_MCU_L1` Pin 15 (`GPIO9`) and `AMP_SD` → `J_MCU_R1` Pin 17 (`GPIO47`). |
| **ERR-08** | **P2 EMI/SI** | 2-Layer Layout | `B.Cu` ground plane has `558.8 mm` (`17.1%`) non-GND routing slots; `HV_40KHZ_CH1` reaches `113.8 nH` (`ΔL = 108.1 nH` across channels) | `pcb_parasitics.py` (`pcb_parasitics.json`) | Consolidate all 8 `PWM_CH*` nets onto `J_MCU_L1`, equalize `HV_40KHZ_CH*` trace lengths (`ΔL < 25 nH`), and keep `B.Cu` unbroken under `U_AFE1` and `J_MCU_R1` Pin 4. |

---

## 2. Quantified Performance Delta (Rev 4.1 vs. Rev 4.2)

### A. Acoustic Steering & Grating-Lobe Performance (`Z = 150 mm`, Grating-Free FOV = `±14.49°`)

| Target Angle | Rev 4.1 (`2×4` Half-Row) Peak / SPL / PSLL | Rev 4.2 (`8×1` Column) Peak / SPL / PSLL | Rev 4.2 Gain | 32-Ch Ideal SPL |
| :---: | :---: | :---: | :---: | :---: |
| **0.0°** | `-4.5°` / `139.62 dB` (`136.80 dB @ 0°`) / `+0.86 dB` | **`+0.0°` / `144.71 dB` / `-6.21 dB`** | **`+5.09 dB`** (`+7.91 dB @ 0°`) | `147.00 dB` |
| **5.0°** | `+5.0°` / `140.17 dB` / `+0.68 dB` | **`+5.0°` / `144.56 dB` / `-4.31 dB`** | **`+4.39 dB`** | `146.85 dB` |
| **10.0°** | `+10.5°` / `139.93 dB` / `+1.91 dB` | **`+10.0°` / `144.06 dB` / `-2.44 dB`** | **`+4.13 dB`** | `146.41 dB` |
| **14.5°** | `+14.0°` / `141.79 dB` / `-0.11 dB` | **`+14.5°` / `143.29 dB` / `-0.75 dB`** | **`+1.50 dB`** | `145.71 dB` |
| **15.0°** | `+14.5°` / `141.88 dB` / `-0.06 dB` | **`+15.0°` / `143.18 dB` / `-0.58 dB`** | **`+1.30 dB`** | `145.62 dB` |
| **20.0°** | `+20.5°` / `140.26 dB` / `+1.57 dB` | **`+20.0°` / `141.80 dB` / `+1.05 dB`** | **`+1.54 dB`** | `144.36 dB` |
| **30.0°** | `+31.0°` / `133.81 dB` / `+6.81 dB` | **`+31.5°` / `137.10 dB` / `+3.99 dB`** | **`+3.29 dB`** | `140.05 dB` |

*Physics Note:* Because physical `TCT40-16T` outer diameter (`16 mm`) forces minimum pitch $d = 17.15\text{ mm} \approx 2.0\lambda$, first-order grating lobes enter the visible region beyond $\theta_{\text{max}} = \arcsin(\lambda / 2d) = \pm 14.49^\circ$. Rev 4.2 operates cleanly inside `±14.5°` with negative PSLL and zero pointing squint; steering beyond `±15°` requires staggered/aperiodic element geometry (deferred to v5.0).

### B. 500-Run 3-Sigma Non-Ideal Corner Margin (`Z = 250 mm`, `15–40 °C`)

* **Focal SPL (3-Sigma Worst):** `131.52 dB` (`132.41 dB` mean) under `f0 ± 1 kHz`, `C0 ± 20%`, `Cm/Rm ± 15%`, `R_DMP ± 1%`.
* **Echo SNR (3-Sigma Worst):** `39.36 dB` (`41.15 dB` mean) — `+19.36 dB` margin above `20 dB` detection threshold.
* **Thermal Compensation (`U_BME1`):** Cuts `15–40 °C` ToF range error from **`8.49 mm` → `0.24 mm` (`-97.1%`)**.
* **Phase Dispersion (P99):** `23.53°` RMS across 32 unbinned transducers.

---

## 3. Rev 4.2 Zero-Conflict Pin Contract (`ESP32-S3-DevKitC-1 v1.1`)

| Net Name | Rev 4.2 Header & Pin | ESP32-S3 GPIO / Rail | Peripheral / Isolation Rationale |
| :--- | :--- | :--- | :--- |
| `PWR_3V3` / `PWR_5V` | `J_MCU_L1` Pin 1 / Pin 21 | `3V3` / `5V` | Exact power-rail alignment; Pin 3 (`RST`) untouched |
| `PWM_CH0..CH4` | `J_MCU_L1` Pins 16–20 | `GPIO10, 11, 12, 13, 14` | Non-strapping, Octal-PSRAM-safe; grouped with `CH5..7` |
| `PWM_CH5..CH7` | `J_MCU_L1` Pins 9–11 | `GPIO16, 17, 18` | All 8 high-$di/dt$ PWM channels isolated on left header |
| `AFE_ECHO_OUT` | `J_MCU_R1` Pin 4 | `GPIO1 (ADC1_CH0)` | 1 MSPS DMA input physically isolated on right header |
| `I2C_SDA` / `I2C_SCL` | `J_MCU_L1` Pin 12 / Pin 15 | `GPIO8` / `GPIO9` | Clean `U_BME1` bus; zero RGB LED contention |
| `I2S_MCLK/BCLK/LRCK/DIN/DOUT` | `J_MCU_L1` Pins 4–8 | `GPIO4, 5, 6, 7, 15` | Unchanged audio bus |
| `VETO_INT` / `AMP_SD` | `J_MCU_R1` Pin 9 / Pin 17 | `GPIO39` / `GPIO47` | Safety interrupt & Class-D mute; zero RGB LED contention |