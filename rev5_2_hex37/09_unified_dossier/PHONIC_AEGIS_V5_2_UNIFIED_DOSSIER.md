# PHONIC AEGIS v5.2-Hex37
## Unified System Architecture & Multi-Physics Verification Dossier (Stages 00–08)

| Document Field | Sealed Value |
| :--- | :--- |
| **System Designation** | **Phonic Aegis v5.2-Hex37** — Split-Brain Bidirectional Parametric Ultrasonic Transceiver |
| **Repository Root** | `phonic_aegis_pyramid_v5_2/` (Stages 00–08) |
| **Release Baseline** | `v5.2-hex37-fab-freeze` · `v5.2-hex37-digital-twin-v1` · `v5.2-hex37-fw-cosim-v1` (`HEAD 421a20e`) |
| **Primary Compute / RF-Acoustic Stack** | ESP32-S3-WROOM-1 (Afferent/DSP/Env) $\leftrightarrow$ Lattice ECP5-45F SOM (Colorlight i9 v7.2) $\rightarrow$ 37× Murata MA40S4S (12 V 3-Level BTL) |
| **Verification Scope** | RTL Silicon Timing · NSGA-II Multi-Physics · Verilator–ngspice Co-Sim · Bio-AFE Stability · 4-Layer KiCad 9.0 Fab · 3D k-Wave/OptiX Twin · ESP-IDF C-to-RTL Co-Sim |
| **Cryptographic Seal Status** | **82 Sealed Artifact Hashes** (32 Capstone + 24 Hardware + 8 Digital Twin + 18 Firmware) — **100% Verified** |

---

## 1. Architectural Lineage & First-Principles System Design

### 1.1 Physics-Driven Evolution (v4.1 $\rightarrow$ v5.1 $\rightarrow$ v5.2-Hex37)

The `v5.2-Hex37` architecture emerged directly from falsifying two earlier design candidates against acoustic, circuit, and electromechanical first principles:

1. **Why `v4.1` (ESP32-S3, 8-Ch / 32× `TCT40-16T`, 1.65 mH LC Toroids) Failed First-Principles Review:**
   * **Sub-Aperture Directivity Lock & Grating Lobes:** At $f_c = 40\text{ kHz}$ ($\lambda \approx 8.58\text{ mm}$), paralleling four 16 mm `TCT40-16T` capsules per channel creates a rigid $D_{\text{sub}} \ge 32\text{ mm}$ ($3.73\lambda$) sub-aperture with a $13.7^\circ$ half-power beamwidth, steering directly into its own element null beyond $\pm 7^\circ\text{–}10^\circ$ while sparse Golomb gaps spawn a **$+17.0\text{ dB}$ grating lobe** at $+15^\circ$.
   * **Berktay Quadratic Fill-Factor Penalty:** Self-demodulated audio pressure scales as $p_{\text{audio}} \propto \frac{\partial^2}{\partial t^2} E^2(t) \propto p_0^2$, imposing a $+12\text{ dB/octave}$ tilt ($42.2\text{ dB}$ boost across $300\text{–}3400\text{ Hz}$) and a $12\text{ dB}$ audible SPL penalty for every halving of carrier fill factor.
   * **Resonant LC Phase-Drift Catastrophe & SOA Breach:** Driving $9.6\text{ nF}$ parallel piezo capacitance ($\pm 20\text{–}30\%$ spread) through a $1.65\text{ mH}$ toroid ($Q \approx 4.0$) injects $\Delta\phi \approx \arctan(Q\,\Delta C/C) = \pm 38.7^\circ$ to $\pm 50.2^\circ$ phase error without manual LCR binning, chokes acoustic bandwidth to **$1.91\text{ kHz}$**, and violates continuous transducer voltage SOA by $2.67\times$ (48.0 Vrms vs. 18.0 Vrms limit, 80.81 W).
   * **Retained Crown Jewels:** Two closed-loop sensing pillars from `v4.1` proved mathematically indispensable and were preserved intact in `v5.2`: **(a)** differential thyroid/sternum piezo sensing ($>28\text{ dB}$ CMRR) to isolate wearer vocalization from ambient room noise, and **(b)** real-time BME680 $c(T, RH)$ tracking, since a $15^\circ\text{C}$ ambient swing shifts $\lambda$ by $2.6\%$ ($\approx 42^\circ\text{–}65^\circ$ aperture phase error across a steered array).
2. **Why `v5.1` Monolithic (`D-Hex91` bare BGA + `TCT40-16T`) Was Dominated:** While `v5.1` validated the 100 MHz ECP5-45F digital beamforming core and zero-transformer 3-level BTL drive, using 16 mm `TCT40-16T` cans left acoustic bandwidth choked at $2.05\text{ kHz}$, omitted the bidirectional MCU/AFE brain, and demanded a high-risk 6-layer 381-ball BGA board (₹50,600 est.).
3. **The `v5.2-Hex37` Split-Brain Solution:** Pairs an off-the-shelf Colorlight i9 v7.2 ECP5-45F SOM (200-pin DDR2 SODIMM) with an ESP32-S3-WROOM-1 host over 10 MHz Mode-0 SPI, driving **37 densely packed 10.0 mm Murata `MA40S4S` capsules** (10.200 mm hex pitch, $1.19\lambda$) via direct **12 V `TC4427` 3-level BTL H-bridges**. This doubles acoustic BVD bandwidth to **$3.58\text{ kHz}$**, eliminates all custom magnetics and LC phase drift, preserves full `MODE_USER` software-defined aperture morphing, and reduces single-unit build cost to **$225.48 (₹19,166)**.

