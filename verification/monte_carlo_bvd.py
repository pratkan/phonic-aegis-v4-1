#!/usr/bin/env python3
"""
Phonic Aegis — 500-Run Monte Carlo Non-Ideal Corner Audit (BVD + Thermal + Array)
Models per-element TCT40-16T dispersion across 32 transducers (8 cols x 4 rows),
8-channel R_DMP/C_BLK tolerances, ambient temperature drift (15-40 C),
ring-down decay margin vs. 400 us blanking, and 3-sigma worst-case SPL / SNR.
"""
import argparse
import cmath
import json
import math
import random
import statistics
from pathlib import Path

# Nominal Physical & Array Constants (Phonic Aegis v4.1)
F_DRV = 40000.0          # Crystal-locked MCPWM drive frequency (Hz)
OMEGA_DRV = 2.0 * math.pi * F_DRV
N_COLS = 8
N_ROWS = 4
PITCH_M = 0.01715        # 17.15 mm TCT40-16T pitch
TARGET_Z_M = 0.250       # 250 mm nominal focal lock
Z_REF_M = 0.100          # 100 mm calibrated acoustic reference
NOM_SPL_100MM = 141.47   # Calibrated axial peak SPL @ Z = 100 mm
NOM_SNR_250MM = 42.2     # Calibrated MCP6002 echo SNR @ Z = 250 mm
BLANKING_US = 400.0      # TX ring-down blanking window (us)

# Nominal TCT40-16T BVD & Driver Stage Parameters (3-sigma tolerances from datasheets)
NOM_FS = 40000.0         # +/- 1000 Hz (3-sigma)
NOM_C0 = 2.4e-9          # 2400 pF +/- 20% (3-sigma)
NOM_CM = 2.6e-10         # 260 pF +/- 15% (3-sigma) -> fp ~ 42.1 kHz
NOM_RM = 600.0           # 600 Ohm +/- 15% (3-sigma) -> loaded BW ~ 1.6 kHz
NOM_RDMP = 82.0          # 82 Ohm +/- 1% (3-sigma)
NOM_CBLK = 1.0e-6        # 1 uF +/- 10% (3-sigma)
NOM_TEMP_C = 20.0        # Nominal 20 C (c = 343.4 m/s)


def speed_of_sound(temp_c: float) -> float:
    return 331.3 + 0.606 * temp_c


def bvd_motional_response(f_s: float, c0: float, cm: float, rm: float, r_dmp: float, c_blk: float):
    """Return (complex motional current per 1V drive, ring-down tau_us)."""
    w_s = 2.0 * math.pi * f_s
    lm = 1.0 / (w_s * w_s * cm)

    z_m = complex(rm, OMEGA_DRV * lm - 1.0 / (OMEGA_DRV * cm))
    z_0 = complex(0.0, -1.0 / (OMEGA_DRV * c0))
    z_x = (z_m * z_0) / (z_m + z_0)
    z_ser = complex(r_dmp, -1.0 / (OMEGA_DRV * c_blk))

    v_transducer = z_x / (z_ser + z_x)
    i_motional = v_transducer / z_m

    # Loaded mechanical-electrical ring-down time constant (driver shorted through R_DMP)
    r_load_eff = r_dmp / (1.0 + (w_s * c0 * r_dmp) ** 2)
    r_total = rm + r_load_eff
    tau_us = (2.0 * lm / r_total) * 1e6
    return i_motional, tau_us


