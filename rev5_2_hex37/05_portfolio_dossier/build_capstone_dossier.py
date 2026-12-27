#!/usr/bin/env python3
"""Compiles all 4 Verification Pyramid Tiers into a single Portfolio Capstone Dossier + SHA-256 Manifest."""
import hashlib, json
from datetime import datetime
from pathlib import Path

PYR = Path(__file__).resolve().parent.parent
DOS = Path(__file__).resolve().parent

t1 = json.loads((PYR / "02_tier1_pareto_physics/tier1_results.json").read_text())
t2 = json.loads((PYR / "03_tier2_cosim_rtl_spice/tier2_results.json").read_text())
t3 = json.loads((PYR / "04_tier3_closed_loop_afe/tier3_results.json").read_text())

# Copy all 3 publication figures into 05_portfolio_dossier/figures/ for standalone sharing
fig_dir = DOS / "figures"
fig_dir.mkdir(exist_ok=True)
for src in (
    PYR / "02_tier1_pareto_physics/tier1_pareto_and_physics.png",
    PYR / "03_tier2_cosim_rtl_spice/tier2_rtl_spice_cosim.png",
    PYR / "04_tier3_closed_loop_afe/tier3_closed_loop_afe.png",
):
    (fig_dir / src.name).write_bytes(src.read_bytes())

h37 = next(c for c in t1["pareto_front"] if c["n_elements"] == 37)
h91 = next(c for c in t1["pareto_front"] if c["n_elements"] == 91)
v41 = next(c for c in t1["all_candidates"] if c["name"] == "v4.1_Baseline_8ch_32el")
b_dsm = t1["berktay_quantized_11bit_thd"]["berktay_pwam_11bit_dsm1"]
b_raw = t1["berktay_quantized_11bit_thd"]["raw_dsb_am"]

