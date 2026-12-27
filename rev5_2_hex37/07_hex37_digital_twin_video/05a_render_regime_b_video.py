#!/usr/bin/env python3
"""Render Regime B 1080p60 Hex-37 validation MP4 (Nominal vs MC_seed42 + SPICE HUD)."""
import hashlib
import json
import math
import subprocess
import time
from pathlib import Path
import numpy as np
from scipy.special import j1
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec

PYR = Path("/mnt/d/CORTICAL EXOSLEEVE/CORTICAL EXOSLEEVE/phonic_aegis_pyramid_v5_2")
SIM = PYR / "07_hex37_digital_twin_video"
COORDS = json.loads((SIM / "01_cad_export/hex37_coords.json").read_text())
SPICE_TXT = SIM / "02_spice_drive/hex37_spice_transient.txt"
DATA = np.load(SIM / "03_acoustic_fields/regime_b_xz_slices.npz")
OUT_MP4 = SIM / "05_final_video/phonic_aegis_hex37_regime_b_1080p60.mp4"
FFMPEG_LOG = SIM / "05_final_video/ffmpeg_regime_b.log"
OUT_MP4.parent.mkdir(parents=True, exist_ok=True)

C0 = 343.8
FC = 40_000.0
K0 = 2.0 * math.pi * FC / C0
ALPHA_DB_M = 1.31
PISTON_A = 0.0042

def piston_dir(sin_th):
    u = K0 * PISTON_A * np.clip(sin_th, 0.0, 1.0)
    out = np.ones_like(u)
    nz = u > 1e-8
    out[nz] = 2.0 * j1(u[nz]) / u[nz]
    return out

def cut_metrics(az, db):
    ipk = int(np.argmax(db))
    pk = float(az[ipk])
    above3 = az[db >= db[ipk] - 3.0]
    hpbw = float(above3[-1] - above3[0])
    left = ipk
    while left > 1 and db[left - 1] <= db[left]:
        left -= 1
    right = ipk
    while right < len(db) - 2 and db[right + 1] <= db[right]:
        right += 1
    m = np.ones_like(db, dtype=bool)
    m[left:right + 1] = False
    psl = float(np.max(db[m]) - db[ipk])
    return pk, hpbw, psl