### 1.2 System Signal & Safety Dataflow

* **Afferent / Sensing Path:** Differential Thyroid & Sternum Piezos $\rightarrow$ Board B JFET/OPA2172 AFE (+19.97 dB, 54.73 dB CMRR, 3.8 kHz Sallen-Key LPF) $\rightarrow$ PCM1808PWR 24-bit I2S ADC (48 kHz) $\rightarrow$ ESP32-S3 Q15 Pre-Whitened NLMS + 83.3 µs Look-Ahead Clamper + Berktay-PWAM $\Delta\Sigma$ Modulator.
* **Environmental Compensation Loop:** Board B BME680 (I2C @ `0x76`) $\rightarrow$ ESP32-S3 $c(T, RH, P)$ solver (5 s task; triggers re-steering when $|\Delta c| \ge 0.25\text{ m/s}$).
* **Efferent Phased-Array Path:** ESP32-S3 SPI2 (48-bit Mode-0, 10 MHz) $\rightarrow$ Colorlight i9 ECP5-45F (100.000 MHz via `EHXPLLL`) $\rightarrow$ `J1`/`J2` Mezzanine (74 PWM pairs + 16 GND + 10 +12 V) $\rightarrow$ Board A 37× `TC4427AEOA713` + 100 Ω damping + 74× 10 kΩ fail-safe pull-downs $\rightarrow$ 37× `MA40S4S`.
* **Clock-Independent Hardware Interlock:** Physical E-Stop / ToF proximity switch + UVLO/OVLO $\rightarrow$ Board B discrete SN74LVC latch & $\ge 50\text{ ns}$ pulse stretcher $\rightarrow$ FPGA `en_gate_in` / `fault_in` $\rightarrow$ combinational `hw_safe_n` AND-gating on all PWM pads (forces TC4427 low-side dynamic braking even with FPGA `clk` halted).

---

## 2. Stage 01 — Deterministic Silicon RTL & FPGA Implementation

The digital beamforming engine (`01_rtl_fpga_locked/phonic_aegis_hex91_core.sv` and `phonic_aegis_hex91_spi_top.sv`) implements a parameterized 91-channel, 3-level BTL phase-and-amplitude synthesizer clocked at $100.0\text{ MHz}$ ($2500\text{ ticks/cycle}$ at $40\text{ kHz}$, yielding **$0.144^\circ$ phase LSB** and **$0.041^\circ$ RMS quantization error**).

### 2.1 Microarchitecture & Selective Harmonic Elimination (SHE-PWM)

* **Zero-Combo-Bottleneck BRAM Pipeline (`v4` Architecture):** Replaces large shadow flip-flop mux trees with dual 128×23 Simple Dual-Port Block RAMs (`mem_scan` + `mem_rd`), a 91-bit asynchronous-reset `ch_written_q` dirty mask, and a 5-stage pipelined `ST_SCAN` engine decoupling `DP16KD` $\rightarrow$ `MULT18X18D` $\rightarrow$ edge calculation $\rightarrow$ FF broadcast. All active channel updates commit atomically on the 40 kHz frame boundary (`swap_en_rep_q`).
* **3-Level BTL SHE-PWM & Hardware Dead-Time:** Each channel encodes `+V = 2'b10`, `0V = 2'b00`, `-V = 2'b01` (`2'b11` hardware-forbidden) with an enforced `DEADTIME_TICKS = 4` (**$40\text{ ns}$**) guard band. Operating at peak `global_duty = 833` ticks ($D = 833/1250 = 0.6664$) preserves $86.6\%$ ($-1.25\text{ dB}$) of fundamental amplitude while mathematically nulling the $120\text{ kHz}$ third harmonic:

$$\frac{H_3}{H_1} = \frac{\frac{1}{3}\sin\!\left(\frac{3\pi D}{2}\right)}{\sin\!\left(\frac{\pi D}{2}\right)} = 0.0484\% \implies -66.3\text{ dBc}$$

* **4-Pin Mode-0 SPI Contract:** 48-bit MSB-first frame (`[47]=rw`, `[46:44]=3'b000`, `[43:32]=reg_addr[11:0]`, `[31:0]=wdata/rdata`) with single-transaction readback (zero dummy bytes) and 2/3-FF input synchronizers in the 100 MHz domain. Channel registers at `0x100 + 4*ch` pack `[11:0]` phase delay ticks and `[26:16]` Q10 apodization weight.

### 2.2 Multi-Target Post-P&R Silicon Results

| Synthesis / P&R Target | Active Channels | Post-P&R $F_{\max}$ | LUT4 / Comb | Registers (FF) | DP16KD / DSP | User I/O | Notes / Artifact |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **LFE5U-45F-6BG381C** (Full Ref.) | 91 | **105.31 MHz** (+0.50 ns) | 13,367 (30%) | 6,469 (14%) | 2 / 1 | 194/245 (79%) | Locked v4 bitstream (`af06e5ee...911e8e`); `[T1]`–`[T7c]`, `[S1]`–`[S6]` PASS |
| **LFE5U-25F-6BG256** (Compact Ref.) | 91 | **110.27 MHz** (+10.3%) | 10,164 (41%) | — | — | — | Tier-0 capstone benchmark; 0 DRC |
| **LFE5U-45F-6BG381C** (Colorlight i9 v7.2) | 37 (`MODE_USER`) | **102.47 MHz** (+2.47 MHz) | 5,819 (13.3%) | 3,819 (8.7%) | 0 / 1 | 86 locked | **0 bytes modified** in Tier-0 RTL; `EHXPLLL` 25 $\rightarrow$ 100 MHz; `phonic_aegis_hex37_i9.bit` (268,067 B) |

