<!-- REV52_HERO_START -->
## Rev 5.2 (`Hex-37`) — Featured Hardware & Live Digital Twin

* **Live Interactive Digital Twin + Schematic/PCB Viewer:** [**Open Hex-37 Digital Twin**](https://pratkan.github.io/phonic-aegis-v4-1/hex37_digital_twin_viewer.html)
* **Hardware Spec:** Dual 4-layer circular PCBs (`90.0 mm` nominal dia / `45.0 mm` centerline radius, `0.15 mm` Edge.Cuts stroke), 37× `MA40S4S` @ `10.2 mm` hex pitch, 0 strict KiCad 9.0 DRC.

![Rev 5.2 Hex-37 Digital Twin Verification](docs/assets/hex37_digital_twin_v5_2.png)

### 3D Rendered Boards
| Board A — Emitter (Top 3D) | Board A — Emitter (Bottom 3D) |
| :---: | :---: |
| ![Board A — Emitter (Top 3D)](docs/assets/hex37_emitter_3d_top.png) | ![Board A — Emitter (Bottom 3D)](docs/assets/hex37_emitter_3d_bottom.png) |

| Board B — Carrier (Top 3D) | Board B — Carrier (Bottom 3D) |
| :---: | :---: |
| ![Board B — Carrier (Top 3D)](docs/assets/hex37_carrier_3d_top.png) | ![Board B — Carrier (Bottom 3D)](docs/assets/hex37_carrier_3d_bottom.png) |

### Assembly Previews & CAD Files
| Board A — Emitter Array (`hex37_emitter`) | Board B — Carrier (`hex37_carrier`) |
| :---: | :---: |
| ![Board A Emitter Assembly](docs/assets/board_a_emitter_assembly_preview.svg) | ![Board B Carrier Assembly](docs/assets/board_b_carrier_assembly_preview.svg) |
| [Schematic PDF](docs/assets/hex37_emitter_schematic.pdf) · [PCB Layout PDF](docs/assets/hex37_emitter_layout.pdf) · [KiCad PCB](rev5_2_hex37/06_kicad_hex37_hardware/04_pcb_layout/hex37_emitter.kicad_pcb) | [Schematic PDF](docs/assets/hex37_carrier_schematic.pdf) · [PCB Layout PDF](docs/assets/hex37_carrier_layout.pdf) · [KiCad PCB](rev5_2_hex37/06_kicad_hex37_hardware/04_pcb_layout/hex37_carrier.kicad_pcb) |

<!-- REV52_HERO_END -->

<!-- REV52_DOSSIER_START -->
### Stage 09 — Unified Technical Dossier & Verification Seal (`v5.2-hex37-dossier-v2`)

* **Unified Architecture & Multi-Physics Report (Stages 00–08):** [`PHONIC_AEGIS_V5_2_UNIFIED_DOSSIER.md`](rev5_2_hex37/09_unified_dossier/PHONIC_AEGIS_V5_2_UNIFIED_DOSSIER.md)
* **Cryptographic Manifest (82/82 Artifacts + Stage 09 Seal):** [`SHA256_MANIFEST_DOSSIER.txt`](rev5_2_hex37/09_unified_dossier/SHA256_MANIFEST_DOSSIER.txt)
* **Sealed Release Tag:** [`v5.2-hex37-dossier-v2`](https://github.com/pratkan/phonic-aegis-v4-1/tree/v5.2-hex37-dossier-v2) · Covers RTL silicon timing, NSGA-II physics, Verilator–ngspice co-sim, Bio-AFE stability, 4-layer KiCad 9.0 fab freeze, 3D k-Wave/OptiX twin, and Board B ESP32-S3 C-to-RTL co-sim (7/7 PASS).
<!-- REV52_DOSSIER_END -->
# Phonic Aegis v4.1

[![Hardware CI/CD](https://github.com/pratkan/phonic-aegis-v4-1/actions/workflows/hardware-ci.yml/badge.svg)](https://github.com/pratkan/phonic-aegis-v4-1/actions/workflows/hardware-ci.yml)
[![KiCad](https://img.shields.io/badge/KiCad-9.0-314CB0?logo=kicad&logoColor=white)](https://www.kicad.org/)
[![ERC](https://img.shields.io/badge/Schematic%20ERC-0%20Errors%20%7C%200%20Warnings-2EA043)](ERC_FINAL.rpt)
[![DRC](https://img.shields.io/badge/PCB%20DRC-0%20Violations%20%7C%200%20Unconnected-2EA043)](DRC_FINAL.rpt)
[![Live Portal](https://img.shields.io/badge/GitHub%20Pages-Live%20Portal-0969DA)](https://pratkan.github.io/phonic-aegis-v4-1/)

**Phonic Aegis v4.1** is an open-hardware 40 kHz phased-array ultrasonic beamforming, closed-loop pulse-echo sonar, and 200 Hz mid-air haptic feedback platform—designed in KiCad 9.0 with an automated hardware CI/CD pipeline, `ngspice` verification digital twin, and 3D acoustic field simulator.

---

## Live Interactive Portals

| Portal | Description | URL |
| :--- | :--- | :--- |
| **Hardware & DVP&R Portal** | Interactive PCB top/bottom SVG layout viewer, schematic PDF, BOM, and ERC/DRC verification status | [pratkan.github.io/phonic-aegis-v4-1](https://pratkan.github.io/phonic-aegis-v4-1/) |
| **ngspice Verification Digital Twin** | BVD transducer physics, burst rail droop (`21.5 mV`), `MCP6002` AFE gain, and closed-loop pulse-echo/haptic telemetry | [digital-twin.html](https://pratkan.github.io/phonic-aegis-v4-1/digital-twin.html) |
| **3D Acoustic Beamforming Simulator** | Interactive 8-channel hardware vs. 32-channel ideal steering and grating-lobe visualizer | [acoustic_sim.html](https://pratkan.github.io/phonic-aegis-v4-1/acoustic_sim.html) |

---

## Hardware Architecture

Built on a `151.63 mm × 168.01 mm` PCB in KiCad 9.0, Phonic Aegis v4.1 combines high-SPL ultrasonic transmission with reciprocal pulse-echo reception:

* **32-Element Phased Ultrasonic Array:** `8 cols × 4 rows` of **TCT40-16T** 40 kHz transducers (`17.15 mm × 17.15 mm` element pitch, `1.999 λ` spacing, `120.06 mm × 51.46 mm` active aperture), driven across 8 independent phase-steered column channels.
* **8-Channel High-Current Drive & Damping Stage:** 4× dual-channel drivers (`U_DRV1`–`U_DRV4`) backed by `80 µF` bulk rail decoupling (`21.5 mV` burst droop), per-channel `1 µF` DC-blocking capacitors (`C_BLK1`–`C_BLK8`), PWM series resistors (`R_PWM1`–`R_PWM8`), and `82 Ω` damping networks (`R_DMP1`–`R_DMP8`) for rapid ring-down decay.
* **Closed-Loop Pulse-Echo Analog Front-End:** Dual op-amp AFE (`U_AFE1` **MCP6002**, verified `9.15 V/V` gain at `40 kHz`, `f_-3dB = 90.9 kHz`) with AC-coupled high-pass filtering (`C_HP1/2`, `R_B1/2`, `R_FB1/2`, `R_IN1/2`), piezo receive header (`J_PIEZO1`), ambient microphone input (`J_AMB_MIC1`), and environmental sensor (`U_BME1`) for real-time speed-of-sound compensation.
* **Audio & Power Subsystems:** Class-D I2S amplifier (`U_MAX98357A1`), I2S codec interface (`U_PCM1`), dual MCU headers (`J_MCU_L1`, `J_MCU_R1`), barrel jack input (`J_PWR1`), and onboard buck regulator (`U_BUCK1`).

---

## Verification & Simulation Scorecard

### KiCad 9 Electrical & Design Rule Checks
| Check | Scope | Result | Artifact |
| :--- | :--- | :--- | :--- |
| **Schematic ERC** | Errors & Warnings (`--severity-all`) | **PASS** — `0 Errors`, `0 Warnings` | `ERC_FINAL.rpt` |
| **PCB DRC** | Errors & Unconnected Items (`--severity-error`) | **PASS** — `0 Violations`, `0 Unconnected Pads`, `0 Footprint Errors` | `DRC_FINAL.rpt` |

### 3D Acoustic Array Beamforming (`verification/acoustic_sim.py`)
* **Axial Peak Output:** `141.47 dB SPL @ Z = 100 mm` (`150 mm` focal law)
* **8-Channel Hardware vs. 32-Channel Ideal Steering (`Z = 150 mm`):**

| Target Angle | 8-Ch Peak Angle | 8-Ch Peak SPL | HPBW | PSLL (Grating Lobe) | 32-Ch Ideal SPL |
| :---: | :---: | :---: | :---: | :---: | :---: |
| `0.0°` | `-4.5°` | `139.62 dB` | `14.0°` | `0.86 dB @ 18.0°` | `147.00 dB` |
| `10.0°` | `10.5°` | `139.93 dB` | `10.5°` | `1.91 dB @ -14.0°` | `146.41 dB` |
| `15.0°` | `14.5°` | `141.88 dB` | `10.0°` | `-0.06 dB @ -15.0°` | `145.62 dB` |
| `20.0°` | `20.5°` | `140.26 dB` | `4.5°` | `1.57 dB @ 14.0°` | `144.36 dB` |
| `30.0°` | `31.0°` | `133.81 dB` | `4.5°` | `6.81 dB @ 17.5°` | `140.05 dB` |

### Closed-Loop Pulse-Echo Sonar & 200 Hz Haptic Beam-Lock (`verification/pulse_echo_sim.py`)
* **Target Range & Round-Trip ToF:** `250.0 mm` (`1.458 ms`)
* **Ring-Down Blanking & Modulation:** `400 µs` `R_DMP` blanking window; `200 Hz` AM haptic focal modulation
* **Calibrated Acoustic & AFE Link Budget (`Z_ref = 100 mm`, `17.15 mm` pitch):** `133.32 dB SPL` focal pressure, `~237 mV RMS` (`671 mVpp`) linear `MCP6002` echo signal, `~42.2 dB` SNR
* **Real-Time MCU State Machine:** [`firmware/phonic_aegis_closed_loop.c`](firmware/phonic_aegis_closed_loop.c) (`TX_BURST` → `DAMP_BLANK` → `ADC_ECHO_CAPTURE` → `PHASE_UPDATE`)

---

## Repository Layout

```text
phonic_aegis_v4_1/
├── .github/workflows/hardware-ci.yml   # Decoupled host-native + UID-mapped KiCad 9 Docker CI/CD
├── docs/                               # GitHub Pages release portal, Digital Twin & 3D simulator
│   ├── index.html
│   ├── digital-twin.html
│   ├── acoustic_sim.html
│   └── assets/                         # Exported top/bottom PCB SVGs & schematic PDF
├── firmware/
│   └── phonic_aegis_closed_loop.c      # Bare-metal 8-channel ToF & phase-lock C firmware
├── verification/
│   ├── acoustic_sim.py                 # 3D phased-array beamforming & grating-lobe model
│   ├── pulse_echo_sim.py               # Pulse-echo ToF, MCP6002 SNR & haptic force estimator
│   ├── build_release_portal.py         # Automated SVG/PDF exporter & DVP&R portal generator
│   └── results/                        # ERC/DRC reports & simulation JSON metrics
├── verify_phonic_aegis.py              # ngspice BVD, rail droop, AFE & FMEA digital twin runner
├── placed_bom.csv                      # Component placement & Bill of Materials
├── DVPR.md                             # Design Verification Plan & Report
├── phonic_aegis_v4_1.kicad_sch         # KiCad 9.0 Schematic
└── phonic_aegis_v4_1.kicad_pcb         # KiCad 9.0 PCB Layout
```

---

## Reproducing Verification Locally

Run the exact CI verification suite using the stateless `kicad/kicad:9.0` container:

```bash
mkdir -p verification/results docs/assets
docker run --rm -e HOME=/tmp --user "$(id -u):$(id -g)" -v "$PWD:/work" -w /work kicad/kicad:9.0 sh -c "
  kicad-cli sch erc --severity-error --exit-code-violations --units mm --output ERC_FINAL.rpt phonic_aegis_v4_1.kicad_sch &&
  kicad-cli pcb drc --severity-error --exit-code-violations --units mm --output DRC_FINAL.rpt phonic_aegis_v4_1.kicad_pcb &&
  python3 verification/acoustic_sim.py &&
  python3 verification/pulse_echo_sim.py &&
  python3 verification/build_release_portal.py
"
```

## Interactive Digital Twin (Rev 5.2 Hex-37)

* **Live Interactive Twin (Web):** [**Open Hex-37 Digital Twin**](https://pratkan.github.io/phonic-aegis-v4-1/hex37_digital_twin_viewer.html)  
  *(Source HTML file: [`hex37_digital_twin_viewer.html`](rev5_2_hex37/06_kicad_hex37_hardware/08_digital_twin/hex37_digital_twin_viewer.html))*
* **4-Panel Proof Figure:** [`hex37_digital_twin_v5_2.png`](rev5_2_hex37/06_kicad_hex37_hardware/08_digital_twin/hex37_digital_twin_v5_2.png)
* **Verification JSON:** [`hex37_digital_twin_results.json`](rev5_2_hex37/06_kicad_hex37_hardware/08_digital_twin/hex37_digital_twin_results.json)

## Evolution & Progress Across Variations

| Variation | Core Architecture | Array / Transducers | Drive & Timing | Status / Key Metrics |
| :--- | :--- | :--- | :--- | :--- |
| **v1 (`MHABP-2026-X8`)** | Classic ESP32, 16 LEDC ch | 64× `TCT40-16T` | 8× `TC4427`, `TIP120` analog modulator | Archived baseline concept |
| **v2.0** | Classic ESP32 dual-core RTOS | 64× `TCT40-16T` | Software-defined PWAM (removed `TIP120`) | Target BOM `< INR 3,500` |
| **v4.1** *(Baseline PCB)* | ESP32-S3 + 8-ch Sparse Golomb | 32× `TCT40-16T` (16.5 mm pitch) | 4× `TC4427EPA` + `1.65 mH` toroids (48 Vrms) | 0-DRC KiCad 9.0 PCB; strong piezo AFE (`333.3 µs` Q15), failed SOA/grating lobes (`±31°`) |
| **v5.0** *(Audit/Kill)* | Monolithic 2-board concept | 32× `TCT40-16T` + `EE16 N87` | 12 V LC + RCD clamp | **Failed CI (5/6 gates red):** 177 ERC warnings, 178 parity conflicts, 19 unannotated BOM refs |
| **Rev 5.1 v4 (`D-Hex91`)** | Lattice `LFE5U-45F-6BG381C` FPGA | 91× `MA40S4S` (10.5 mm pitch) | 3-level BTL, `100 MHz` (`0.144°/LSB`), `D=833/1250` | **RTL Locked:** Timing closed @ `105.31 MHz` (`+0.50 ns` slack), `hw_safe_n` `11.714 ns` kill |
| **Rev 5.2 (`Hex-37`)** *(Fab Freeze)* | Split-Brain: ESP32-S3 + Colorlight i9 SOM | 37× `MA40S4S` (10.2 mm pitch, 90.2 mm 4L PCB) | 37× `TC4427AEOA713` 12 V 3-level BTL (`H3 = -66.3 dBc`) | **RELEASED (`v5.2-hex37-fab-freeze`):** Gates 1–7 PASS, 0 strict KiCad 9.0 DRC, 290/290 BOM (`INR 19,166`), 24/24 SHA-256 sealed |

<!-- HEX37_VIDEOS_README_START -->
### Rev 5.2 (Hex-37) Simulation Videos

Watch all simulation renders inside the live interactive viewer: [**Open Hex-37 Digital Twin (with Video Player)**](https://pratkan.github.io/phonic-aegis-v4-1/hex37_digital_twin_viewer.html#hex37-video-showcase)

| Video | Scope | Direct Links |
| --- | --- | --- |
| **On-User & By-User Scenario (3D OptiX)** | Wearable fit, thyroid/sternum piezo sensing, -15° → +15° beam steering, -30° quiet zone, and 0.35 m proximity async kill. | [Watch MP4 (10.28 MB)](https://pratkan.github.io/phonic-aegis-v4-1/media/phonic_aegis_hex37_USER_SCENARIO_1080p30.mp4) · [Repo File](docs/media/phonic_aegis_hex37_USER_SCENARIO_1080p30.mp4) |
| **Hex-37 Hardware & Acoustic Digital Twin (3D OptiX)** | 14.500 mm KiCad stack mating, 354 µs TC4427 async kill ring-down (-21.69 dB), and 3D k-Wave acoustic field. | [Watch MP4 (9.71 MB)](https://pratkan.github.io/phonic-aegis-v4-1/media/phonic_aegis_hex37_DIGITAL_TWIN_1080p30.mp4) · [Repo File](docs/media/phonic_aegis_hex37_DIGITAL_TWIN_1080p30.mp4) |
| **2D Analytical Physics Validation (1080p60)** | k-Wave nonlinear acoustic propagation, Rayleigh-Sommerfeld beam patterns, and Monte Carlo verification. | [Watch MP4 (7.73 MB)](https://pratkan.github.io/phonic-aegis-v4-1/media/phonic_aegis_hex37_MASTER_validation_1080p60.mp4) · [Repo File](docs/media/phonic_aegis_hex37_MASTER_validation_1080p60.mp4) |
<!-- HEX37_VIDEOS_README_END -->
