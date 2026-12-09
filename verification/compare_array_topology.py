#!/usr/bin/env python3
"""
Phonic Aegis — Array Channel-Grouping A/B Audit (Rev 4.1 Copper vs. Rev 4.2 Vertical Columns)
Uses the exact physical TCT1..TCT32 coordinates and Bessel piston solver from acoustic_sim.py.
"""
import copy
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "verification"))
import acoustic_sim as sim

STEER_ANGLES = [0.0, 5.0, 10.0, 14.5, 15.0, 20.0, 30.0]


def rewire_to_vertical_columns(elements):
    """Rev 4.2 topology: assign CH0..CH7 to the 8 vertical X columns (4 rows per channel)."""
    xs = sorted(set(round(e["x_mm"], 2) for e in elements))
    x_to_ch = {x: idx for idx, x in enumerate(xs)}
    out = copy.deepcopy(elements)
    for e in out:
        ch = x_to_ch[round(e["x_mm"], 2)]
        e["channel"] = ch
        e["net"] = f"HV_40KHZ_CH{ch}"
    return out


def broadside_split_check(cut):
    """Detect symmetric twin peaks around 0.0 deg (e.g., Fresnel self-cancellation dip)."""
    angles, spls = cut["angles"], cut["spls"]
    zero_i = angles.index(0.0)
    spl_0 = spls[zero_i]
    neg_peak = max(((spls[i], angles[i]) for i in range(len(angles)) if -12.0 <= angles[i] < 0.0))
    pos_peak = max(((spls[i], angles[i]) for i in range(len(angles)) if 0.0 < angles[i] <= 12.0))
    dip_db = round(max(neg_peak[0], pos_peak[0]) - spl_0, 2)
    return {
        "spl_at_0deg_db": spl_0,
        "neg_peak_deg": neg_peak[1],
        "neg_peak_spl_db": neg_peak[0],
        "pos_peak_deg": pos_peak[1],
        "pos_peak_spl_db": pos_peak[0],
        "boresight_null_depth_db": dip_db,
        "is_split_beam": dip_db > 0.25 and abs(neg_peak[1] + pos_peak[1]) <= 0.5,
    }


def main():
    elems_v41, _ = sim.extract_transducers()
    elems_v42 = rewire_to_vertical_columns(elems_v41)

    # Grating-free azimuth envelope for d = 17.15 mm (~2.0 lambda): |theta| < arcsin(lambda / (2*d))
    pitch_mm = 17.15
    grating_free_fov_deg = round(math.degrees(math.asin(sim.LAMBDA_MM / (2.0 * pitch_mm))), 2)

    rows = []
    v41_broadside = None
    v42_broadside = None

    for ang in STEER_ANGLES:
        c41 = sim.analyze_angular_cut(elems_v41, ang, z_mm=150.0, axis="x", grouped=True)
        c42 = sim.analyze_angular_cut(elems_v42, ang, z_mm=150.0, axis="x", grouped=True)
        c_id = sim.analyze_angular_cut(elems_v41, ang, z_mm=150.0, axis="x", grouped=False)

        if ang == 0.0:
            v41_broadside = broadside_split_check(c41)
            v42_broadside = broadside_split_check(c42)

        rows.append({
            "target_deg": ang,
            "v41_halfrow_peak_deg": c41["actual_peak_deg"],
            "v41_halfrow_spl_db": c41["peak_spl_db"],
            "v41_halfrow_psll_db": c41["psll_db"],
            "v42_column_peak_deg": c42["actual_peak_deg"],
            "v42_column_spl_db": c42["peak_spl_db"],
            "v42_column_psll_db": c42["psll_db"],
            "ideal_32ch_spl_db": c_id["peak_spl_db"],
            "v42_gain_over_v41_db": round(c42["peak_spl_db"] - c41["peak_spl_db"], 2),
        })

    report = {
        "z_focal_mm": 150.0,
        "lambda_mm": round(sim.LAMBDA_MM, 3),
        "pitch_mm": pitch_mm,
        "grating_free_fov_half_angle_deg": grating_free_fov_deg,
        "rev41_root_cause": (
            "Rev 4.1 PCB wires CH0..CH7 as 2 horizontal half-rows x 4 rows (51.45 mm = 6.0 lambda per channel along X), "
            "causing 1.30-lambda Fresnel curvature self-cancellation at boresight (split +/-4.5 deg beam) and only 2-DOF azimuth steering."
        ),
        "rev42_fix": (
            "Rewire CH0..CH7 as 8 vertical columns (4 rows per column), cutting intra-channel Fresnel curvature to 0.226 lambda "
            "and restoring full 8-DOF X-axis azimuth steering within the +/-14.5 deg grating-free envelope."
        ),
        "broadside_split_v41": v41_broadside,
        "broadside_split_v42": v42_broadside,
        "comparison_table": rows,
    }

    out = ROOT / "verification" / "results" / "array_topology_audit.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"=== ARRAY TOPOLOGY A/B AUDIT (Z = 150 mm | Grating-Free FOV: +/-{grating_free_fov_deg} deg) ===")
    print(f"Rev 4.1 Broadside (2x4 Half-Row): 0 deg SPL = {v41_broadside['spl_at_0deg_db']} dB | Twin Peaks @ {v41_broadside['neg_peak_deg']} & +{v41_broadside['pos_peak_deg']} deg (Null = {v41_broadside['boresight_null_depth_db']} dB) | Split={v41_broadside['is_split_beam']}")
    print(f"Rev 4.2 Broadside (8x1 Column)  : 0 deg SPL = {v42_broadside['spl_at_0deg_db']} dB | Split={v42_broadside['is_split_beam']}")
    print("\nTarget | Rev 4.1 Peak / SPL / PSLL      | Rev 4.2 Peak / SPL / PSLL      | Delta SPL | 32-Ch Ideal")
    print("-------+--------------------------------+--------------------------------+-----------+------------")
    for r in rows:
        print(
            f"{r['target_deg']:5.1f}  | "
            f"{r['v41_halfrow_peak_deg']:+5.1f} / {r['v41_halfrow_spl_db']:6.2f} dB / {r['v41_halfrow_psll_db']:+6.2f} | "
            f"{r['v42_column_peak_deg']:+5.1f} / {r['v42_column_spl_db']:6.2f} dB / {r['v42_column_psll_db']:+6.2f} | "
            f"{r['v42_gain_over_v41_db']:+6.2f} dB | {r['ideal_32ch_spl_db']:6.2f} dB"
        )
    print(f"\n[OK] Saved JSON -> {out}")


if __name__ == "__main__":
    main()