### 2.3 Asynchronous Safety Timing Audit (`hw_safe_n`)

* **Path 2 (`<async>` $\rightarrow$ `<async>`, `en_gate_in` $\rightarrow$ `pwm_p[55]`):** **$11.714\text{ ns}$** fabric-only (0.472 ns logic + 11.242 ns diagonal route). Cuts off all PWM pads combinationally even when `clk` is halted; adjacent `pwm_p`/`pwm_n` pads minimize intra-channel shutoff skew.
* **Path 3 (`<async>` $\rightarrow$ `posedge clk`, `en_gate_in` $\rightarrow$ `out_n_q.LSR`):** **$10.930\text{ ns}$** (0.93 ns over single-cycle recovery across the 547-sink un-replicated LSR net). Safe on assertion (immediate kill) and safe on release because `armed_q` stays cleared until a new SPI `ARM` after 2-FF synchronization; explicitly mitigated in hardware on Board B by the $\ge 50\text{ ns}$ discrete fault pulse stretcher so sub-10 ns glitches cannot partially clear channel FFs while leaving `armed_q` high.
* **Path 4 (`posedge clk` $\rightarrow$ `<async>`, `out_p_q` $\rightarrow$ `pwm_p[56]`):** **$6.988\text{ ns}$** (intentionally excludes IOLOGIC FF packing to preserve combinational `& hw_safe_n` gating).

---

## 3. Stage 02 — Tier 1 Multi-Physics, Berktay-PWAM DSP & NSGA-II Pareto Proof

`02_tier1_pareto_physics/tier1_pareto_physics.py` coupled exact Bessel $J_1$ circular-piston directivity, 2D hexagonal array factors, complex Butterworth–Van Dyke (BVD) electromechanical transfer functions, ISO 9613-1 atmospheric absorption ($\alpha_{40\text{k}} = 1.31\text{ dB/m}$ at $20^\circ\text{C}$, $50\%\text{ RH}$, $c_0 = 343.8\text{ m/s}$), and Rayleigh-zone acoustic propagation at $z = 2.0\text{ m}$ inside a constrained NSGA-II search across **34 architectural genomes**.

### 3.1 Constrained Multi-Objective Pareto Frontier (Rayleigh-Corrected @ $z = 2.0\text{ m}$)

Only **4 of 34** candidate architectures satisfied all hard physical constraints (voltage/thermal SOA, speech-band BVD bandwidth, bidirectional sensing, and grating-lobe suppression across $\pm 15^\circ$); all 4 formed the monotonic, unclipped Rank-1 Pareto frontier:

| Candidate Architecture | Active Dia. (mm) | Drive / SOA ($V_{\text{rms}}$) | System Power (W) | BVD BW (kHz) | PSL @ $+15^\circ$ | Carrier @ 2 m (dB) | Audio @ 2 m (dB) | Est. BOM (INR) | Feasibility Verdict |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `v4.1_Baseline_8ch_32el` | 264.0 | 48.0 / 18.0 | 80.81 | 1.91 | +17.0 dB | 136.1 | 92.3 | ₹7,000 | **FAIL** (`soa`, `bw`, `no_gl_15deg`) |
| `v5.1_Monolithic_Hex91_TCT40` | 181.5 | 9.35 / 18.0 | 12.30 | 2.05 | -18.8 dB | 128.0 | 76.1 | ₹50,600 | **FAIL** (`bw`, `bidir_rx`) |
| `Hex19_MA40S4S_12V_3L_BTL_SOM` | 51.0 | 9.35 / 10.0 | 3.62 | 3.58 | -25.1 dB | 118.3 | 56.6 | ₹17,700 | **PASS (Rank-1 Pareto)** |
| **`Hex37_MA40S4S_12V_3L_BTL_SOM`** | **71.4** | **9.35 / 10.0** | **5.72** | **3.58** | **-27.9 dB** | **124.6** | **69.2** | **₹22,800** *(actual ₹19,166)* | **PASS (Wearable Pareto Knee)** |
| `Hex61_MA40S4S_12V_3L_BTL_SOM` | 91.8 | 9.35 / 10.0 | 8.53 | 3.58 | -28.4 dB | 129.2 | 78.3 | ₹29,700 | **PASS (Rank-1 Pareto)** |
| `Hex91_MA40S4S_12V_3L_BTL_SOM` | 112.2 | 9.35 / 10.0 | 12.04 | 3.58 | **-34.3 dB** | 132.6 | 85.3 | ₹38,200 | **PASS (Flagship Pareto)** |