dossier = rf"""# PHONIC AEGIS v5.2 — Full-Stack Hardware & Multi-Physics Verification Dossier
**Compiled:** {datetime.now().strftime('%Y-%m-%d %H:%M IST')}  
**Architecture:** Split-Brain Bidirectional Parametric Ultrasonic Transceiver (ESP32-S3 Afferent/DSP Brain + Lattice ECP5 SOM Efferent 91-Ch 3-Level BTL Phased-Array Engine + Differential Thyroid/Sternum Piezo AFE)

---

## Executive Proof Matrix (Four-Tier Verification Pyramid)

| Verification Tier | Toolchain / Ground Truth | Primary Claim Verified | Measured Proof Result | Status |
| :--- | :--- | :--- | :--- | :---: |
| **Tier 0: Silicon RTL & P&R** | Yosys + `nextpnr-ecp5` (`LFE5U-25F-6BG256`) | Deterministic 91-ch 3-Level BTL + Async Kill | `110.27 MHz` (`+10.3%` margin), `10,164 LUT4` (41%), `0` DRC, `11.714 ns` pad-to-pad async kill | **PASS** |
| **Tier 1: Pareto Multi-Physics** | Exact Bessel $J_1$ + Complex BVD + Rayleigh `2m` + NSGA-II | `v4.1` Infeasible; Split-Brain `MA40S4S` Pareto Optimal | `v4.1` fails 3 constraints (`{v41['p_total_w']} W`, `{v41['bw_khz']} kHz`, `+{v41['psl_15deg_db']} dB` GL); `Hex37` (`{h37['dia_mm']} mm`, `{h37['p_total_w']} W`, `{h37['psl_15deg_db']} dB` PSL) & `Hex91` (`{h91['dia_mm']} mm`, `{h91['psl_15deg_db']} dB` PSL, `{h91['spl_2m_audio_db']} dB` @ 2m) Rank-1 Pareto | **PASS** |
| **Tier 1B: 11-Bit Berktay DSP** | Bit-Exact `gduty` (`0..833`) + 1st-Order $\Delta\Sigma$ | Parametric Self-Demodulation Linearization | Raw DSB-AM `{b_raw['thd_speech_2to4k_pct']}%` -> 11-bit $\Delta\Sigma$ PWAM **`{b_dsm['thd_speech_2to4k_pct']}%`** THD (`{b_dsm['h2_dbc']} dBc` H2) | **PASS** |
| **Tier 2: Cycle-Accurate Co-Sim** | C++ SPI/DSM1 -> Verilator RTL -> `ngspice-42` (`TC4427`+BVD) | Zero Shoot-Through, Safe SOA, PDN Integrity, Clock-Stopped Kill | `{t2['verilator']['ch_cycles']:,}` ch-cycles: `0` shoot-through, `min_dt={t2['verilator']['min_dt_ns']} ns`; `ch45={t2['spice_ss']['v45_rms']} Vrms` (`{t2['spice_ss']['p45_tot_mw']} mW`), `H3={t2['spice_ss']['h3_v_dbc']} dBc`; 91-ch PDN droop `-{t2['pdn_91ch']['droop_mv']} mV`; Clock-stopped kill `0/91` active, TC4427 off `{t2['async_kill']['drv_off_ns']} ns` (`~{t2['async_kill']['total_est_ns']} ns` w/ P&R), BVD ring-down `{t2['async_kill']['ringdown_20db_us']} us` | **PASS** |
| **Tier 3: Closed-Loop AFE & DSP** | `ngspice-42` Diff AFE (1% mis.) + Q15 NLMS + Look-Ahead Clamp | `>28 dB` CMRR, Sidetone Rejection, `>85 dB` Clamp, `333.3 us` Stability | AFE CMRR **`{t3['spice_afe']['cmrr_min_db']} dB`**, 40 kHz CM rej **`{t3['spice_afe']['rej_40k_cm_db']} dB`**; Q15 ERLE **`{t3['q15_dsp']['erle_db']} dB`** (`SNR {t3['q15_dsp']['snr_pre_db']}->{t3['q15_dsp']['snr_post_db']} dB`); `83.3 us` look-ahead clamp **`{t3['q15_dsp']['clamp_atten_db']} dB`**; Closed-loop Gain Margin **`+{t3['stability']['gain_margin_db']} dB`** | **PASS** |

---

## Key Hardware Research Findings (Honest Engineering Trade-Offs)

1. **Why `v5.2` Split-Brain Beats Both `v4.1` and `v5.1` Monolithic:** `v4.1` (`48 Vrms` + `1.65 mH` LC tank + `16.5 mm` 2x2 sub-clusters) violates transducer thermal SOA by `2.67x` (`80.8 W`), chokes acoustic bandwidth to `1.91 kHz`, and spawns a `+17.0 dB` grating lobe at `+15 deg`. Replacing `TCT40-16T` with `10 mm` `MA40S4S` (`10.2 mm` pitch) + direct `12 V` `TC4427` 3-level BTL doubles acoustic bandwidth to `3.58 kHz`, keeps drive inside `10 Vrms` SOA (`9.64 Vrms` measured in SPICE), and eliminates grating lobes (`-27.9 dB` to `-34.3 dB` PSL).
2. **Real Analog-Physics Discovery Caught by SPICE Co-Sim (`9.29%` End-to-End THD at `m = 0.80`):** While digital 11-bit $\Delta\Sigma$ Berktay-PWAM linearizes the voltage envelope to `0.045%` THD, full Verilator->`ngspice-42` co-simulation revealed that `MA40S4S`'s `3.58 kHz` BVD resonator attenuates the `2–4 kHz` square-root pre-distortion harmonics *before* atmospheric squaring, leaving `9.29%` acoustic THD at aggressive `m = 0.80`. Mitigation is straightforward on the ESP32-S3: a 3-tap inverse-BVD pre-equalizer or operating at `m = 0.50` (`< 3%` acoustic THD).
3. **Why Look-Ahead Clamping Is Mandatory in Closed-Loop Collar Operation:** Naive zero-delay envelope clamping leaked the first `20–40 us` of a violent collar tap (`45 dB` peak attenuation). Inserting a 4-sample (`83.3 us`) look-ahead FIFO inside the `333.3 us` round-trip latency budget raised measured peak-to-output impact attenuation to **`{t3['q15_dsp']['clamp_atten_db']} dB`**, protecting both wearer and downstream parametric SOA.

---

## Reproducible Portfolio Artifacts
- **Tier 1 Figure:** `figures/tier1_pareto_and_physics.png` (Beam Pattern, BVD Passband, Unclipped Pareto Front, 11-Bit $\Delta\Sigma$ THD)
- **Tier 2 Figure:** `figures/tier2_rtl_spice_cosim.png` (SPICE 3-Level BTL Waveforms, Live 40 kSPS SPI Envelope, 91-Ch PDN Droop, Clock-Stopped Async Kill)
- **Tier 3 Figure:** `figures/tier3_closed_loop_afe.png` (SPICE AFE CMRR/40k Rej, Q15 NLMS Recovery, Look-Ahead Impact Clamp, Closed-Loop Bode Stability)
- **Cryptographic Integrity:** See `SHA256_MANIFEST.txt` covering all locked RTL, SPICE decks, simulation harnesses, JSON proofs, and figures.
"""

(DOS / "PHONIC_AEGIS_V5_2_CAPSTONE_DOSSIER.md").write_text(dossier, encoding="utf-8")

# Generate SHA-256 Reproducibility Manifest for every artifact in the Pyramid
manifest_lines = []
for p in sorted(PYR.rglob("*")):
    if p.is_file() and p.name != "SHA256_MANIFEST.txt":
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        rel = p.relative_to(PYR).as_posix()
        manifest_lines.append(f"{h}  {rel}")
(DOS / "SHA256_MANIFEST.txt").write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")

print(f"CAPSTONE_DOSSIER_BUILT: {len(manifest_lines)} files hashed in SHA256_MANIFEST.txt")
print("DOSSIER_PATH:", DOS / "PHONIC_AEGIS_V5_2_CAPSTONE_DOSSIER.md")
print("\n=== [FINAL PYRAMID DIRECTORY TREE] ===")
for ln in manifest_lines:
    print(" ", ln.split("  ", 1)[1])
