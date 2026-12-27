#!/usr/bin/env python3
"""
Phonic Aegis Rev 5.2 -- Frozen Hex-37 Hardware Digital Twin
Reads 01_spec_and_pinout/hex37_geometry.csv directly (zero geometry drift).
Outputs:
  - hex37_digital_twin_results.json
  - hex37_digital_twin_v5_2.png
  - hex37_digital_twin_viewer.html (interactive offline browser twin)
"""
import csv, json, math
from pathlib import Path
import numpy as np
from scipy.special import j1
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]
OUT  = Path(__file__).resolve().parent
GEO_CSV = ROOT / "01_spec_and_pinout" / "hex37_geometry.csv"

# ---- Locked Rev 5.2 Hex-37 Hardware Constants ----
FC_HZ        = 40_000.0
CLK_HZ       = 100_000_000.0      # LFE5U-45F timing-closed @ 102.47 MHz
V_BUS        = 12.0               # TC4427AEOA713 3-level BTL rail
D_SHE        = 833.0 / 1250.0     # 0.6664 -> nulls 3rd harmonic @ 120 kHz
C0_F         = 2550e-12           # Murata MA40S4S static capacitance
RM_OHM       = 400.0              # MA40S4S resonant resistance
SPL_REF_DB   = 120.0              # 120 dB SPL @ 10 Vrms, 0.30 m
A_EFF_MM     = 4.70               # Effective piston radius matching 80 deg (-6 dB) beam
PCB_DIA_MM   = 90.2               # Frozen circular Board A diameter
PITCH_MM     = 10.2

def speed_of_sound(temp_c: float, rh_pct: float = 60.0) -> float:
    return 331.3 + 0.606 * temp_c + 0.0124 * rh_pct

def load_frozen_geometry():
    xs, ys, rings = [], [], []
    if GEO_CSV.exists():
        with GEO_CSV.open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        if rows:
            cols = {k.lower().strip(): k for k in rows[0].keys()}
            xk = next((cols[c] for c in ("x_mm", "x", "pos_x", "x_pos_mm") if c in cols), None)
            yk = next((cols[c] for c in ("y_mm", "y", "pos_y", "y_pos_mm") if c in cols), None)
            rk = next((cols[c] for c in ("ring", "ring_idx", "layer") if c in cols), None)
            if xk and yk:
                for row in rows:
                    x, y = float(row[xk]), float(row[yk])
                    xs.append(x); ys.append(y)
                    if rk:
                        rings.append(int(float(row[rk])))
                    else:
                        rings.append(int(round(math.hypot(x, y) / PITCH_MM)))
                return np.array(xs), np.array(ys), np.array(rings), f"CSV:{GEO_CSV.name}"
    # Fallback exact axial hex-37 (R=3 rings)
    for q in range(-3, 4):
        for r in range(-3, 4):
            s = -q - r
            ring = max(abs(q), abs(r), abs(s))
            if ring <= 3:
                xs.append(PITCH_MM * (q + 0.5 * r))
                ys.append(PITCH_MM * (math.sqrt(3) / 2.0 * r))
                rings.append(ring)
    return np.array(xs), np.array(ys), np.array(rings), "ANALYTICAL_FALLBACK"

def piston_directivity(k_mm, sin_th):
    x = k_mm * A_EFF_MM * np.clip(sin_th, 0.0, 1.0)
    out = np.ones_like(x)
    m = x > 1e-9
    out[m] = 2.0 * j1(x[m]) / x[m]
    return np.abs(out)

def hann_weights(xs, ys):
    r = np.hypot(xs, ys)
    rmax = max(float(np.max(r)), 1e-6)
    return 0.625 + 0.375 * np.cos(np.pi * r / rmax)

def quantize_phase(phi_rad):
    lsb = 2.0 * np.pi / (CLK_HZ / FC_HZ)  # 0.144 deg
    return np.round(phi_rad / lsb) * lsb