* **Locked `MA40S4S` BVD Parameters:** $f_s = 40.001\text{ kHz}$, $C_0 = 2.55\text{ nF}$, $R_m = 1000\ \Omega$, $L_m = 45\text{ mH}$, $C_m = 351.8\text{ pF}$, $Q_m = 11.31$, free ring-down $\tau = 2L_m/R_m = 90.0\ \mu\text{s}$ ($-20\text{ dB}$ in $\approx 207\ \mu\text{s}$).
* **Software-Defined Aperture Morphing (`VirtualSparse-16` inside `D-Hex91`):** Firmware masking activates 16 elements across the full 105.0 mm ($12.24\lambda$) baseline to yield 198/240 (82.5%) non-redundant ordered baselines (4.0° HPBW, -8.94 dB SL) strictly for linear 40 kHz DoA/imaging (incurs -30.2 dB parametric audio penalty; not used for speech).

### 3.2 Tier 1B — 11-Bit Quantized FPGA Berktay-PWAM + 1st-Order $\Delta\Sigma$ Noise Shaping

Evaluating 1 kHz modulation ($m = 0.80$) through the FPGA's exact 11-bit `gduty` register (`0..833`) revealed that periodic 40 kHz quantization spurs at $h = 4..9$ are amplified by $h^2$ (up to $+38\text{ dB}$) under Berktay's $\frac{\partial^2}{\partial t^2}$ operator. Adding a lightweight **1st-order error-feedback $\Delta\Sigma$ loop** in the $E^2$ domain on the ESP32-S3 pushes quantization energy above the `MA40S4S`'s 3.58 kHz BVD passband:

| Modulation Scheme ($m = 0.80$, 1 kHz) | Speech THD (2–4 kHz) | BVD-Filtered THD (2–9 kHz) | Speech THD+N (0.3–3.5 kHz) | $H_2$ (dBc) | $H_3$ (dBc) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `raw_dsb_am` | 56.901% | 41.905% | 41.866% | -8.28 | -15.72 |
| `sqrt_am_only` | 34.537% | 26.669% | 26.648% | -11.50 | -36.97 |
| `berktay_pwam_11bit` | 0.297% | 2.110% | 0.193% | -58.04 | -56.67 |
| **`berktay_pwam_11bit_dsm1`** | **0.045%** | **0.401%** | **0.095%** | **-88.10** | **-76.01** |

---

## 4. Stage 03 — Tier 2 Cycle-Accurate Co-Simulation (Verilator $\rightarrow$ ngspice-42)

`03_tier2_cosim_rtl_spice/` executed the locked `phonic_aegis_hex91_spi_top.sv` RTL under Verilator driven by a native C++ ESP32-S3 host (10 MHz 48-bit Mode-0 SPI) for 4.8 ms (480,000 clock ticks: 0.0–1.2 ms steady-state $D = 833/1250$; 1.2–4.2 ms live 40 kSPS SPI streaming of two 48-bit frames = 9.84 µs per 25 µs period; 4.300 ms clock-halted `en_gate_in = 0` fault), piping exact `pwm_p`/`pwm_n` PWL waveforms into `ngspice-42` (`TC4427_BTL` + `MA40S4S_BVD` on center `ch45` and outer `ch0`, plus an 89-channel phase-staggered aggregate switching current model on the shared 12 V PDN).

| Co-Simulation Gate / Metric | Measured Result | Engineering Interpretation |
| :--- | :--- | :--- |
| **Shoot-Through & Dead-Time Audit** | **0 violations** across **43,680,000** ch-cycles (`min_dt = 4,170 ns`) | Hard 40 ns RTL guard band preserved across all steering & live modulation edges |
| **Center Element (`ch45`, Hann `1.0`) Drive** | **9.642 Vrms**, **115.69 mW** electrical power | Safely inside `MA40S4S` 10 Vrms continuous SOA (`i_mot_rms = 9.228 mA` / 85.2 mW real acoustic) |
| **3-Level SHE-PWM $H_3$ Suppression** | **-71.94 dBc** at 120 kHz (in `ngspice-42`) | Exceeds theoretical -66.3 dBc voltage null due to BVD off-resonance impedance roll-off |
| **91-Channel Shared 12 V PDN Droop** | **-16.5 mV** peak transient (0.14% of 12 V rail) | Validates Board A bulk (470 µF low-ESR) + local 100 nF MLCC decoupling budget |
| **Clock-Stopped Async Kill (`t = 4.300 ms`)** | 0/91 channels active; **120.0 ns** TC4427 shutoff (~131.7 ns w/ P&R); **201.3 µs** BVD decay | Proves fail-safe electrical shutoff with `clk` frozen; acoustic tail bounded strictly by piezo $Q_m$ |
| **Analog-Physics Discovery (End-to-End THD)** | **9.29%** acoustic THD at aggressive $m = 0.80$ | `MA40S4S`'s 3.58 kHz BVD passband attenuates 2–4 kHz $\sqrt{\cdot}$ pre-distortion harmonics *before* air squaring; mitigated via 3-tap inverse-BVD pre-EQ on ESP32-S3 or $m = 0.50$ (<3% THD) |

---

## 5. Stages 04–05 — Tier 3 Closed-Loop Bio-AFE, Q15 DSP & Capstone Seal

`04_tier3_closed_loop_afe/` verified the complete afferent loop from dual differential thyroid/sternum piezo transducers through `ngspice-42` (under a worst-case 1% resistor-mismatch corner) into bit-exact 48 kHz Q15 fixed-point ESP32-S3 DSP (333.3 µs deterministic round-trip latency budget).

