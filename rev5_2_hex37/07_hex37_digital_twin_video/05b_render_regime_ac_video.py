#!/usr/bin/env python3
"""Stage 5B: Render Regime A+C 1080p60 Schlieren validation MP4 from k-Wave + ngspice/BVD."""
import hashlib
import json
import math
import subprocess
import time
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec
from matplotlib.colors import LinearSegmentedColormap

PYR = Path("/mnt/d/CORTICAL EXOSLEEVE/CORTICAL EXOSLEEVE/phonic_aegis_pyramid_v5_2")
SIM = PYR / "07_hex37_digital_twin_video"
COORDS = json.loads((SIM / "01_cad_export/hex37_coords.json").read_text())
DATA = np.load(SIM / "03_acoustic_fields/regime_ac_kwave.npz")
OUT_MP4 = SIM / "05_final_video/phonic_aegis_hex37_regime_ac_1080p60.mp4"
FFMPEG_LOG = SIM / "05_final_video/ffmpeg_regime_ac.log"

C0_MM_US = 0.3438  # 343.8 m/s

def main():
    t0 = time.perf_counter()
    pcb_hash = hashlib.sha256(
        (PYR / "06_kicad_hex37_hardware/04_pcb_layout/hex37_emitter.kicad_pcb").read_bytes()
    ).hexdigest()[:12]

    t_us = DATA["t_s"] * 1e6
    t_kill_us = float(DATA["t_kill_s"]) * 1e6
    steer_deg = float(DATA["steer_deg"])
    z_xy_mm = float(DATA["z_xy_mm"])
    xs_mm, ys_mm, zs_mm = DATA["xs_mm"], DATA["ys_mm"], DATA["zs_mm"]
    xz_pa, xy_pa = DATA["xz_pa"], DATA["xy_pa"]
    i_ref_ma = DATA["i_ref_a"] * 1e3
    p_30 = DATA["p_axis_30_pa"]
    metrics = json.loads(str(DATA["metrics"]))
    dt_us_frame = float(t_us[1] - t_us[0])
    slowmo = (1e6 / 60.0) / dt_us_frame

    vmax = float(np.percentile(np.abs(xz_pa), 99.5))
    cmap_sch = LinearSegmentedColormap.from_list(
        "schlieren", ["#00f0ff", "#0c62b3", "#070b11", "#ff7300", "#fff49c"]
    )
    BG, PANEL, FG, MUTED, GRID = "#0a0e14", "#111722", "#e6edf3", "#9fb0c3", "#263145"

    fig = plt.figure(figsize=(19.2, 10.8), dpi=100, facecolor=BG)
    gs = gridspec.GridSpec(2, 3, height_ratios=[2.35, 1.0], width_ratios=[1.05, 1.45, 0.90])
    gs_bot = gs[1, :].subgridspec(1, 2, wspace=0.22)

    ax_xy = fig.add_subplot(gs[0, 0], facecolor=PANEL)
    ax_xz = fig.add_subplot(gs[0, 1], facecolor=PANEL)
    ax_info = fig.add_subplot(gs[0, 2], facecolor=PANEL)
    ax_el = fig.add_subplot(gs_bot[0, 0], facecolor=PANEL)
    ax_ac = fig.add_subplot(gs_bot[0, 1], facecolor=PANEL)

    fig.subplots_adjust(left=0.045, right=0.965, top=0.885, bottom=0.07, wspace=0.18, hspace=0.29)
    for ax in (ax_xy, ax_xz, ax_info, ax_el, ax_ac):
        ax.tick_params(colors=MUTED, labelsize=9)
        for sp in ax.spines.values():
            sp.set_color(GRID)

    # Top-left: XY cross-section @ Z = 24 mm
    ext_xy = [float(xs_mm[0]), float(xs_mm[-1]), float(ys_mm[0]), float(ys_mm[-1])]
    im_xy = ax_xy.imshow(xy_pa[0].T, origin="lower", extent=ext_xy, cmap=cmap_sch, vmin=-vmax, vmax=vmax, aspect="equal")
    for tr in COORDS["transducers"]:
        ax_xy.add_patch(plt.Circle((tr["dx_mm"], tr["dy_mm"]), 4.2, fill=False, edgecolor="#e6edf3", lw=0.45, alpha=0.35))
    ax_xy.set_xlabel("X (mm)", color=MUTED, fontsize=9.5)
    ax_xy.set_ylabel("Y (mm)", color=MUTED, fontsize=9.5)
    ax_xy.set_title(f"XY WAVEFRONT SLICE @ Z = {z_xy_mm:.0f} mm (37× MA40S4S)", color=FG, fontsize=10.8, pad=9, fontweight="bold")

    # Top-center: XZ Schlieren propagation field (Y = 0)
    ext_xz = [float(xs_mm[0]), float(xs_mm[-1]), float(zs_mm[0]), float(zs_mm[-1])]
    im_xz = ax_xz.imshow(xz_pa[0].T, origin="lower", extent=ext_xz, cmap=cmap_sch, vmin=-vmax, vmax=vmax, aspect="auto")
    ax_xz.plot([-35.7, 35.7], [0.0, 0.0], color="#e6edf3", lw=4.5, solid_capstyle="butt")
    ang_r = math.radians(metrics["ang_meas_deg"])
    ax_xz.plot([0.0, zs_mm[-1] * math.tan(ang_r)], [0.0, zs_mm[-1]], ls="--", lw=1.2, color="#5ce1e6", alpha=0.85)
    ax_xz.plot([30.0 * math.tan(ang_r)], [30.0], marker="o", ms=5.5, color="#f72585", mec="#ffffff", mew=0.8)
    ax_xz.axhline(z_xy_mm, color="#9fb0c3", lw=0.7, ls=":", alpha=0.6)
    kill_phi = np.linspace(0.0, math.pi, 100)
    kill_arc, = ax_xz.plot([], [], ls="--", lw=1.8, color="#ff4d6d", alpha=0.95)
    ax_xz.set_xlim(ext_xz[0], ext_xz[1])
    ax_xz.set_ylim(ext_xz[2], ext_xz[3])
    ax_xz.set_xlabel("X (mm)", color=MUTED, fontsize=9.5)
    ax_xz.set_ylabel("Z Range from Emitter Face (mm)", color=MUTED, fontsize=9.5)
    ax_xz.set_title(f"3D WESTERVELT XZ FIELD (Y=0) — STEER {steer_deg:+.0f}° (meas {metrics['ang_meas_deg']:+.1f}°)", color=FG, fontsize=10.8, pad=9, fontweight="bold")
    cbar = fig.colorbar(im_xz, ax=ax_xz, fraction=0.032, pad=0.02)
    cbar.ax.tick_params(colors=MUTED, labelsize=8)
    cbar.set_label(f"Pressure (Pa, ±{vmax:.0f} Pa clip)", color=MUTED, fontsize=8.5)

    # Top-right: Live Regime & Metrics Telemetry Card
    ax_info.set_xticks([]); ax_info.set_yticks([])
    ax_info.set_title("LIVE SOLVER TELEMETRY", color=FG, fontsize=10.8, pad=9, fontweight="bold")
    state_txt = ax_info.text(0.06, 0.90, "", transform=ax_info.transAxes, va="top", ha="left",
                             fontsize=11.0, fontweight="bold", fontfamily="monospace", color="#5ce1e6")
    metrics_txt = ax_info.text(
        0.06, 0.69,
        f"TIME DILATION\n"
        f"  {slowmo:,.0f}× slow-mo\n"
        f"  ({dt_us_frame:.1f} µs sim / frame)\n\n"
        f"VERIFIED METRICS\n"
        f"  Peak θ @90mm : {metrics['ang_meas_deg']:+.1f}°\n"
        f"  SPL @90mm    : {metrics['spl_90_db']:.1f} dB\n"
        f"  2f₀ (80 kHz) : {metrics['h2_dbc']:.2f} dBc\n"
        f"  Kill decay   : {metrics['kill_decay_db']:.2f} dB\n\n"
        f"GRID / BOUNDS\n"
        f"  96×96×160, dx=1.50 mm\n"
        f"  B/A=0.4, α=1.31 dB/m\n"
        f"  f_Nyq = 114.6 kHz\n"
        f"  (3f₀ not resolved)\n\n"
        f"SOURCE PROVENANCE\n"
        f"  BVD vs SPICE: 1.05%\n"
        f"  hw_safe_n: 354.0 µs\n"
        f"  PCB SHA:{pcb_hash}",
        transform=ax_info.transAxes, va="top", ha="left",
        fontsize=9.3, fontfamily="monospace", color=FG, linespacing=1.32,
    )

    # Bottom-left: Reference BVD motional current + async kill marker
    ax_el.plot(t_us, i_ref_ma, color="#4cc9f0", lw=1.0, label="Center el. i_mot (mA)")
    ax_el.axvline(t_kill_us, color="#ff4d6d", ls="--", lw=1.4, label=f"hw_safe_n ↓ ({t_kill_us:.0f} µs)")
    cur_el = ax_el.axvline(t_us[0], color="#ffd166", lw=1.6)
    ax_el.set_xlim(0, t_us[-1])
    ax_el.set_ylim(-18, 18)
    ax_el.grid(True, color=GRID, lw=0.6, alpha=0.6)
    ax_el.set_xlabel("Simulation Time (µs) — Full Drive & Async Kill Window", color=MUTED, fontsize=9.5)
    ax_el.set_ylabel("i_mot (mA)", color="#4cc9f0", fontsize=9.5)
    ax_el.set_title("BVD MOTIONAL CURRENT (Matched to ngspice-42 TC4427 + 14Ω Brake)", color=FG, fontsize=10.2, pad=7, fontweight="bold")
    ax_el.legend(loc="upper right", facecolor="#0d121a", edgecolor=GRID, labelcolor=FG, fontsize=8.3)

    # Bottom-right: Acoustic pressure probe @ z = 30 mm (on steered axis)
    t_arr_30 = t_kill_us + 30.0 / C0_MM_US
    p_lim = max(100.0, float(np.max(np.abs(p_30))) * 1.15)
    ax_ac.plot(t_us, p_30, color="#f72585", lw=1.0, label="p(t) @ z=30 mm (on-axis)")
    ax_ac.axvline(t_arr_30, color="#ff4d6d", ls="--", lw=1.4, label=f"Kill arrives ({t_arr_30:.1f} µs)")
    cur_ac = ax_ac.axvline(t_us[0], color="#ffd166", lw=1.6)
    ax_ac.set_xlim(0, t_us[-1])
    ax_ac.set_ylim(-p_lim, p_lim)
    ax_ac.grid(True, color=GRID, lw=0.6, alpha=0.6)
    ax_ac.set_xlabel("Simulation Time (µs) — Magenta Dot in XZ Panel", color=MUTED, fontsize=9.5)
    ax_ac.set_ylabel("Pressure (Pa)", color="#f72585", fontsize=9.5)
    ax_ac.set_title(f"ACOUSTIC PROBE @ z=30 mm (Flight Delay +{30.0/C0_MM_US:.1f} µs + BVD Ring-Down)", color=FG, fontsize=10.2, pad=7, fontweight="bold")
    ax_ac.legend(loc="upper right", facecolor="#0d121a", edgecolor=GRID, labelcolor=FG, fontsize=8.3)

    hdr = fig.suptitle("", color=FG, fontsize=13.5, fontweight="bold", y=0.962, fontfamily="monospace")
    fig.text(
        0.5, 0.922,
        f"PHONIC AEGIS v5.2-HEX37  |  k-Wave 3D Nonlinear Westervelt  |  37× MA40S4S @ 10.200 mm  |  Additive source (bidirectional ±Z)",
        color=MUTED, fontsize=9.2, ha="center", fontfamily="monospace",
    )

    cmd = [
        "ffmpeg", "-y", "-f", "rawvideo", "-vcodec", "rawvideo",
        "-pix_fmt", "rgba", "-s", "1920x1080", "-r", "60", "-i", "-",
        "-c:v", "libx264", "-crf", "17", "-preset", "medium",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(OUT_MP4),
    ]
    n_f = len(t_us)
    with open(FFMPEG_LOG, "w") as logf:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=logf)
        try:
            for fi in range(n_f):
                ts = float(t_us[fi])
                im_xy.set_data(xy_pa[fi].T)
                im_xz.set_data(xz_pa[fi].T)
                cur_el.set_xdata([ts, ts])
                cur_ac.set_xdata([ts, ts])
                if ts < t_kill_us:
                    regime = "REGIME A: BIRTH"
                    state_txt.set_text(f"t = {ts:6.1f} µs\nhw_safe_n = HIGH\nDRIVE: ACTIVE")
                    state_txt.set_color("#5ce1e6")
                    kill_arc.set_data([], [])
                else:
                    r_kill = (ts - t_kill_us) * C0_MM_US
                    regime = "REGIME C: KILL "
                    state_txt.set_text(f"t = {ts:6.1f} µs\nhw_safe_n = LOW!\nr_kill = {r_kill:5.1f} mm")
                    state_txt.set_color("#ff4d6d")
                    kill_arc.set_data(r_kill * np.cos(kill_phi), r_kill * np.sin(kill_phi))
                hdr.set_text(
                    f"{regime}  |  {slowmo:,.0f}× SLOW-MO  |  t = {ts:05.1f} / {t_us[-1]:.1f} µs  |  FRAME {fi+1:03d}/{n_f}"
                )
                fig.canvas.draw()
                proc.stdin.write(np.asarray(fig.canvas.buffer_rgba()).tobytes())
                if (fi + 1) % 100 == 0 or fi + 1 == n_f:
                    print(f"  Rendered {fi+1}/{n_f} frames ({time.perf_counter()-t0:.1f} s elapsed)", flush=True)
        finally:
            proc.stdin.close()
            rc = proc.wait()
    plt.close(fig)
    assert rc == 0, f"ffmpeg failed (rc={rc}); check {FFMPEG_LOG}"
    print(f"VIDEO_AC_OK: {OUT_MP4} ({OUT_MP4.stat().st_size/1e6:.2f} MB, {n_f} frames) in {time.perf_counter()-t0:.1f} s")

if __name__ == "__main__":
    main()
