#!/usr/bin/env python3
"""Stage 5C: Build Title/End cards and stitch MASTER 1080p60 Hex-37 Validation MP4."""
import hashlib
import json
import subprocess
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

PYR = Path("/mnt/d/CORTICAL EXOSLEEVE/CORTICAL EXOSLEEVE/phonic_aegis_pyramid_v5_2")
SIM = PYR / "07_hex37_digital_twin_video"
VID_DIR = SIM / "05_final_video"
DATA_AC = np.load(SIM / "03_acoustic_fields/regime_ac_kwave.npz")
METRICS = json.loads(str(DATA_AC["metrics"]))
PCB_HASH = hashlib.sha256((PYR / "06_kicad_hex37_hardware/04_pcb_layout/hex37_emitter.kicad_pcb").read_bytes()).hexdigest()[:12]

def save_card(path: Path, title: str, subtitle: str, bullets: list[str], footer: str, accent="#5ce1e6"):
    fig = plt.figure(figsize=(19.2, 10.8), dpi=100, facecolor="#080c12")
    ax = fig.add_axes([0, 0, 1, 1], facecolor="#080c12")
    ax.axis("off")
    ax.plot([0.08, 0.92], [0.76, 0.76], color=accent, lw=2.5, alpha=0.85)
    ax.plot([0.08, 0.92], [0.16, 0.16], color="#263145", lw=1.5)
    ax.text(0.08, 0.85, title, color="#e6edf3", fontsize=34, fontweight="bold", fontfamily="monospace")
    ax.text(0.08, 0.79, subtitle, color=accent, fontsize=16.5, fontfamily="monospace")
    y = 0.67
    for b in bullets:
        ax.text(0.095, y, b, color="#cdd9e5", fontsize=15.0, fontfamily="monospace", va="top")
        y -= 0.085
    ax.text(0.08, 0.115, footer, color="#8b9db5", fontsize=11.5, fontfamily="monospace")
    fig.savefig(path, facecolor="#080c12")
    plt.close(fig)

def main():
    title_png = VID_DIR / "_title_card.png"
    end_png = VID_DIR / "_end_card.png"
    save_card(
        title_png,
        "PHONIC AEGIS v5.2 — HEX-37 DIGITAL TWIN",
        "Physics-Grounded Multi-Solver Hardware Validation (Zero AI-Hallucinated Video)",
        [
            f"[1] REAL CAD  : KiCad 9.0 hex37_emitter.kicad_pcb (37× MA40S4S, 10.200 mm, SHA:{PCB_HASH})",
            "[2] REAL SPICE: ngspice-42 TC4427 3-level BTL + MA40S4S BVD (9.663 Vrms, 8.990 mA, 14Ω brake)",
            "[3] REGIME A+C: k-Wave 3D nonlinear Westervelt (13,889× slow-mo birth & async hw_safe_n kill)",
            "[4] REGIME B  : Exact Rayleigh-Sommerfeld + J₁ steering (-15° → +15°), Nominal vs MC_seed42",
        ],
        "Chain: KiCad 9.0 (.glb / coords)  →  ngspice-42 / BVD ODE  →  k-Wave 3D + Rayleigh-Sommerfeld  →  FFmpeg 1080p60",
    )
    save_card(
        end_png,
        "VERIFICATION BOUNDARY & HONEST DISCLOSURES",
        "What This Simulation Proves vs. What Still Requires Bench Hardware",
        [
            f"✓ VALIDATED  : 10.200 mm hex geometry, +15° steer (k-Wave {METRICS['ang_meas_deg']:+.1f}°, RS +14.62°),",
            f"               2f₀={METRICS['h2_dbc']:.2f} dBc air nonlinearity, {METRICS['kill_decay_db']:.2f} dB acoustic kill ring-down",
            "✓ TOLERANCE  : Uncalibrated MC_seed42 (±3 dB SPL, ±10° phase) degrades PSL by +8.18 dB @ +15°",
            "✗ NOT PROVEN : FR-4 structural crosstalk & mutual acoustic impedance between 10 mm cans",
            "✗ NOT PROVEN : 3D switching EMI into Carrier PCB AFE (OPA2172 / PCM1808) & room reflections",
            "✗ GRID LIMIT : dx=1.50 mm → f_Nyq=114.6 kHz (3f₀=120 kHz unresolved); additive src ±Z halves fwd p",
        ],
        f"Next visual upgrade: install Blender 4.2 + ParaView on Windows to render 01_cad_export/*.glb + 03_acoustic_fields/*/*.vti",
        accent="#f4a261",
    )

    vid_ac = VID_DIR / "phonic_aegis_hex37_regime_ac_1080p60.mp4"
    vid_b = VID_DIR / "phonic_aegis_hex37_regime_b_1080p60.mp4"
    out_master = VID_DIR / "phonic_aegis_hex37_MASTER_validation_1080p60.mp4"
    log_f = VID_DIR / "ffmpeg_master.log"

    cmd = [
        "ffmpeg", "-y",
        "-loop", "1", "-t", "2.5", "-i", str(title_png),
        "-i", str(vid_ac),
        "-i", str(vid_b),
        "-loop", "1", "-t", "3.0", "-i", str(end_png),
        "-filter_complex",
        "[0:v]scale=1920:1080,fps=60,setsar=1,format=yuv420p[v0];"
        "[1:v]scale=1920:1080,fps=60,setsar=1,format=yuv420p[v1];"
        "[2:v]scale=1920:1080,fps=60,setsar=1,format=yuv420p[v2];"
        "[3:v]scale=1920:1080,fps=60,setsar=1,format=yuv420p[v3];"
        "[v0][v1][v2][v3]concat=n=4:v=1:a=0[vout]",
        "-map", "[vout]", "-c:v", "libx264", "-crf", "17", "-preset", "medium",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out_master),
    ]
    with open(log_f, "w") as lf:
        rc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=lf).returncode
    assert rc == 0, f"Master ffmpeg concat failed (rc={rc}); check {log_f}"
    print(f"MASTER_OK: {out_master} ({out_master.stat().st_size/1e6:.2f} MB)")

if __name__ == "__main__":
    main()