* **Differential Piezo AFE (`ngspice-42`, 1% Mismatch):** 1 MΩ bias + ESD clamp $\rightarrow$ dual `OPA2172` unity buffers $\rightarrow$ 0.1% matched 10 kΩ / 100 kΩ difference amplifier $\rightarrow$ 3.8 kHz 2nd-order Sallen-Key Butterworth LPF $\rightarrow$ `PCM1808PWR` 24-bit I2S ADC.
  * **Passband Gain (1 kHz):** **19.97 dB**
  * **Speech-Band CMRR (150–3500 Hz):** **54.73 dB min** (beats > 28 dB spec by +26.73 dB)
  * **40 kHz Ultrasonic Carrier Rejection:** **40.79 dB DM** / **95.52 dB CM**
* **4-Sample (83.3 µs) Look-Ahead Collar-Impact Clamper:** Eliminates the 20–40 µs leading-edge transient leakage of zero-delay limiters, achieving **93.98 dB** attenuation below 0 dBFS (spec > 85 dB) strictly within the 333.3 µs loop latency budget.
* **Closed-Loop Larsen Feedback Stability ($\tau = 333.3\ \mu\text{s}$):** Uncompensated open-loop peak +20.0 dB (UNSTABLE) $\rightarrow$ compensated peak **-14.79 dB to -16.09 dB**, yielding **+14.79 dB to +16.09 dB Gain Margin** (UNCONDITIONALLY STABLE).
* **Pre-Whitened Q15 16-Tap NLMS Convergence Audit:** Initial `env_det > 0.35` thresholding falsely tripped the 10 ms impact-freeze gate during normal sidetone startup (0.40 peak), limiting unpatched ERLE to 7.45–8.75 dB (-6.58 dB $\rightarrow$ +0.87/+2.17 dB sub-vocal SNR). Raising the detector threshold to `0.95` (safely above speech/sidetone and $47\times$ below collar strikes) resolves premature weight freezing while preserving the 93.98 dB impact clamp.
* **Stage 05 Capstone Seal (`05_portfolio_dossier/`):** Compiled `PHONIC_AEGIS_V5_2_CAPSTONE_DOSSIER.md`, three multi-panel verification figures (`tier1_pareto_and_physics.png`, `tier2_rtl_spice_cosim.png`, `tier3_closed_loop_afe.png`), and verified **32/32** hashes in `SHA256_MANIFEST.txt` (`ALL_32_SHA256_OK`).

---

## 6. Stage 06 — Production 4-Layer KiCad 9.0 Hardware Package (`v5.2-hex37-fab-freeze`)

`06_kicad_hex37_hardware/` implements the wearable Pareto knee as a **90.0 mm circular two-board 4-layer FR-4 sandwich** (1.60 mm thickness, Sig / GND / PWR / Sig, 0.127 mm min trace/space, 0.25/0.50 mm min via, 4× M2.5 standoffs at ±27.9 mm), keeping `v4.1` untouched.

### 6.1 Two-Board Mechanical & Electrical Partitioning

| Board | Dimensions & Layers | Components | Core Subsystems |
| :--- | :--- | :--- | :--- |
| **Board A (`hex37_emitter`)** | 90.0 mm circular, 4-layer (Sig/GND/+12V/Sig) | **217** (178 SMT + 39 THT/plug-in) | **Top:** 37× `MA40S4S` on programmatic 10.200 mm hex grid (71.4 mm active aperture, 0.0000 mm error). **Bottom:** 37× `TC4427AEOA713` (SOIC-8, `C20551`), 37× 100 nF MLCCs, 100 Ω damping, 74× 10 kΩ pull-downs, 470 µF (`C100`, 8×10.5 mm) + 10× 10 µF 12 V PDN bank. |
| **Board B (`hex37_carrier`)** | 90.0 mm circular, 4-layer (Sig/GND/PWR/Sig) | **73** (68 SMT + 5 plug-in) | Colorlight i9 v7.2 (200P DDR2 SODIMM), `ESP32-S3-WROOM-1`, `BME680` (LGA-8 @ `0x76`), Tier-3 piezo AFE (2× `OPA2172` `U6`/`U7` + `PCM1808PWR` `U8`), discrete hardware safety latch (`SN74LVC1G04`/`08`, `TPS3808G01`), dual-source 12 V power (`CH221K` USB-C PD / 3S Li-Ion OR-ing, `TPS54302DDCR` buck, `AMS1117-3.3` + `AP2112K-3.3` analog LDO). |
| **Mezzanine (`J1`, `J2`)** | 2× 50-pin 1.27 mm coaxial headers (84.76..115.24 mm) | 100 pins | 74 PWM (`pwm_p`/`n[36:0]`) + 16 interleaved GND return (~1:4.6 ratio) + 10 +12 V power pins (>5 A rating for 0.48 A nominal load). |

### 6.2 Gate 1–7 Hardware Release Audit