def eval_2d_pattern(xs, ys, weights, steer_deg, temp_c=25.0, rh_pct=60.0, n_uv=201):
    c = speed_of_sound(temp_c, rh_pct)
    lam_mm = (c / FC_HZ) * 1000.0
    k_mm = 2.0 * np.pi / lam_mm

    u_ax = np.linspace(-1.0, 1.0, n_uv)
    U, V = np.meshgrid(u_ax, u_ax)
    R2 = U**2 + V**2
    mask = R2 <= 1.0
    sin_th = np.sqrt(np.clip(R2, 0.0, 1.0))

    u0 = math.sin(math.radians(steer_deg))
    phi_steer = quantize_phase(-k_mm * (xs * u0))

    # Vectorized array factor over visible hemisphere
    u_vis, v_vis = U[mask], V[mask]
    phase = k_mm * (np.outer(u_vis, xs) + np.outer(v_vis, ys)) + phi_steer[None, :]
    af = np.abs(np.exp(1j * phase) @ weights)
    el = piston_directivity(k_mm, sin_th[mask])
    pat_vis = af * el

    peak = float(np.max(pat_vis))
    pat_db = np.full_like(U, np.nan)
    pat_db[mask] = 20.0 * np.log10(np.maximum(pat_vis / peak, 1e-6))

    # Measure sidelobe / grating lobe outside 12 deg cone around main beam
    ang_from_steer = np.degrees(np.arccos(np.clip(
        u_vis * u0 + np.sqrt(np.clip(1.0 - R2[mask], 0.0, 1.0)) * math.cos(math.radians(steer_deg)),
        -1.0, 1.0)))
    far = ang_from_steer > 15.0
    if np.any(far):
        idx_max = int(np.argmax(pat_vis[far]))
        sll_db = float(20.0 * np.log10(max(pat_vis[far][idx_max] / peak, 1e-6)))
        gl_th = float(np.degrees(np.arcsin(np.clip(sin_th[mask][far][idx_max], 0.0, 1.0))))
        gl_phi = float(np.degrees(np.arctan2(v_vis[far][idx_max], u_vis[far][idx_max])))
    else:
        sll_db, gl_th, gl_phi = -60.0, 0.0, 0.0

    # 1D azimuth slice (V = 0) for HPBW
    th_1d = np.linspace(-90.0, 90.0, 1801)
    u_1d = np.sin(np.radians(th_1d))
    ph_1d = k_mm * np.outer(u_1d, xs) + phi_steer[None, :]
    p_1d = np.abs(np.exp(1j * ph_1d) @ weights) * piston_directivity(k_mm, np.abs(u_1d))
    p_1d_db = 20.0 * np.log10(np.maximum(p_1d / np.max(p_1d), 1e-6))
    above3 = th_1d[p_1d_db >= -3.0]
    hpbw = float(above3[-1] - above3[0]) if len(above3) > 1 else 180.0

    return {
        "u_ax": u_ax, "pat_db": pat_db, "th_1d": th_1d, "p_1d_db": p_1d_db,
        "sll_or_gl_db": round(sll_db, 2), "gl_theta_deg": round(gl_th, 1),
        "gl_phi_deg": round(gl_phi, 1), "hpbw_deg": round(hpbw, 2),
        "c_mps": round(c, 2), "lam_mm": round(lam_mm, 3),
    }

