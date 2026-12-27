# PHONIC AEGIS — MASTER CAPSTONE MANIFEST & LINEAGE (v1 -> v5.2)

> **Purpose:** Single source of truth so the entire project, physics rationale,
> hardware trade-offs, and 3-tier computational proof can be reconstructed from
> scratch in any future session without prior chat history.

## 1. Core Identity (What Makes Phonic Aegis One-of-a-Kind)
A deterministic, bidirectional private acoustic-tactile interface:
- **Efferent (TX):** Steerable 40 kHz parametric ultrasonic spotlight using
  3-level BTL drive, Hann apodization, closed-form Berktay-PWAM pre-distortion,
  and hardware-enforced async safety kill (`hw_safe_n`).
- **Afferent (RX):** Differential thyroid/sternum 15 mm piezo sub-vocal capture
  (`>28 dB` CMRR), bone-conduction sidetone cancellation, `>85 dB` impulse
  clamping, and `BME680` thermo-hygrometric speed-of-sound $c(T,RH)$ tracking
  inside a `333.3 us` bare-metal Q15 SIMD loop.

## 2. Evolutionary Lineage (Do Not Confuse Tracks)
1. **Phonic Shadow v1 (`MHABP-2026-X8`):** Classic ESP32, 16 LEDC channels,
   64x `TCT40-16T`, 8x `TC4427`, `TIP120` analog rail modulator.
2. **Phonic Shadow v2.0:** Classic ESP32 dual-core RTOS, Software-Defined PWAM
   (removed `TIP120`), target BOM `< INR 3,500`.
3. **Phonic Aegis v4.1 (Completed KiCad 9.0 PCB — Baseline):**
   ESP32-S3 + 8-ch Sparse Golomb (32x `TCT40-16T`, 4/ch) + 4x `TC4427EPA` +
   `1.65 mH` toroids (48 Vrms step-up) + `BME680` + thyroid/sternum piezo AFE.
   - *Verified Strength:* Afferent piezo AFE, `333.3 us` Q15 DSP, 0-DRC KiCad PCB.
   - *First-Principles Failures (Why v5.2 Exists):*
     (a) 48 Vrms continuous overstresses `TCT40-16T` thermal/depolarization SOA;
     (b) High-Q LC tank + ceramic Q_m chokes speech modulation bandwidth;
     (c) `16.5 mm` pitch (`1.92 lambda`) & 4-element sub-arrays lock in grating lobes
         at `+/-31 deg`; Sparse Golomb thinning loses 2x dB in quadratic Berktay audio.
4. **Phonic Aegis Rev 5.1 v4 (`D-Hex91` — Locked FPGA Core):**
   Lattice `LFE5U-45F-6BG381C`, 91 independent channels (`182` PWM pins),
   40 kHz (`2500` ticks @ `100 MHz`, `0.144 deg/LSB`), Hann ROM, `40 ns` dead-time,
   `hw_safe_n` async kill (`11.714 ns` fabric).
   - *Timing Closed:* `105.31 MHz` (`+0.50 ns` slack @ `100 MHz`).
   - *Locked Core SHA-256:* `5365f219136e036e94fe1060b5c080a3e5db91741e91d99731553a6fa7325f2b`
   - *Locked Bitstream SHA-256:* `af06e5ee...911e8e` (exact full hash in `LOCKED_SHA256SUMS.txt`).
   - *Safety Rules:* External pull-downs required on all H-bridge gate-driver inputs
     (LPF sets no `PULLMODE` on 182 PWM pads); external fault latch must stretch
     fault pulses to `>= 20-30 ns` (`>= 2-3` clocks) to prevent narrow-glitch skew
     between channel LSRs and `armed_q`.
5. **Phonic Aegis v5.2 (Pareto-Optimal Split-Brain Convergence — Target):**
   Combines v4.1's ESP32-S3 AFE/DSP brain with Rev 5.1's locked ECP5 FPGA engine:
   - **Transducer Upgrade:** `10 mm Murata MA40S4S` (`10.2 mm` pitch = `1.19 lambda`,
     pushes 1st grating lobe to `+/-57 deg` outside `+/-40 deg` element beamwidth).
   - **Driver Upgrade:** Direct wideband `12 V` 3-level BTL via `1x TC4427` per ch
     (`V1_rms = 9.36 Vrms` at `D = 833/1250`, matching `MA40S4S` `10 Vrms` rated SOA;
     3-level BTL halves capacitive switching loss to `2*C0*Vdd^2*fc = 29.4 mW/ch`;
     total `~117 mW/ch`).
   - **Exact Linearization:** ESP32-S3 streams 11-bit `gduty` at `40 kSPS` via
     `D(t) = (2/pi)*arcsin(sqrt((1 + m*x(t))/2))`, cancelling both 3-level PWM
     `sin(pi*D/2)` nonlinearity and Berktay `E^2(t)` quadratic distortion.
   - **Two Pareto Knee Builds (Same Codebase/RTL):**
     - `v5.2-Hex37` (G5 Prototype Knee): `71.4 mm` dia, `~5.3 W`, plug-in ECP5 SOM
       (zero BGA soldering), 37x `TC4427` + 37x `MA40S4S`.
     - `v5.2-Hex91` (G6 Flagship Proof): `112.2 mm` dia, `~12.1 W`, `+15.6 dB`
       Berktay audible gain over Hex-37, uses locked `af06e5ee` RTL verbatim.

## 3. Three-Tier Computational Proof Plan
- **Tier 1 (`02_tier1_pareto_physics/`):** 36-genome Pareto optimization, 2D/3D
  Bessel acoustic directivity, ISO 9613-1 absorption, BVD SOA, quantized 11-bit
  FPGA Berktay-PWAM THD/IMD proof.
- **Tier 2 (`03_tier2_cosim_rtl_spice/`):** Real audio -> C++ Q15 LUT -> Verilator
  `phonic_aegis_hex91_spi_top.sv` -> `ngspice` (`TC4427` + BVD piezo + PDN droop +
  `hw_safe_n` async kill transient).
- **Tier 3 (`04_tier3_closed_loop_afe/`):** Near-field leakage + sub-vocal model ->
  differential piezo AFE (`>28 dB` CMRR) -> Q15 sidetone canceller & `>85 dB` clamp
  -> closed-loop stability proof (`333.3 us` latency).