| Gate | Deliverable | Measured Audit Result | Status |
| :--- | :--- | :--- | :---: |
| **Gate 1** | Spec, Hex-37 Geometry & Colorlight i9 `.lpf` | 37 ch @ 10.200 mm, 86 SOM pins locked, 0 collisions | **PASS** |
| **Gate 2** | Native KiCad 9.0 Project Libraries (`PA_HEX37`) | 10 custom symbols, 16 verified footprints | **PASS** |
| **Gate 3** | Hierarchical Schematics + Native `kicad-cli` ERC | 217 + 73 = 290 parts, **0 ERC violations** | **PASS** |
| **Gate 4** | Routed 4-Layer PCBs + Strict Native `kicad-cli` DRC | 499 (A) + 229 (B) ratsnests routed, 0 unconnected, **0 DRC violations**, 0.0000 mm acoustic error | **PASS** |
| **Gate 5** | Production JLCPCB BOM, CPL & Cost Audit | 290/290 MPNs mapped (0 blank LCSC), audited 1-unit landed total **$225.48 (₹19,166)** | **PASS** |
| **Gate 6** | LFE5U-45F Bitstream & 4-Way Physical Continuity | **102.47 MHz** PASS (268,067 B), 11/11 ctrl/SPI/safety nets + **74/74** full PWM chains (0 mismatches) | **PASS** |
| **Gate 7** | Routed Gerber/Excellon/SVG + Bring-Up + SHA-256 Seal | `HEX37_STAGED_BRINGUP.md` (6 stages) + **24/24 files sealed** (`HEX37_HARDWARE_SHA256.txt`) | **PASS** |

---

## 7. Stage 07 — Physics-Grounded 3D Digital Twin & Nonlinear Acoustic Validation (`v5.2-hex37-digital-twin-v1`)

`07_hex37_digital_twin_video/` enforced a strict causal chain—with zero Hex-91 figure substitution—coupling real KiCad 9.0 `.glb` hardware geometry directly to `ngspice-42` diaphragm velocities, 3D nonlinear k-Wave Westervelt and Rayleigh–Sommerfeld/Monte Carlo fields, and Blender 5.3.1 Cycles OptiX raytracing (32 spp, RTX 3050 6 GB).

### 7.1 Verified Digital-Twin Physics & Mechanical Proof

* **CAD & Mechanical Stack Registration (`01_cad_export/`):** Extracted `hex37_emitter.glb` (26.42 MB) and `hex37_carrier.glb` (14.72 MB) preserving embedded VRML 2.0 `.wrl` models (`MA40S4S`, `ESP32-S3-WROOM-1`, Colorlight i9). Audited capsule pitch = **10.1999–10.2000 mm**, GLB-to-KiCad registration max error = **0.0326 mm**, and inter-board stack gap locked at **14.500 mm** yielding **2.33 mm** direct-XY clearance over `C100` (10.5 mm A-bottom over 1.6 mm B-top).
* **SPICE Drive & Dynamic-Braking Kill (`02_spice_drive/hex37_drive_and_kill.cir`):** `v_btl_rms = 9.663 V` (uniform grid), `i_mot_rms = 8.990 mA` (80.82 mW/ch acoustic + 32.97 mW/ch switching = 113.78 mW/ch; 1.05% NRMSE vs. BVD ODE). Asynchronous mid-pulse `hw_safe_n` trip at **354.0 µs** turns ON both TC4427 low-side switches ($2 \times 7\ \Omega = 14\ \Omega$ dynamic brake to GND), yielding **-21.69 dB** motional ring-down across +200..250 µs.
* **Three Time-Stamped Physics Regimes (`03_acoustic_fields/`):**
  * **Regime A — Wavefront Birth (16,667× slow-mo, k-Wave 3D Westervelt 96×96×160, `dx = 1.50 mm`, $B/A = 0.4$, $f_{\text{Nyq}} = 114.6\text{ kHz}$):** Resolved nonlinear second harmonic at $2f_0 = 80\text{ kHz}$ measured **-16.80 dBc** at $z = 60\text{ mm}$, matching weak-shock Fubini theory ($P_2/P_1 \approx \sigma/2 \approx 0.145 \rightarrow -16.8\text{ dBc}$ at 146.7 dB SPL). Spatial Nyquist boundary ($3f_0 = 120\text{ kHz} > 114.6\text{ kHz}$) is explicitly documented.
  * **Regime B — Macro Steering & Tolerance (1× real-time, -15° $\rightarrow$ +15°, exact unquantized KiCad coords):** Confirmed grating-lobe-free steering (+14.62° Fraunhofer peak at $r = 0.60\text{ m}$) alongside a Murata part-to-part Monte Carlo pass (`MC_seed42`: $\pm 3\text{ dB}$ SPL / $\pm 10^\circ$ phase).
  * **Regime C — Async Kill Collapse (16,667× slow-mo, k-Wave driven by SPICE kill tail):** Expanding $c_0$ kill front detaches visibly at 354.0 µs, measuring **-15.26 dB** acoustic decay at $z = 30\text{ mm}$ (+139..204 µs post-arrival vs. -16.5 dB analytical free BVD decay).

### 7.2 Sealed Media Deliverables (`SHA256_MANIFEST_DIGITAL_TWIN.txt`, 8/8 Verified)

| Deliverable (`07_hex37_digital_twin_video/`) | Format & Stream Specs (`ffprobe`) | Size | SHA-256 Prefix |
| :--- | :--- | :---: | :--- |
| `05_final_video/phonic_aegis_hex37_DIGITAL_TWIN_1080p30.mp4` | 1920×1080, H.264 (`yuv420p`), 30.00 fps, 900 frames (30.00 s) | 10.18 MB | `e1f795ea7ca9...` |
| `05_final_video/phonic_aegis_hex37_MASTER_validation_1080p60.mp4` | 1920×1080, H.264 (`yuv420p`), 60.00 fps, 1,231 frames (20.52 s) | 8.10 MB | `2500a2704a17...` |
| `04_blender_assets/hex37_stack_master.blend` | Blender 5.3.1 Master Scene (572 unique OptiX frames, 14.500 mm stack) | 16 MB | `4a73c1607ab2...` |