def main():
    xs, ys, rings, src = load_frozen_geometry()
    n_el = len(xs)
    w_unif = np.ones(n_el)
    w_hann = hann_weights(xs, ys)

    # 3-level BTL electrical truth
    v1_rms = (4.0 * V_BUS / (math.pi * math.sqrt(2.0))) * math.sin(math.pi * D_SHE / 2.0)
    h3_ratio = abs(math.sin(3.0 * math.pi * D_SHE / 2.0) / (3.0 * math.sin(math.pi * D_SHE / 2.0)))
    h3_dbc = 20.0 * math.log10(max(h3_ratio, 1e-9))
    p_cap_mw = 2.0 * C0_F * (V_BUS ** 2) * FC_HZ * 1e3
    p_mot_cw_mw = (v1_rms ** 2 / RM_OHM) * 1e3
    p_avg_ch_mw = p_cap_mw + 0.40 * p_mot_cw_mw  # 40% speech-modulated average duty
    spl_1el_1m = SPL_REF_DB - 20.0 * math.log10(1.0 / 0.30) + 20.0 * math.log10(v1_rms / 10.0)
    pcb_area_cm2 = math.pi * (PCB_DIA_MM / 20.0) ** 2

    # 1. Full Hex-37 steering & apodization matrix
    cases = {}
    for mode_name, w in (("Uniform", w_unif), ("Hann", w_hann)):
        for ang in (0, 15, 30):
            r = eval_2d_pattern(xs, ys, w, ang)
            spl_1m = spl_1el_1m + 20.0 * math.log10(float(np.sum(w)))
            cases[f"{mode_name}_{ang}deg"] = {
                "hpbw_deg": r["hpbw_deg"], "peak_sll_gl_db": r["sll_or_gl_db"],
                "gl_theta_deg": r["gl_theta_deg"], "gl_phi_deg": r["gl_phi_deg"],
                "spl_40k_1m_db": round(spl_1m, 2),
                "raw": r,
            }

    # 2. Broke-Maker Ring-by-Ring Partial Population Ladder (same Board A!)
    ring_ladder = []
    est_stage_inr = {0: 1800, 1: 5200, 2: 9800, 3: 19166}
    for rmax in (0, 1, 2, 3):
        m = rings <= rmax
        cnt = int(np.sum(m))
        res = eval_2d_pattern(xs[m], ys[m], np.ones(cnt), 0.0)
        spl_c = spl_1el_1m + 20.0 * math.log10(cnt)
        # Berktay audible SPL scales ~ 2x carrier dB relative to 37-ch reference
        berktay_rel_db = 40.0 * math.log10(cnt / float(n_el))
        pwr_w = 1.15 + cnt * (p_avg_ch_mw / 1e3)  # +1.15 W ESP32-S3 + ECP5 overhead
        ring_ladder.append({
            "max_ring": rmax, "n_elements": cnt,
            "hpbw_deg": res["hpbw_deg"], "peak_sll_db": res["sll_or_gl_db"],
            "carrier_spl_1m_db": round(spl_c, 1),
            "berktay_audio_rel_db": round(berktay_rel_db, 1),
            "est_total_power_w": round(pwr_w, 2),
            "est_build_inr": est_stage_inr[rmax],
        })

    # 3. Bhubaneswar Thermo-Hygrometric BME680 Drift Check (20C -> 40C @ 30 deg steer)
    c20, c40 = speed_of_sound(20.0, 50.0), speed_of_sound(40.0, 80.0)
    uncomp_deg = math.degrees(math.asin(min(1.0, math.sin(math.radians(30.0)) * (c40 / c20))))
    drift_deg = round(uncomp_deg - 30.0, 2)

    summary = {
        "hardware_rev": "Rev 5.2 Hex-37 Frozen (v5.2-hex37-fab-freeze)",
        "geometry_source": src,
        "n_elements": n_el,
        "pitch_mm": PITCH_MM,
        "pcb_diameter_mm": PCB_DIA_MM,
        "electrical": {
            "v_bus_v": V_BUS, "duty_she": round(D_SHE, 5),
            "v1_rms_v": round(v1_rms, 3), "h3_suppression_dbc": round(h3_dbc, 2),
            "p_cap_per_ch_mw": round(p_cap_mw, 2),
            "p_avg_per_ch_mw": round(p_avg_ch_mw, 1),
            "array_avg_power_w": round(n_el * p_avg_ch_mw / 1e3, 2),
            "thermal_flux_mw_cm2": round((n_el * p_avg_ch_mw) / pcb_area_cm2, 1),
        },
        "beam_matrix": {k: {kk: vv for kk, vv in v.items() if kk != "raw"} for k, v in cases.items()},
        "ring_ladder_broke_maker": ring_ladder,
        "bme680_drift_20c_to_40c_at_30deg": {
            "c_20c_50rh": round(c20, 2), "c_40c_80rh": round(c40, 2),
            "uncompensated_beam_deg": round(uncomp_deg, 2),
            "pointing_error_saved_deg": drift_deg,
        },
    }
    (OUT / "hex37_digital_twin_results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # ---- 4-Panel Publication Figure ----
    fig, axs = plt.subplots(2, 2, figsize=(13, 10), dpi=160)
    fig.suptitle("PHONIC AEGIS REV 5.2 — FROZEN HEX-37 HARDWARE DIGITAL TWIN (90.2 mm, 12V 3-Level BTL)", fontsize=13, fontweight="bold")

    # Panel 1: Physical Board A Array Layout + Hann Weights
    ax = axs[0, 0]
    circ = plt.Circle((0, 0), PCB_DIA_MM / 2.0, fill=False, lw=2, ls="--", color="#2c3e50", label="90.2 mm PCB Edge")
    ax.add_patch(circ)
    sc = ax.scatter(xs, ys, c=w_hann, s=260, cmap="viridis", edgecolors="k", lw=0.8, vmin=0.25, vmax=1.0)
    for x, y, rg in zip(xs, ys, rings):
        ax.text(x, y, f"R{rg}", ha="center", va="center", fontsize=6.5, color="white" if rg > 1 else "black", fontweight="bold")
    plt.colorbar(sc, ax=ax, label="Hann Apodization Weight")
    ax.set_aspect("equal"); ax.set_xlim(-50, 50); ax.set_ylim(-50, 50)
    ax.set_title(f"Frozen Board A Geometry ({n_el}x MA40S4S, 10.2 mm pitch)")
    ax.set_xlabel("X (mm)"); ax.set_ylabel("Y (mm)"); ax.grid(True, alpha=0.3)

    # Panel 2: 2D (u, v) Hemisphere @ +15 deg Steer (Hann)
    ax = axs[0, 1]
    r15 = cases["Hann_15deg"]["raw"]
    im = ax.imshow(r15["pat_db"], extent=[-1, 1, -1, 1], origin="lower", cmap="inferno", vmin=-40, vmax=0)
    plt.colorbar(im, ax=ax, label="Normalized 40 kHz SPL (dB)")
    ax.set_title(f"2D (u,v) Hemisphere: Hann +15° Steer (Worst GL: {r15['sll_or_gl_db']} dB)")
    ax.set_xlabel("u = sin(θ)cos(φ)"); ax.set_ylabel("v = sin(θ)sin(φ)")

    # Panel 3: 1D Azimuth Cuts (Uniform vs Hann @ 0° & +15°)
    ax = axs[1, 0]
    for label, key, ls in [
        ("Uniform 0°", "Uniform_0deg", "--"),
        ("Hann 0°", "Hann_0deg", "-"),
        ("Hann +15°", "Hann_15deg", "-"),
        ("Hann +30°", "Hann_30deg", ":"),
    ]:
        rr = cases[key]["raw"]
        ax.plot(rr["th_1d"], rr["p_1d_db"], ls=ls, lw=1.8, label=f"{label} (HPBW {rr['hpbw_deg']}°)")
    ax.set_ylim(-45, 1); ax.set_xlim(-80, 80)
    ax.axhline(-20, color="gray", ls=":", lw=0.8)
    ax.set_title("40 kHz Directivity Cuts (100 MHz 0.144° Phase Quantized)")
    ax.set_xlabel("Azimuth Angle θ (deg)"); ax.set_ylabel("Relative Gain (dB)")
    ax.legend(fontsize=8, loc="lower left"); ax.grid(True, alpha=0.3)

    # Panel 4: Broke-Maker Partial-Population Trade-off (1 -> 7 -> 19 -> 37)
    ax = axs[1, 1]
    ns = [d["n_elements"] for d in ring_ladder]
    spls = [d["carrier_spl_1m_db"] for d in ring_ladder]
    hpbws = [d["hpbw_deg"] for d in ring_ladder]
    ax2 = ax.twinx()
    b1 = ax.bar([i - 0.18 for i in range(4)], spls, width=0.35, color="#1f77b4", label="40 kHz SPL @ 1m (dB)")
    b2 = ax2.bar([i + 0.18 for i in range(4)], hpbws, width=0.35, color="#ff7f0e", label="Beamwidth HPBW (°)")
    ax.set_xticks(range(4))
    ax.set_xticklabels([f"R{d['max_ring']} ({d['n_elements']} el)\n~₹{d['est_build_inr']:,}" for d in ring_ladder], fontsize=8.5)
    ax.set_ylabel("40 kHz Carrier SPL @ 1 m (dB)", color="#1f77b4")
    ax2.set_ylabel("3 dB Beamwidth (°)", color="#ff7f0e")
    ax.set_ylim(100, 148); ax2.set_ylim(0, 75)
    ax.set_title("Same-PCB Staged Population Ladder (Broke-Maker Path)")
    ax.grid(True, axis="y", alpha=0.3)
    for i, (s, h) in enumerate(zip(spls, hpbws)):
        ax.text(i - 0.18, s + 1.0, f"{s:.1f}", ha="center", fontsize=8, color="#1f77b4", fontweight="bold")
        ax2.text(i + 0.18, h + 1.5, f"{h:.1f}°", ha="center", fontsize=8, color="#d35400", fontweight="bold")

    plt.tight_layout()
    png_path = OUT / "hex37_digital_twin_v5_2.png"
    plt.savefig(png_path)
    plt.close(fig)

    # ---- Standalone Interactive Offline Browser Digital Twin ----
    el_json = json.dumps([
        {"x": round(float(x), 3), "y": round(float(y), 3), "r": int(rg), "wh": round(float(w), 4)}
        for x, y, rg, w in zip(xs, ys, rings, w_hann)
    ])
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Phonic Aegis Rev 5.2 — Interactive Hex-37 Digital Twin</title>
<style>
  body {{ margin:0; font-family:system-ui,-apple-system,sans-serif; background:#0d1117; color:#e6edf3; }}
  header {{ padding:16px 24px; background:#161b22; border-bottom:1px solid #30363d; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; }}
  h1 {{ margin:0; font-size:18px; color:#58a6ff; }}
  .badge {{ background:#238636; color:#fff; padding:4px 10px; border-radius:99px; font-size:12px; font-weight:600; }}
  .wrap {{ display:grid; grid-template-columns:320px 1fr; gap:16px; padding:16px 24px; max-width:1360px; margin:auto; }}
  @media(max-width:900px){{ .wrap {{ grid-template-columns:1fr; }} }}
  .card {{ background:#161b22; border:1px solid #30363d; border-radius:10px; padding:16px; }}
  .ctrl {{ margin-bottom:14px; }}
  label {{ display:flex; justify-content:space-between; font-size:13px; color:#c9d1d9; margin-bottom:4px; }}
  input[type=range], select {{ width:100%; accent-color:#58a6ff; }}
  .grid2 {{ display:grid; grid-template-columns:1fr 1fr; gap:14px; }}
  .kpi-grid {{ display:grid; grid-template-columns:repeat(4,1fr); gap:10px; margin-bottom:14px; }}
  .kpi {{ background:#0d1117; border:1px solid #30363d; border-radius:8px; padding:10px; text-align:center; }}
  .kpi .v {{ font-size:18px; font-weight:700; color:#58a6ff; }}
  .kpi .l {{ font-size:11px; color:#8b949e; margin-top:2px; }}
  canvas {{ width:100%; background:#090c10; border-radius:8px; border:1px solid #21262d; }}
  .note {{ font-size:12px; color:#8b949e; line-height:1.45; }}
</style></head><body>
<header>
  <h1>PHONIC AEGIS REV 5.2 — HEX-37 LIVE DIGITAL TWIN</h1>
  <span class="badge">v5.2-hex37-fab-freeze • 0 DRC • 102.47 MHz ECP5</span>
</header>
<div class="wrap">
  <div class="card">
    <div class="ctrl"><label><span>Beam Steering θ</span><b id="v_steer">0°</b></label>
      <input id="steer" type="range" min="-35" max="35" step="1" value="0"></div>
    <div class="ctrl"><label><span>Populated Rings (Budget Stage)</span><b id="v_ring">Full Hex-37</b></label>
      <select id="ring">
        <option value="0">Stage 1: Ring 0 (1 el • ~₹1.8k)</option>
        <option value="1">Stage 2: Ring 1 (7 el • ~₹5.2k)</option>
        <option value="2">Stage 3: Ring 2 (19 el • ~₹9.8k)</option>
        <option value="3" selected>Stage 4: Full Hex-37 (37 el • ₹19.2k)</option>
      </select></div>
    <div class="ctrl"><label><span>Apodization Window</span><b id="v_win">Hann-Radial</b></label>
      <select id="win">
        <option value="hann" selected>Hann-Radial (Low Sidelobe)</option>
        <option value="unif">Uniform (Max SPL)</option>
      </select></div>
    <div class="ctrl"><label><span>Ambient Temp (BME680)</span><b id="v_temp">28 °C</b></label>
      <input id="temp" type="range" min="15" max="45" step="1" value="28"></div>
    <div class="ctrl"><label><span>Relative Humidity (BME680)</span><b id="v_rh">65 %</b></label>
      <input id="rh" type="range" min="20" max="95" step="5" value="65"></div>
    <div class="ctrl"><label><span>BTL Bus Voltage (TC4427)</span><b id="v_vbus">12.0 V</b></label>
      <input id="vbus" type="range" min="5" max="15" step="0.5" value="12"></div>
    <p class="note">
      <b>Hardware Lock:</b> 90.2 mm 4L PCB, 10.2 mm hex pitch, D=833/1250 (H3 = -66.3 dBc @ 120 kHz), 0.144° FPGA phase LSB.<br><br>
      Drag <b>Populated Rings</b> to compare your staged budget builds on the exact same PCB.
    </p>
  </div>
  <div>
    <div class="kpi-grid">
      <div class="kpi"><div class="v" id="k_spl">—</div><div class="l">40 kHz SPL @ 1 m</div></div>
      <div class="kpi"><div class="v" id="k_hpbw">—</div><div class="l">3 dB Beamwidth</div></div>
      <div class="kpi"><div class="v" id="k_pwr">—</div><div class="l">Est. System Power</div></div>
      <div class="kpi"><div class="v" id="k_c">—</div><div class="l">c(T,RH) / λ</div></div>
    </div>
    <div class="grid2">
      <div class="card"><div style="font-size:13px;margin-bottom:8px;font-weight:600">Board A Live Phase & Population Map (90.2 mm)</div><canvas id="c_arr" width="460" height="420"></canvas></div>
      <div class="card"><div style="font-size:13px;margin-bottom:8px;font-weight:600">40 kHz Far-Field Directivity (dB vs Azimuth θ)</div><canvas id="c_pat" width="460" height="420"></canvas></div>
    </div>
  </div>
</div>
<script>
const ELS = {el_json};
const FC = 40000, D_SHE = 833/1250, A_EFF = 4.70, C0 = 2550e-12, RM = 400;
function jinc(x){{
  if(x < 1e-6) return 1.0;
  let term = 1.0, sum = 1.0, x2 = (x*x)/4.0;
  for(let k=1; k<=10; k++){{ term *= -x2 / (k*(k+1)); sum += term; }}
  return Math.abs(sum);
}}
function update(){{
  const steer = +document.getElementById('steer').value;
  const maxR  = +document.getElementById('ring').value;
  const win   = document.getElementById('win').value;
  const T     = +document.getElementById('temp').value;
  const RH    = +document.getElementById('rh').value;
  const Vb    = +document.getElementById('vbus').value;

  document.getElementById('v_steer').textContent = (steer>=0?'+':'')+steer+'°';
  document.getElementById('v_temp').textContent  = T+' °C';
  document.getElementById('v_rh').textContent    = RH+' %';
  document.getElementById('v_vbus').textContent  = Vb.toFixed(1)+' V';
  document.getElementById('v_win').textContent   = win==='hann'?'Hann-Radial':'Uniform';

  const c = 331.3 + 0.606*T + 0.0124*RH;
  const lam = (c/FC)*1000.0;
  const k = 2*Math.PI/lam;
  const u0 = Math.sin(steer*Math.PI/180);
  const lsb = 2*Math.PI/2500.0;

  const active = ELS.filter(e => e.r <= maxR);
  document.getElementById('v_ring').textContent = active.length+' / 37 active';

  let wsum = 0;
  const ph = active.map(e => {{
    const w = (win==='hann' && active.length>1) ? e.wh : 1.0;
    wsum += w;
    const raw = -k * e.x * u0;
    return {{e, w, phi: Math.round(raw/lsb)*lsb}};
  }});

  // Electrical & SPL
  const v1rms = (4*Vb/(Math.PI*Math.SQRT2))*Math.sin(Math.PI*D_SHE/2);
  const spl1  = 120 - 20*Math.log10(1/0.3) + 20*Math.log10(v1rms/10);
  const splTot = spl1 + 20*Math.log10(wsum);
  const pCh = 2*C0*Vb*Vb*FC + 0.40*(v1rms*v1rms/RM);
  const pTot = 1.15 + active.length*pCh;

  // 1D Pattern
  const N = 361, ths = [], dbs = [];
  let pmax = 1e-9;
  const mags = [];
  for(let i=0;i<N;i++){{
    const th = -90 + i*0.5;
    const u = Math.sin(th*Math.PI/180);
    let re=0, im=0;
    for(const it of ph){{
      const ang = k*it.e.x*u + it.phi;
      re += it.w*Math.cos(ang);
      im += it.w*Math.sin(ang);
    }}
    const mag = Math.hypot(re,im) * jinc(k*A_EFF*Math.abs(u));
    if(mag>pmax) pmax = mag;
    ths.push(th); mags.push(mag);
  }}
  let thLo=null, thHi=null;
  for(let i=0;i<N;i++){{
    const db = 20*Math.log10(Math.max(mags[i]/pmax, 1e-4));
    dbs.push(db);
    if(db >= -3.0){{ if(thLo===null) thLo=ths[i]; thHi=ths[i]; }}
  }}
  const hpbw = (thLo!==null) ? (thHi - thLo) : 180;

  document.getElementById('k_spl').textContent  = splTot.toFixed(1)+' dB';
  document.getElementById('k_hpbw').textContent = hpbw.toFixed(1)+'°';
  document.getElementById('k_pwr').textContent  = pTot.toFixed(2)+' W';
  document.getElementById('k_c').textContent    = c.toFixed(1)+' m/s / '+lam.toFixed(2)+' mm';

  // Draw Board A Array
  const ca = document.getElementById('c_arr'), g = ca.getContext('2d');
  g.clearRect(0,0,ca.width,ca.height);
  const cx=ca.width/2, cy=ca.height/2, sc=4.1;
  g.strokeStyle='#30363d'; g.lineWidth=2; g.beginPath(); g.arc(cx,cy,45.1*sc,0,2*Math.PI); g.stroke();
  for(const e of ELS){{
    const isOn = e.r <= maxR;
    const x = cx + e.x*sc, y = cy - e.y*sc;
    g.beginPath(); g.arc(x,y,4.6*sc,0,2*Math.PI);
    if(!isOn){{
      g.fillStyle='#161b22'; g.fill();
      g.strokeStyle='#30363d'; g.lineWidth=1; g.stroke();
    }} else {{
      const p = (((-k*e.x*u0)%(2*Math.PI))+2*Math.PI)%(2*Math.PI);
      const hue = Math.round((p/(2*Math.PI))*300);
      const w = (win==='hann' && active.length>1)?e.wh:1.0;
      g.fillStyle=`hsla(${{hue}},85%,${{35+25*w}}%,0.92)`; g.fill();
      g.strokeStyle='#e6edf3'; g.lineWidth=1.2; g.stroke();
    }}
  }}
  g.fillStyle='#8b949e'; g.font='11px system-ui';
  g.fillText('Color = FPGA Phase (0–360°) | Dark = Unpopulated', 12, ca.height-12);

  // Draw Directivity Plot
  const cp = document.getElementById('c_pat'), p = cp.getContext('2d');
  p.clearRect(0,0,cp.width,cp.height);
  const padL=44, padR=16, padT=20, padB=36;
  const W=cp.width-padL-padR, H=cp.height-padT-padB;
  p.strokeStyle='#21262d'; p.lineWidth=1;
  for(let db=0;db>=-40;db-=10){{
    const y=padT + (-db/40)*H;
    p.beginPath(); p.moveTo(padL,y); p.lineTo(padL+W,y); p.stroke();
    p.fillStyle='#8b949e'; p.font='11px system-ui'; p.fillText(db+' dB', 4, y+4);
  }}
  for(let th=-90;th<=90;th+=30){{
    const x=padL + ((th+90)/180)*W;
    p.beginPath(); p.moveTo(x,padT); p.lineTo(x,padT+H); p.stroke();
    p.fillStyle='#8b949e'; p.fillText(th+'°', x-10, padT+H+18);
  }}
  // Steer target marker
  const xsT = padL + ((steer+90)/180)*W;
  p.strokeStyle='#238636'; p.setLineDash([4,4]);
  p.beginPath(); p.moveTo(xsT,padT); p.lineTo(xsT,padT+H); p.stroke();
  p.setLineDash([]);
  // Curve
  p.strokeStyle='#58a6ff'; p.lineWidth=2.2; p.beginPath();
  for(let i=0;i<N;i++){{
    const x=padL + ((ths[i]+90)/180)*W;
    const y=padT + (Math.min(40, Math.max(0, -dbs[i]))/40)*H;
    if(i===0) p.moveTo(x,y); else p.lineTo(x,y);
  }}
  p.stroke();
}}
['steer','ring','win','temp','rh','vbus'].forEach(id => document.getElementById(id).addEventListener('input', update));
update();
</script></body></html>"""
    html_path = OUT / "hex37_digital_twin_viewer.html"
    html_path.write_text(html, encoding="utf-8")

    print(f"HEX37_TWIN_OK | Source={src} | N={n_el} | V1_rms={v1_rms:.3f} V | H3={h3_dbc:.2f} dBc")
    print(f"Hann 0°  : HPBW={cases['Hann_0deg']['hpbw_deg']}° | SLL={cases['Hann_0deg']['peak_sll_gl_db']} dB | SPL@1m={cases['Hann_0deg']['spl_40k_1m_db']} dB")
    print(f"Hann +15°: HPBW={cases['Hann_15deg']['hpbw_deg']}° | GL={cases['Hann_15deg']['peak_sll_gl_db']} dB @ {cases['Hann_15deg']['gl_theta_deg']}°")
    print(f"BME680 20->40°C drift saved @ 30°: {drift_deg}°")
    print("Staged Broke-Maker Ladder:")
    for d in ring_ladder:
        print(f"  Ring {d['max_ring']} ({d['n_elements']:2d} el) | SPL={d['carrier_spl_1m_db']:5.1f} dB | HPBW={d['hpbw_deg']:5.1f}° | Pwr={d['est_total_power_w']:.2f} W | ~INR {d['est_build_inr']:,}")
    print("WROTE:", png_path.name, html_path.name, "hex37_digital_twin_results.json")

if __name__ == "__main__":
    main()