def percentile(sorted_vals: list[float], p: float) -> float:
    idx = (len(sorted_vals) - 1) * p
    lo = int(math.floor(idx))
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = idx - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def run_monte_carlo(runs: int, seed: int) -> dict:
    rng = random.Random(seed)

    # Nominal ideal reference response (all 32 elements identical, T = 20 C)
    i_nom, tau_nom_us = bvd_motional_response(NOM_FS, NOM_C0, NOM_CM, NOM_RM, NOM_RDMP, NOM_CBLK)
    c_nom = speed_of_sound(NOM_TEMP_C)
    k_nom = 2.0 * math.pi * F_DRV / c_nom

    # Precompute 32 element coordinates (centered) and exact nominal column focal phases
    coords = []
    for col in range(N_COLS):
        x = (col - 3.5) * PITCH_M
        for row in range(N_ROWS):
            y = (row - 1.5) * PITCH_M
            r = math.sqrt(x * x + y * y + TARGET_Z_M * TARGET_Z_M)
            coords.append((col, x, y, r))

    # Nominal column focal law at 20 C (8-channel hardware grouping)
    col_r_nom = [math.sqrt(((c - 3.5) * PITCH_M) ** 2 + TARGET_Z_M ** 2) for c in range(N_COLS)]
    nom_field = 0j
    for col, x, y, r in coords:
        phi_tx = k_nom * (col_r_nom[col] - TARGET_Z_M)
        nom_field += i_nom * cmath.exp(1j * (phi_tx - k_nom * r))
    nom_mag = abs(nom_field)

    # Calibrated nominal SPL @ 250 mm (spreading + air absorption from Z_ref = 100 mm)
    alpha_db_m = 1.32  # 40 kHz dry/moderate air absorption (dB/m)
    spl_nom_250 = (
        NOM_SPL_100MM
        - 20.0 * math.log10(TARGET_Z_M / Z_REF_M)
        - alpha_db_m * (TARGET_Z_M - Z_REF_M)
    )

    spl_comp_list = []
    spl_uncomp_list = []
    snr_comp_list = []
    phase_err_rms_list = []
    tau_worst_list = []
    tof_err_uncomp_mm = []
    tof_err_comp_mm = []

    for _ in range(runs):
        # Environmental corner: uniform temperature across 15..40 C
        temp_true = rng.uniform(15.0, 40.0)
        c_true = speed_of_sound(temp_true)
        k_true = 2.0 * math.pi * F_DRV / c_true

        # U_BME1 temperature read with +/- 0.5 C (3-sigma) sensor error
        temp_bme = temp_true + rng.gauss(0.0, 0.5 / 3.0)
        c_bme = speed_of_sound(temp_bme)
        k_bme = 2.0 * math.pi * F_DRV / c_bme

        # Range error from uncompensated vs. U_BME1-compensated speed of sound
        tof_true = 2.0 * TARGET_Z_M / c_true
        z_est_uncomp = 0.5 * c_nom * tof_true
        z_est_comp = 0.5 * c_bme * tof_true
        tof_err_uncomp_mm.append(abs(z_est_uncomp - TARGET_Z_M) * 1000.0)
        tof_err_comp_mm.append(abs(z_est_comp - TARGET_Z_M) * 1000.0)

        # Draw 8 channel driver networks (R_DMP +/-1%, C_BLK +/-10%, 6.25ns MCPWM quantization)
        ch_rdmp = [NOM_RDMP * (1.0 + rng.gauss(0.0, 0.01 / 3.0)) for _ in range(N_COLS)]
        ch_cblk = [NOM_CBLK * (1.0 + rng.gauss(0.0, 0.10 / 3.0)) for _ in range(N_COLS)]

        field_comp = 0j
        field_uncomp = 0j
        elem_phase_errs = []
        run_max_tau = 0.0
        nom_phase = cmath.phase(i_nom)

        for col, x, y, r in coords:
            f_s = NOM_FS + rng.gauss(0.0, 1000.0 / 3.0)
            c0 = NOM_C0 * (1.0 + rng.gauss(0.0, 0.20 / 3.0))
            cm = NOM_CM * (1.0 + rng.gauss(0.0, 0.15 / 3.0))
            rm = NOM_RM * (1.0 + rng.gauss(0.0, 0.15 / 3.0))

            i_el, tau_us = bvd_motional_response(f_s, c0, cm, rm, ch_rdmp[col], ch_cblk[col])
            run_max_tau = max(run_max_tau, tau_us)

            dphi_deg = math.degrees(cmath.phase(i_el) - nom_phase)
            elem_phase_errs.append(dphi_deg)

            # Quantize TX phase to 0.09 deg (160 MHz MCPWM = 4000 ticks/period)
            phi_uncomp = round((k_nom * (col_r_nom[col] - TARGET_Z_M)) / (2 * math.pi) * 4000) * (2 * math.pi / 4000)
            phi_comp = round((k_bme * (col_r_nom[col] - TARGET_Z_M)) / (2 * math.pi) * 4000) * (2 * math.pi / 4000)

            field_uncomp += i_el * cmath.exp(1j * (phi_uncomp - k_true * r))
            field_comp += i_el * cmath.exp(1j * (phi_comp - k_true * r))

        delta_spl_comp = 20.0 * math.log10(max(abs(field_comp) / nom_mag, 1e-9))
        delta_spl_uncomp = 20.0 * math.log10(max(abs(field_uncomp) / nom_mag, 1e-9))

        # AFE gain tolerance (+/- 1% R_FB/R_IN) + receiver BVD sensitivity shift (~half TX dispersion)
        rx_f_s = NOM_FS + rng.gauss(0.0, 1000.0 / 3.0)
        rx_c0 = NOM_C0 * (1.0 + rng.gauss(0.0, 0.20 / 3.0))
        rx_cm = NOM_CM * (1.0 + rng.gauss(0.0, 0.15 / 3.0))
        rx_rm = NOM_RM * (1.0 + rng.gauss(0.0, 0.15 / 3.0))
        i_rx, _ = bvd_motional_response(rx_f_s, rx_c0, rx_cm, rx_rm, 1000.0, NOM_CBLK)
        i_rx_nom, _ = bvd_motional_response(NOM_FS, NOM_C0, NOM_CM, NOM_RM, 1000.0, NOM_CBLK)
        rx_sens_db = 20.0 * math.log10(max(abs(i_rx) / abs(i_rx_nom), 1e-9))

        spl_comp = spl_nom_250 + delta_spl_comp
        spl_uncomp = spl_nom_250 + delta_spl_uncomp
        snr_comp = NOM_SNR_250MM + delta_spl_comp + rx_sens_db

        spl_comp_list.append(spl_comp)
        spl_uncomp_list.append(spl_uncomp)
        snr_comp_list.append(snr_comp)
        phase_err_rms_list.append(math.sqrt(sum(e * e for e in elem_phase_errs) / len(elem_phase_errs)))
        tau_worst_list.append(run_max_tau)

    spl_comp_s = sorted(spl_comp_list)
    spl_uncomp_s = sorted(spl_uncomp_list)
    snr_comp_s = sorted(snr_comp_list)
    tau_s = sorted(tau_worst_list)
    phase_s = sorted(phase_err_rms_list)

    # 3-sigma worst-case bounds (0.135th / 99.865th percentile or mean +/- 3*stdev)
    spl_3sig_low = statistics.mean(spl_comp_s) - 3.0 * statistics.stdev(spl_comp_s)
    snr_3sig_low = statistics.mean(snr_comp_s) - 3.0 * statistics.stdev(snr_comp_s)
    tau_3sig_high = statistics.mean(tau_s) + 3.0 * statistics.stdev(tau_s)
    ringdown_20db_3sig_us = tau_3sig_high * math.log(10.0)
    ringdown_30db_3sig_us = tau_3sig_high * math.log(31.6227766)

    return {
        "runs": runs,
        "seed": seed,
        "tolerances_3sigma": {
            "tct40_fs_hz": "+/- 1000 Hz",
            "tct40_c0_pct": "+/- 20%",
            "tct40_cm_rm_pct": "+/- 15%",
            "r_dmp_pct": "+/- 1%",
            "c_blk_pct": "+/- 10%",
            "ambient_temp_c": "15.0 to 40.0 C (uniform)",
            "bme_temp_err_c": "+/- 0.5 C",
        },
        "nominal_baseline": {
            "focal_spl_250mm_db": round(spl_nom_250, 2),
            "echo_snr_250mm_db": round(NOM_SNR_250MM, 2),
            "ringdown_tau_us": round(tau_nom_us, 1),
        },
        "monte_carlo_results": {
            "spl_bme_comp_mean_db": round(statistics.mean(spl_comp_s), 2),
            "spl_bme_comp_3sigma_worst_db": round(spl_3sig_low, 2),
            "spl_bme_comp_min_observed_db": round(spl_comp_s[0], 2),
            "spl_uncomp_min_observed_db": round(spl_uncomp_s[0], 2),
            "snr_bme_comp_mean_db": round(statistics.mean(snr_comp_s), 2),
            "snr_bme_comp_3sigma_worst_db": round(snr_3sig_low, 2),
            "snr_bme_comp_min_observed_db": round(snr_comp_s[0], 2),
            "element_phase_rms_p99_deg": round(percentile(phase_s, 0.99), 2),
            "ringdown_tau_3sigma_worst_us": round(tau_3sig_high, 1),
            "ringdown_minus20db_3sigma_us": round(ringdown_20db_3sig_us, 1),
            "ringdown_minus30db_3sigma_us": round(ringdown_30db_3sig_us, 1),
            "tof_range_err_uncomp_max_mm": round(max(tof_err_uncomp_mm), 2),
            "tof_range_err_bme_comp_max_mm": round(max(tof_err_comp_mm), 2),
        },
        "engineering_verdicts": {
            "snr_gt_20db_at_3sigma": snr_3sig_low >= 20.0,
            "bme_reduces_tof_err_pct": round(
                (1.0 - max(tof_err_comp_mm) / max(tof_err_uncomp_mm)) * 100.0, 1
            ),
            "blanking_400us_20db_margin_pass": ringdown_20db_3sig_us <= BLANKING_US,
            "recommended_blanking_window_us": int(math.ceil(ringdown_30db_3sig_us / 50.0) * 50),
        },
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=500)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", type=Path, default=Path("verification/results/monte_carlo_bvd.json"))
    args = ap.parse_args()

    res = run_monte_carlo(args.runs, args.seed)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(res, indent=2), encoding="utf-8")

    mc = res["monte_carlo_results"]
    v = res["engineering_verdicts"]
    print(f"=== MONTE CARLO NON-IDEAL CORNER AUDIT ({res['runs']} RUNS) ===")
    print(f"Focal SPL @ 250 mm (BME Comp) : {mc['spl_bme_comp_mean_db']} dB mean | {mc['spl_bme_comp_3sigma_worst_db']} dB (3-sigma worst)")
    print(f"Echo SNR  @ 250 mm (BME Comp) : {mc['snr_bme_comp_mean_db']} dB mean | {mc['snr_bme_comp_3sigma_worst_db']} dB (3-sigma worst)")
    print(f"Element Phase Dispersion (P99): {mc['element_phase_rms_p99_deg']} deg RMS (from TCT40-16T f0 +/-1kHz)")
    print(f"ToF Range Error (15-40 C)     : {mc['tof_range_err_uncomp_max_mm']} mm uncomp -> {mc['tof_range_err_bme_comp_max_mm']} mm w/ U_BME1 (-{v['bme_reduces_tof_err_pct']}%)")
    print(f"Ring-Down 3-Sigma Worst       : tau={mc['ringdown_tau_3sigma_worst_us']} us | -20dB @ {mc['ringdown_minus20db_3sigma_us']} us | -30dB @ {mc['ringdown_minus30db_3sigma_us']} us")
    print(f"Blanking Verdict (400 us)     : {'PASS' if v['blanking_400us_20db_margin_pass'] else 'MARGIN EXCEEDED'} -> Recommended: {v['recommended_blanking_window_us']} us (-30 dB safe)")
    print(f"[OK] Saved JSON -> {args.out}")


if __name__ == "__main__":
    main()