---

## 8. Stage 08 — Board B ESP32-S3 Host Firmware & Verilator Co-Sim (`v5.2-hex37-fw-cosim-v1`)

`08_esp32_firmware/` (sealed at commit `421a20e`, 19 files, 1,402 lines) implements the production ESP-IDF v5.x FreeRTOS application for Board B with clean separation between hardware-agnostic strict-C11 core logic (`components/phonic_aegis_core/src/pa_core.c`) and ESP32-S3 peripheral drivers (`main/main.c`, `main/pa_bme680.c`).

### 8.1 Firmware Architecture & Pin-Locked Board B Interfaces

* **Pin Contract (`pa_board_b_pins.h`):** SPI2 Mode-0 (`IO10`/`11`/`12`/`13`), FPGA Safety/Telemetry GPIOs (`IO4`/`5`/`6`/`7`: `RST_N`, `ARMED`, `BUSY`, `HW_SAFE_N`), BME680 I2C @ `0x76` (`IO8`/`9`), and PCM1808PWR I2S RX @ 48 kHz mono `VINL` (`IO15`/`16`/`17`).
* **Hardware-Exact LUT Generation (`scripts/gen_firmware_luts.py`):** Auto-generates `pa_hex37_geom.h` (37 exact coordinates + `hann_q10` weights from `hex37_geometry.csv`) and `pa_berktay_lut.h`, enforcing `MODE_USER` masking (`user_mask = 0x1FFFFFFFFF`) so unused RTL channels `37..90` remain hard-muted.
* **Real-Time FreeRTOS Tasks & CLI:** `env_task` (5 s BME680 polling, triggers phase recomputation when $|\Delta c| \ge 0.25\text{ m/s}$), `afe_task` (streams 24-bit I2S PCM1808 blocks through `pa_afe_vad_process_block()` to update FPGA duty over an `s_spi_mtx`-protected SPI bus), and an interactive USB-Serial/JTAG bring-up CLI (`status`, `init`, `arm`, `estop`, `steer`, `duty`, `afe on/off`, `sweep`).

### 8.2 Bit-Exact C-to-Verilog Co-Simulation Gates (`sim_cosim/run_cosim.sh`)

Compiling the exact production `pa_core.c` directly against the locked `01_rtl_fpga_locked/` Verilog in Verilator passed **7/7 gates (`COSIM_ALL_PASS`)** across **139,432 core cycles** (0 shoot-through events, 0 toggles on unused channels `37..90`; 18/18 hashes verified in `SHA256_MANIFEST_FIRMWARE.txt`):

| Co-Sim Gate | Verified Hardware-Firmware Behavior | Status |
| :--- | :--- | :---: |
| **[C1] Safe Boot** | `STATUS = 0x00000034` (`armed = 0`, `hw_safe = 1`, `kill = 0`) | **PASS** |
| **[C2] `MODE_USER` Masking** | 37/37 zero-DC active (`ch18 = 833/833`, `ch0 = 208/208`), `ch37..90 = 0` | **PASS** |
| **[C3] +15.0° Steering Match** | `c = 344.01 m/s`, `ch36_delay = 2302` ticks, hardware edge error = **1 tick** (0.144°) | **PASS** |
| **[C4] BME680 $c(T, RH)$ Tracking** | 344.01 $\rightarrow$ 354.55 m/s dynamically shifts `ch36_delay` 2302 $\rightarrow$ 2234 ticks | **PASS** |
| **[C5] Piezo AFE VAD $\rightarrow$ PWAM** | Live VAD envelope updates Berktay-PWAM `duty = 425`, verified on `ch18` (425/425 ticks) | **PASS** |
| **[C6] Async `EN_GATE` Kill** | Zero-cycle combinational mute, blocked re-arm while faulted, latched cause & clean recovery | **PASS** |
| **[C7] Software `SW_ESTOP`** | Latched software kill, muted outputs, and clean re-initialization recovery | **PASS** |

---

## 9. Hard Physics Boundaries, Pre-Fab ECOs & Bench Falsification Ledger

A rigorous engineering dossier separates what is **mathematically/tool-proven**, what is **bounded by physical law**, and what **must be falsified on a physical bench**.

### 9.1 Non-Negotiable Physical Ceilings Respected by This Architecture

1. **No Broadband `<1 kHz` ANC via `40 kHz` Ultrasound:** Synthesizing 80 dB SPL at 100 Hz via Berktay nonlinearity demands ~351 W of collimated acoustic power (~161 dB SPL carrier, past shock saturation), and a resonant 40 kHz piezo's mechanical group delay ($\tau_g = Q_m / (\pi f_c)$) violates the $\le \pm 18.2^\circ$ phase budget required for -10 dB cancellation. Ultrasound is strictly scoped to directional speech projection, localized privacy masking, and linear DoA; low-frequency ANC belongs on an electrodynamic actuator.
2. **Westervelt End-Fire Directivity Bound:** At 40 kHz in 50% RH air ($\alpha_1 \approx 0.15\text{ Np/m}$), pure Berktay end-fire directivity obeys $|D_W(\theta)|^{-2} = 1 + [k_a(1 - \cos\theta)/(2\alpha_1)]^2$, capping 1 kHz rolloff at ~7.3 dB @ 15° and **~18.3 dB @ 30°** (~24.3 dB @ 30° at 2 kHz). Acoustic privacy zones are therefore specified at 30° off-axis.
3. **Near-Field Ultrasonic Exposure & Weak-Shock Ceiling:** Because a dense 37–91 element array can exceed 130–145 dB SPL inside 0.35 m (above conservative 105–115 dB prolonged exposure limits and pet-comfort thresholds), the clock-independent `hw_safe_n` kill path and proximity interlock are mandatory safety barriers.
4. **Wide-Angle Diagonal Grating Lobes:** At 10.2 mm pitch ($1.19\lambda$), hexagonal spacing and piston element attenuation preserve -27.9 dB PSL across $\pm 15^\circ$, while steering $\ge 25^\circ\text{–}30^\circ$ introduces finite diagonal grating lobes.