def main():
    t0 = time.perf_counter()
    pcb_hash = hashlib.sha256(
        (PYR / "06_kicad_hex37_hardware/04_pcb_layout/hex37_emitter.kicad_pcb").read_bytes()
    ).hexdigest()[:12]

    xs_mm = np.array([t["dx_mm"] for t in COORDS["transducers"]])
    ys_mm = np.array([t["dy_mm"] for t in COORDS["transducers"]])
    weights = np.array([t["hann_weight"] for t in COORDS["transducers"]])
    coords_m = np.column_stack([xs_mm * 1e-3, ys_mm * 1e-3, np.zeros(37)])
    holes = COORDS.get("mounting_holes", [])

    angles = DATA["angles_deg"]
    xs_s = DATA["xs"]
    zs_s = DATA["zs"]
    xz_nom = DATA["xz_nom_db"]
    xz_mc = DATA["xz_mc_db"]
    mc_gain = DATA["mc_gain"]
    mc_phase = np.deg2rad(DATA["mc_phase_deg"])

    # Precompute uniform SPICE steady-state slice (300..350 us)
    raw = np.loadtxt(SPICE_TXT, skiprows=1)
    t_us, _, v_btl, i_mot, _ = raw[:, 0] * 1e6, raw[:, 1], raw[:, 2], raw[:, 3] * 1e3, raw[:, 4]
    _, uniq = np.unique(t_us, return_index=True)
    tu = np.arange(300.0, 350.0, 0.05)
    vu = np.interp(tu, t_us[uniq], v_btl[uniq])
    iu = np.interp(tu, t_us[uniq], i_mot[uniq])

    # Precompute exact r=0.60 m azimuth cuts locked to every steering angle
    az = np.linspace(-60.0, 60.0, 481)
    r_arc = 0.60
    pts = np.column_stack([r_arc * np.sin(np.deg2rad(az)), np.zeros_like(az), r_arc * np.cos(np.deg2rad(az))])
    Gn = np.empty((37, len(az)), dtype=np.complex128)
    Gm = np.empty((37, len(az)), dtype=np.complex128)
    for i in range(37):
        d = pts - coords_m[i]
        r = np.linalg.norm(d, axis=-1)
        sth = np.abs(d[:, 0]) / r
        base = weights[i] * piston_dir(sth) * (10.0 ** (-ALPHA_DB_M * r / 20.0)) * np.exp(1j * K0 * r) / r
        Gn[i] = base
        Gm[i] = base * mc_gain[i] * np.exp(1j * mc_phase[i])

    nom_cuts = np.empty((len(angles), len(az)), dtype=np.float32)
    mc_cuts = np.empty((len(angles), len(az)), dtype=np.float32)
    nom_stats, mc_stats = [], []
    for fi, deg in enumerate(angles):
        w_s = np.exp(+1j * K0 * coords_m[:, 0] * math.sin(math.radians(deg)))
        pn = np.abs(w_s @ Gn)
        pm = np.abs(w_s @ Gm)
        ref = pn.max()
        db_n = 20.0 * np.log10(np.maximum(pn / ref, 1e-4))
        db_m = 20.0 * np.log10(np.maximum(pm / ref, 1e-4))
        nom_cuts[fi], mc_cuts[fi] = db_n, db_m
        nom_stats.append(cut_metrics(az, db_n))
        mc_stats.append(cut_metrics(az, db_m))

    # Build fixed 1920x1080 dashboard figure
    BG, PANEL, FG, MUTED, GRID = "#0a0e14", "#111722", "#e6edf3", "#9fb0c3", "#263145"
    fig = plt.figure(figsize=(19.2, 10.8), dpi=100, facecolor=BG)
    gs = gridspec.GridSpec(2, 3, height_ratios=[2.35, 1.0], width_ratios=[1.05, 1.15, 1.15])
    gs_bot = gs[1, :].subgridspec(1, 2, wspace=0.22)

    ax_ap = fig.add_subplot(gs[0, 0], facecolor=PANEL)
    ax_nom = fig.add_subplot(gs[0, 1], facecolor=PANEL)
    ax_mc = fig.add_subplot(gs[0, 2], facecolor=PANEL)
    ax_sp = fig.add_subplot(gs_bot[0, 0], facecolor=PANEL)
    ax_az = fig.add_subplot(gs_bot[0, 1], facecolor=PANEL)

    fig.subplots_adjust(left=0.045, right=0.945, top=0.885, bottom=0.07, wspace=0.20, hspace=0.29)
    cbar_ax = fig.add_axes([0.953, 0.345, 0.011, 0.54])

    for ax in (ax_ap, ax_nom, ax_mc, ax_sp, ax_az):
        ax.tick_params(colors=MUTED, labelsize=9)
        for sp in ax.spines.values():
            sp.set_color(GRID)

    # Top-left: Real Hex-37 aperture + live channel phase
    circ = plt.Circle((0, 0), 45.0, fill=False, edgecolor="#4f6d8a", lw=1.6, ls="--")
    ax_ap.add_patch(circ)
    for h in holes:
        ax_ap.add_patch(plt.Circle((h["dx_mm"], h["dy_mm"]), 1.6, fill=False, edgecolor="#c9a24b", lw=1.4))
    phase0 = (np.rad2deg(K0 * coords_m[:, 0] * math.sin(math.radians(angles[0]))) + 180.0) % 360.0 - 180.0
    sc = ax_ap.scatter(xs_mm, ys_mm, s=360 * weights, c=phase0, cmap="hsv", vmin=-180, vmax=180, edgecolors="#e6edf3", linewidths=0.7)
    ax_ap.set_xlim(-50, 50)
    ax_ap.set_ylim(-50, 50)
    ax_ap.set_aspect("equal")
    ax_ap.set_xlabel("X (mm) — KiCad hex37_emitter", color=MUTED, fontsize=9.5)
    ax_ap.set_ylabel("Y (mm)", color=MUTED, fontsize=9.5)
    ax_ap.set_title("HEX-37 APERTURE PHASE MAP (HANN025 Size)", color=FG, fontsize=11, pad=9, fontweight="bold")
    cax_ph = fig.add_axes([0.068, 0.365, 0.21, 0.012])
    cb_ph = fig.colorbar(sc, cax=cax_ph, orientation="horizontal")
    cb_ph.set_ticks([-180, -90, 0, 90, 180])
    cb_ph.ax.tick_params(colors=MUTED, labelsize=7.5)
    cb_ph.set_label("Commanded Element Phase (deg)", color=MUTED, fontsize=8, labelpad=2)

    # Top-center & Top-right: Nominal vs MC_seed42 XZ fields
    ext = [float(xs_s[0]), float(xs_s[-1]), float(zs_s[0]), float(zs_s[-1])]
    im_nom = ax_nom.imshow(xz_nom[0].T, origin="lower", extent=ext, cmap="inferno", vmin=-35, vmax=0, aspect="auto")
    im_mc = ax_mc.imshow(xz_mc[0].T, origin="lower", extent=ext, cmap="inferno", vmin=-35, vmax=0, aspect="auto")
    ray_nom, = ax_nom.plot([0, 0], [0.01, 1.00], ls="--", lw=1.1, color="#5ce1e6", alpha=0.85)
    ray_mc, = ax_mc.plot([0, 0], [0.01, 1.00], ls="--", lw=1.1, color="#5ce1e6", alpha=0.85)
    for ax, ttl in [(ax_nom, "NOMINAL HANN025 — XZ FIELD (Y=0)"), (ax_mc, "MC_seed42 (±3 dB SPL, ±10° Phase) — XZ FIELD")]:
        ax.plot([-0.0357, 0.0357], [0.014, 0.014], color="#e6edf3", lw=4.0, solid_capstyle="butt")
        ax.axhline(0.60, color="#7d8da6", lw=0.8, ls=":", alpha=0.7)
        ax.set_xlabel("X (m)", color=MUTED, fontsize=9.5)
        ax.set_ylabel("Z Range (m)", color=MUTED, fontsize=9.5)
        ax.set_title(ttl, color=FG, fontsize=11, pad=9, fontweight="bold")
    cb = fig.colorbar(im_nom, cax=cbar_ax)
    cb.ax.tick_params(colors=MUTED, labelsize=8.5)
    cb.set_label("Relative SPL (dB vs. Nominal Peak)", color=MUTED, fontsize=9)

    # Bottom-left: Real ngspice-42 waveform
    ax_sp.plot(tu, vu, color="#4cc9f0", lw=1.1, label="TC4427 BTL V_diff (V)")
    ax_sp.set_xlim(300, 350)
    ax_sp.set_ylim(-15, 15)
    ax_sp.set_xlabel("Time (µs) — Steady-State Before Async Kill", color=MUTED, fontsize=9.5)
    ax_sp.set_ylabel("V_diff (V)", color="#4cc9f0", fontsize=9.5)
    ax_sp.grid(True, color=GRID, lw=0.6, alpha=0.6)
    ax_sp.set_title("REAL NGSPICE-42 DRIVE (12V 3-Level BTL, D=0.6664, 9.663 Vrms, 8.990 mA)", color=FG, fontsize=10.5, pad=7, fontweight="bold")
    ax_sp2 = ax_sp.twinx()
    ax_sp2.plot(tu, iu, color="#f72585", lw=1.3, label="MA40S4S i_mot (mA)")
    ax_sp2.set_ylim(-18, 18)
    ax_sp2.set_ylabel("i_mot (mA)", color="#f72585", fontsize=9.5)
    ax_sp2.tick_params(colors="#f72585", labelsize=9)
    for sp in ax_sp2.spines.values():
        sp.set_color(GRID)

    # Bottom-right: Live r=0.60 m azimuth cut
    ln_nom, = ax_az.plot(az, nom_cuts[0], color="#ffd166", lw=1.8, label="Nominal HANN025")
    ln_mc, = ax_az.plot(az, mc_cuts[0], color="#f72585", lw=1.4, alpha=0.92, label="MC_seed42 (uncalibrated)")
    v_steer = ax_az.axvline(angles[0], color="#5ce1e6", ls="--", lw=1.1, label="Commanded steer")
    ax_az.set_xlim(-60, 60)
    ax_az.set_ylim(-45, 3)
    ax_az.grid(True, color=GRID, lw=0.6, alpha=0.6)
    ax_az.set_xlabel("Azimuth Angle θ (deg) @ r = 0.60 m", color=MUTED, fontsize=9.5)
    ax_az.set_ylabel("Rel. SPL (dB vs. Nom. Peak)", color=MUTED, fontsize=9.5)
    ax_az.set_title("LIVE FAR-FIELD CUT @ r = 0.60 m (Fraunhofer D²/λ = 0.59 m)", color=FG, fontsize=10.5, pad=7, fontweight="bold")
    ax_az.legend(loc="lower right", facecolor="#0d121a", edgecolor=GRID, labelcolor=FG, fontsize=8.5)
    stats_box = ax_az.text(
        0.015, 0.94, "", transform=ax_az.transAxes, va="top", ha="left",
        color=FG, fontfamily="monospace", fontsize=8.6,
        bbox=dict(boxstyle="round,pad=0.35", facecolor="#0d121a", edgecolor=GRID, alpha=0.9),
    )

    hdr = fig.suptitle("", color=FG, fontsize=13.5, fontweight="bold", y=0.962, fontfamily="monospace")
    sub = fig.text(
        0.5, 0.922,
        f"SOLVER: 3D Rayleigh-Sommerfeld + J₁ Piston (a=4.2 mm) + ISO 9613-1 (1.31 dB/m)  |  37× MA40S4S @ 10.200 mm  |  hex37_emitter.kicad_pcb SHA256:{pcb_hash}",
        color=MUTED, fontsize=9.2, ha="center", fontfamily="monospace",
    )

    # Ping-pong sweep (-15 -> +15 -> -15 deg, 358 frames = 5.97 s @ 60 fps)
    seq = list(range(len(angles))) + list(range(len(angles) - 2, 0, -1))
    cmd = [
        "ffmpeg", "-y", "-f", "rawvideo", "-vcodec", "rawvideo",
        "-pix_fmt", "rgba", "-s", "1920x1080", "-r", "60", "-i", "-",
        "-c:v", "libx264", "-crf", "17", "-preset", "medium",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(OUT_MP4),
    ]
    with open(FFMPEG_LOG, "w") as logf:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=logf)
        try:
            for k, fi in enumerate(seq):
                deg = float(angles[fi])
                ph = (np.rad2deg(K0 * coords_m[:, 0] * math.sin(math.radians(deg))) + 180.0) % 360.0 - 180.0
                sc.set_array(ph)
                im_nom.set_data(xz_nom[fi].T)
                im_mc.set_data(xz_mc[fi].T)
                x_top = math.tan(math.radians(deg))
                ray_nom.set_data([0.0, x_top], [0.01, 1.00])
                ray_mc.set_data([0.0, x_top], [0.01, 1.00])
                ln_nom.set_ydata(nom_cuts[fi])
                ln_mc.set_ydata(mc_cuts[fi])
                v_steer.set_xdata([deg, deg])
                npk, nbw, npsl = nom_stats[fi]
                mpk, mbw, mpsl = mc_stats[fi]
                stats_box.set_text(
                    f"NOM: pk={npk:+5.2f}°  HPBW={nbw:4.2f}°  PSL={npsl:6.2f} dB\n"
                    f"MC : pk={mpk:+5.2f}°  HPBW={mbw:4.2f}°  PSL={mpsl:6.2f} dB  (ΔPSL={mpsl-npsl:+5.2f} dB)"
                )
                hdr.set_text(
                    f"PHONIC AEGIS v5.2-HEX37  |  REGIME B: 1× REAL-TIME RMS STEERING  |  STEER = {deg:+05.1f}°  |  FRAME {k+1:03d}/{len(seq)}"
                )
                fig.canvas.draw()
                rgba = np.asarray(fig.canvas.buffer_rgba())
                if k == 0:
                    assert rgba.shape == (1080, 1920, 4), f"Unexpected canvas shape {rgba.shape}"
                proc.stdin.write(rgba.tobytes())
        finally:
            proc.stdin.close()
            rc = proc.wait()
    plt.close(fig)
    assert rc == 0, f"ffmpeg failed (rc={rc}); check {FFMPEG_LOG}"
    print(f"VIDEO_OK: {OUT_MP4} ({OUT_MP4.stat().st_size/1e6:.2f} MB, {len(seq)} frames) in {time.perf_counter()-t0:.1f} s")

if __name__ == "__main__":
    main()
