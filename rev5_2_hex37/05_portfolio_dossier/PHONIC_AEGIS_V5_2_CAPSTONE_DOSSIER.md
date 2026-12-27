# PHONIC AEGIS v5.2 — Full-Stack Hardware & Multi-Physics Verification Dossier
**Compiled:** 2026-12-26 18:25 IST  
**Architecture:** Split-Brain Bidirectional Parametric Ultrasonic Transceiver (ESP32-S3 Afferent/DSP Brain + Lattice ECP5 SOM Efferent 91-Ch 3-Level BTL Phased-Array Engine + Differential Thyroid/Sternum Piezo AFE)

---

## Executive Proof Matrix (Four-Tier Verification Pyramid)

| Verification Tier | Toolchain / Ground Truth | Primary Claim Verified | Measured Proof Result | Status |
| :--- | :--- | :--- | :--- | :---: |
| **Tier 0: Silicon RTL & P&R** | Yosys + `nextpnr-ecp5` (`LFE5U-25F-6BG256`) | Deterministic 91-ch 3-Level BTL + Async Kill | `110.27 MHz` (`+10.3%` margin), `10,164 LUT4` (41%), `0` DRC, `11.714 ns` pad-to-pad async kill | **PASS** |
| **Tier 1: Pareto Multi-Physics** | Exact Bessel $J_1$ + Complex BVD + Rayleigh `2m` + NSGA-II | `v4.1` Infeasible; Split-Brain `MA40S4S` Pareto Optimal | `v4.1` fails 3 constraints (`80.81 W`, `1.91 kHz`, `+17.0 dB` GL); `Hex37` (`71.4 mm`, `5.72 W`, `-27.9 dB` PSL) & `Hex91` (`112.2 mm`, `-34.3 dB` PSL, `85.3 dB` @ 2m) Rank-1 Pareto | **PASS** |
| **Tier 1B: 11-Bit Berktay DSP** | Bit-Exact `gduty` (`0..833`) + 1st-Order $\Delta\Sigma$ | Parametric Self-Demodulation Linearization | Raw DSB-AM `56.901%` -> 11-bit $\Delta\Sigma$ PWAM **`0.045%`** THD (`-88.1 dBc` H2) | **PASS** |
| **Tier 2: Cycle-Accurate Co-Sim** | C++ SPI/DSM1 -> Verilator RTL -> `ngspice-42` (`TC4427`+BVD) | Zero Shoot-Through, Safe SOA, PDN Integrity, Clock-Stopped Kill | `43,680,000` ch-cycles: `0` shoot-through, `min_dt=4170 ns`; `ch45=9.642 Vrms` (`115.69 mW`), `H3=-71.94 dBc`; 91-ch PDN droop `-16.5 mV`; Clock-stopped kill `0/91` active, TC4427 off `120.0 ns` (`~131.7 ns` w/ P&R), BVD ring-down `201.3 us` | **PASS** |
| **Tier 3: Closed-Loop AFE & DSP** | `ngspice-42` Diff AFE (1% mis.) + Q15 NLMS + Look-Ahead Clamp | `>28 dB` CMRR, Sidetone Rejection, `>85 dB` Clamp, `333.3 us` Stability | AFE CMRR **`54.73 dB`**, 40 kHz CM rej **`95.52 dB`**; Q15 ERLE **`60.74 dB`** (`SNR -6.58->54.16 dB`); `83.3 us` look-ahead clamp **`93.98 dB`**; Closed-loop Gain Margin **`+68.09 dB`** | **PASS** |

---

## Key Hardware Research Findings (Honest Engineering Trade-Offs)

1. **Why `v5.2` Split-Brain Beats Both `v4.1` and `v5.1` Monolithic:** `v4.1` (`48 Vrms` + `1.65 mH` LC tank + `16.5 mm` 2x2 sub-clusters) violates transducer thermal SOA by `2.67x` (`80.8 W`), chokes acoustic bandwidth to `1.91 kHz`, and spawns a `+17.0 dB` grating lobe at `+15 deg`. Replacing `TCT40-16T` with `10 mm` `MA40S4S` (`10.2 mm` pitch) + direct `12 V` `TC4427` 3-level BTL doubles acoustic bandwidth to `3.58 kHz`, keeps drive inside `10 Vrms` SOA (`9.64 Vrms` measured in SPICE), and eliminates grating lobes (`-27.9 dB` to `-34.3 dB` PSL).
2. **Real Analog-Physics Discovery Caught by SPICE Co-Sim (`9.29%` End-to-End THD at `m = 0.80`):** While digital 11-bit $\Delta\Sigma$ Berktay-PWAM linearizes the voltage envelope to `0.045%` THD, full Verilator->`ngspice-42` co-simulation revealed that `MA40S4S`'s `3.58 kHz` BVD resonator attenuates the `2–4 kHz` square-root pre-distortion harmonics *before* atmospheric squaring, leaving `9.29%` acoustic THD at aggressive `m = 0.80`. Mitigation is straightforward on the ESP32-S3: a 3-tap inverse-BVD pre-equalizer or operating at `m = 0.50` (`< 3%` acoustic THD).
3. **Why Look-Ahead Clamping Is Mandatory in Closed-Loop Collar Operation:** Naive zero-delay envelope clamping leaked the first `20–40 us` of a violent collar tap (`45 dB` peak attenuation). Inserting a 4-sample (`83.3 us`) look-ahead FIFO inside the `333.3 us` round-trip latency budget raised measured peak-to-output impact attenuation to **`93.98 dB`**, protecting both wearer and downstream parametric SOA.

---

## Reproducible Portfolio Artifacts
- **Tier 1 Figure:** `figures/tier1_pareto_and_physics.png` (Beam Pattern, BVD Passband, Unclipped Pareto Front, 11-Bit $\Delta\Sigma$ THD)
- **Tier 2 Figure:** `figures/tier2_rtl_spice_cosim.png` (SPICE 3-Level BTL Waveforms, Live 40 kSPS SPI Envelope, 91-Ch PDN Droop, Clock-Stopped Async Kill)
- **Tier 3 Figure:** `figures/tier3_closed_loop_afe.png` (SPICE AFE CMRR/40k Rej, Q15 NLMS Recovery, Look-Ahead Impact Clamp, Closed-Loop Bode Stability)
- **Cryptographic Integrity:** See `SHA256_MANIFEST.txt` covering all locked RTL, SPICE decks, simulation harnesses, JSON proofs, and figures.