### 9.2 Pre-Fabrication Engineering Change Orders & Release Actions (Before JLCPCB Order)

* **ECO-1 — Board B `v5.2.1` `PCM1808PWR` `SCKI` Routing (`U8` Pin 6):** Route `SCKI` off `I2S_BCK` (`IO15`) to a dedicated ESP32-S3 MCLK GPIO (256×fs = 12.288 MHz @ 48 kHz) so Stage 5 AFE bring-up requires no board-level jumper wire.
* **ECO-2 — Mechanical Stackup Lock (`C100`):** Order 14.5 mm M2.5 hex brass standoffs (Option A, 2.33 mm clearance verified in Stage 07) or swap `C100` (8×10.5 mm) to a low-profile polymer capacitor if targeting 10.0 mm standoffs (Option B).
* **Action-3 — JLCPCB 3D PCBA Rotation Audit & Git Tree Hygiene:** Visually inspect Pin-1 / cathode orientation in JLCPCB's 3D viewer for the 16 polarized/IC footprints (`TC4427AEOA713`, `C100`, `ESP32-S3-WROOM-1`, `BME680`, `PCM1808PWR`, `OPA2172`, `CH221K`, `TPS54302DDCR`, `TPS3808G01`, `AMS1117-3.3`, `AP2112K-3.3`, `SN74LVC1G04`/`08`, `SS34`, `SMBJ15A`, `TYPE-C-31-M-12`, `JST_GH_4P`), and reset the 8 Stage-07-touched KiCad metadata files (`git checkout -- 06_kicad_hex37_hardware/`).
* **Action-4 — ESP32-S3 Binary Compilation Gate:** Run `idf.py set-target esp32s3 && idf.py build` inside ESP-IDF v5.x to produce flashable `.bin` artifacts prior to board arrival.

### 9.3 Physical Bench Falsification Checklist (Tier-3 Real-World Validation)

The following quantities remain **model-bounded** until measured on populated Board A + Board B hardware following `06_kicad_hex37_hardware/07_bringup_and_seal/HEX37_STAGED_BRINGUP.md`:

* Actual `MA40S4S` batch $R_m / Q_m / C_0$ dispersion and continuous-wave thermal rise across 37 elements;
* Real weak-shock-saturated carrier/audio SPL and subjective speech intelligibility (STOI/PESQ) at 1–2 m with the 3-tap inverse-BVD pre-equalizer;
* Real neck/collar mechanical coupling transfer function and bone-conduction sidetone ERLE under live wearer speech;
* Real oscilloscope verification of `hw_safe_n` pad-to-pad shutoff skew and `armed_q.LSR` clearing reliability under Board B's $\ge 50\text{ ns}$ fault pulse stretcher.

---

## 10. Cryptographic Provenance & Reproducibility Index

Every quantitative claim in this dossier is reproducible via deterministic CLI scripts and anchored by four independent SHA-256 manifests archived under `phonic_aegis_pyramid_v5_2/` (alongside the project research log in [PHONIC](https://notebook.google.com/notebook/2de603f8-dfa7-4011-8ea1-54378b4df9aa)):

| Manifest Path | Sealed Scope | File Count | Verification Command |
| :--- | :--- | :---: | :--- |
| `05_portfolio_dossier/SHA256_MANIFEST.txt` | Stages 01–05 (RTL, Tier 1–3 scripts, SPICE, JSON, figures, capstone MD) | **32** | `(cd "$PYR" && sha256sum -c 05_portfolio_dossier/SHA256_MANIFEST.txt)` |
| `06_kicad_hex37_hardware/07_bringup_and_seal/HEX37_HARDWARE_SHA256.txt` | Stage 06 (Schematics, 4-layer PCBs, `.lpf`, BOM/CPL, `.bit`, routed Gerbers) | **24** | `(cd "$PYR" && sha256sum -c 06_kicad_hex37_hardware/07_bringup_and_seal/HEX37_HARDWARE_SHA256.txt)` |
| `07_hex37_digital_twin_video/SHA256_MANIFEST_DIGITAL_TWIN.txt` | Stage 07 (`.glb`, `hex37_coords.json`, SPICE trace, k-Wave/RS `.npz`, `.blend`, MP4s) | **8** | `(cd "$PYR/07_hex37_digital_twin_video" && sha256sum -c SHA256_MANIFEST_DIGITAL_TWIN.txt)` |
| `08_esp32_firmware/SHA256_MANIFEST_FIRMWARE.txt` | Stage 08 (ESP-IDF app, `pa_core.c`, LUTs, BME680, Verilator co-sim + report) | **18** | `(cd "$PYR/08_esp32_firmware" && sha256sum -c SHA256_MANIFEST_FIRMWARE.txt)` |
