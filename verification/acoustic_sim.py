import cmath
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

import pcbnew

ROOT = Path(__file__).resolve().parent.parent
PCB_FILE = ROOT / "phonic_aegis_v4_1.kicad_pcb"
OUT_JSON = ROOT / "verification" / "results" / "acoustic_metrics.json"
OUT_HTML = ROOT / "docs" / "acoustic_sim.html"

# Physical constants (40 kHz ultrasonic transducers in air at 20 C)
FREQ_HZ = 40_000.0
C_AIR = 343.2  # m/s
LAMBDA_MM = (C_AIR / FREQ_HZ) * 1000.0  # 8.58 mm
K_MM = 2.0 * math.pi / LAMBDA_MM  # rad/mm
PISTON_RADIUS_MM = 8.0  # TCT40-16T 16 mm outer diameter
# Calibrated single-element reference: ~115 dB SPL @ 300 mm for 10 Vrms (~12.6 Vpk drive)
SINGLE_ELEM_P1M_PA = 10 ** ((115.0 - 94.0) / 20.0) * 0.30 * (12.6 / 14.14)


def bessel_j1_over_x(x):
    """Returns 2*J1(x)/x (baffled circular piston directivity factor)."""
    ax = abs(x)
    if ax < 1e-6:
        return 1.0 - (x * x) / 8.0
    # 2*J1(x)/x = sum_{m=0}^inf (-1)^m / (m! * (m+1)!) * (x/2)^(2m)
    term = 1.0
    total = 1.0
    half_x2 = 0.25 * x * x
    for m in range(1, 28):
        term *= -half_x2 / (m * (m + 1))
        total += term
        if abs(term) < 1e-15:
            break
    return total


def extract_transducers():
    if not PCB_FILE.exists():
        print(f"[FAIL] PCB file not found: {PCB_FILE}")
        sys.exit(1)

    board = pcbnew.LoadBoard(str(PCB_FILE))
    elements = []

    for fp in board.GetFootprints():
        ref = fp.GetReference().strip()
        m = re.fullmatch(r"TCT(\d+)", ref)
        if not m:
            continue
        idx = int(m.group(1))
        pos = fp.GetPosition()
        x_mm = pcbnew.ToMM(pos.x)
        y_mm = -pcbnew.ToMM(pos.y)  # Convert KiCad Y-down to standard Cartesian Y-up

        ch_net = "UNASSIGNED"
        for pad in fp.Pads():
            net = pad.GetNetname().strip()
            if net and net.upper() != "GND":
                ch_net = net
                break

        ch_m = re.search(r"CH(\d+)", ch_net)
        ch_idx = int(ch_m.group(1)) if ch_m else -1
        elements.append(
            {
                "ref": ref,
                "index": idx,
                "pcb_x_mm": round(x_mm, 4),
                "pcb_y_mm": round(y_mm, 4),
                "net": ch_net,
                "channel": ch_idx,
            }
        )

    elements.sort(key=lambda e: e["index"])
    if len(elements) != 32:
        print(f"[WARN] Expected 32 TCT elements, found {len(elements)}")

    cx = sum(e["pcb_x_mm"] for e in elements) / len(elements)
    cy = sum(e["pcb_y_mm"] for e in elements) / len(elements)
    for e in elements:
        e["x_mm"] = round(e["pcb_x_mm"] - cx, 4)
        e["y_mm"] = round(e["pcb_y_mm"] - cy, 4)

    return elements, (cx, cy)


def compute_array_geometry(elements):
    xs = sorted(set(round(e["x_mm"], 2) for e in elements))
    ys = sorted(set(round(e["y_mm"], 2) for e in elements))
    dx_list = [round(xs[i + 1] - xs[i], 3) for i in range(len(xs) - 1) if xs[i + 1] - xs[i] > 1.0]
    dy_list = [round(ys[i + 1] - ys[i], 3) for i in range(len(ys) - 1) if ys[i + 1] - ys[i] > 1.0]
    pitch_x = min(dx_list) if dx_list else 0.0
    pitch_y = min(dy_list) if dy_list else 0.0
    span_x = max(xs) - min(xs)
    span_y = max(ys) - min(ys)

    channels = defaultdict(list)
    for e in elements:
        channels[e["channel"]].append(e["ref"])

    return {
        "count": len(elements),
        "cols": len(xs),
        "rows": len(ys),
        "pitch_x_mm": pitch_x,
        "pitch_y_mm": pitch_y,
        "pitch_x_lambda": round(pitch_x / LAMBDA_MM, 3),
        "pitch_y_lambda": round(pitch_y / LAMBDA_MM, 3),
        "aperture_x_mm": round(span_x, 2),
        "aperture_y_mm": round(span_y, 2),
        "channels": {f"CH{k}": v for k, v in sorted(channels.items())},
    }


def compute_weights(elements, focus_xyz, grouped=True):
    fx, fy, fz = focus_xyz
    ideal_w = []
    for e in elements:
        r = math.hypot(math.hypot(fx - e["x_mm"], fy - e["y_mm"]), fz)
        # Conjugate phase to align arrival at focus_xyz
        ideal_w.append(cmath.exp(1j * K_MM * r))

    if not grouped:
        return ideal_w

    # Hardware constraint: 4 elements share one electrical channel phase
    ch_sum = defaultdict(complex)
    for e, w in zip(elements, ideal_w):
        ch_sum[e["channel"]] += w

    grouped_w = []
    for e in elements:
        s = ch_sum[e["channel"]]
        phi = cmath.phase(s) if abs(s) > 1e-12 else 0.0
        grouped_w.append(cmath.exp(1j * phi))
    return grouped_w


def field_at_point(elements, weights, pt_xyz, use_directivity=True):
    px, py, pz = pt_xyz
    p_total = 0j
    for e, w in zip(elements, weights):
        dx = px - e["x_mm"]
        dy = py - e["y_mm"]
        rho = math.hypot(dx, dy)
        r = math.hypot(rho, pz)
        sin_theta = rho / r if r > 1e-9 else 0.0
        dir_factor = bessel_j1_over_x(K_MM * PISTON_RADIUS_MM * sin_theta) if use_directivity else 1.0
        # Reference amplitude scaled to 1 meter
        amp = SINGLE_ELEM_P1M_PA * (1000.0 / max(r, 1.0)) * dir_factor
        p_total += amp * w * cmath.exp(-1j * K_MM * r)
    return abs(p_total)


def pa_to_spl(pa):
    return 20.0 * math.log10(max(pa, 1e-12) / 20e-6)


def analyze_angular_cut(elements, steer_deg, z_mm=150.0, axis="x", grouped=True):
    rad = math.radians(steer_deg)
    fx = z_mm * math.tan(rad) if axis == "x" else 0.0
    fy = z_mm * math.tan(rad) if axis == "y" else 0.0
    weights = compute_weights(elements, (fx, fy, z_mm), grouped=grouped)

    angles = [round(-75.0 + 0.5 * i, 1) for i in range(301)]
    spls = []
    for ang in angles:
        r_ang = math.radians(ang)
        px = z_mm * math.tan(r_ang) if axis == "x" else 0.0
        py = z_mm * math.tan(r_ang) if axis == "y" else 0.0
        # Evaluate on constant-radius arc R = z_mm so 1/R spreading doesn't skew angular sidelobes
        arc_x = z_mm * math.sin(r_ang) if axis == "x" else 0.0
        arc_y = z_mm * math.sin(r_ang) if axis == "y" else 0.0
        arc_z = z_mm * math.cos(r_ang)
        spls.append(pa_to_spl(field_at_point(elements, weights, (arc_x, arc_y, arc_z), use_directivity=True)))

    # Locate main lobe peak nearest steer_deg
    best_i = min(range(len(angles)), key=lambda i: abs(angles[i] - steer_deg))
    # Walk uphill locally to exact peak
    while best_i > 0 and spls[best_i - 1] > spls[best_i]:
        best_i -= 1
    while best_i < len(spls) - 1 and spls[best_i + 1] > spls[best_i]:
        best_i += 1

    peak_ang = angles[best_i]
    peak_spl = spls[best_i]

    # -3 dB beamwidth
    left_i = best_i
    while left_i > 0 and spls[left_i] >= peak_spl - 3.0:
        left_i -= 1
    right_i = best_i
    while right_i < len(spls) - 1 and spls[right_i] >= peak_spl - 3.0:
        right_i += 1
    hpbw = round(angles[right_i] - angles[left_i], 2)

    # Find all local maxima outside mainlobe null-to-null region
    l_null = left_i
    while l_null > 1 and spls[l_null - 1] < spls[l_null]:
        l_null -= 1
    r_null = right_i
    while r_null < len(spls) - 2 and spls[r_null + 1] < spls[r_null]:
        r_null += 1

    lobes = []
    for i in range(1, len(spls) - 1):
        if l_null <= i <= r_null:
            continue
        if spls[i] >= spls[i - 1] and spls[i] > spls[i + 1]:
            lobes.append((spls[i], angles[i]))
    lobes.sort(reverse=True)

    max_sidelobe_spl, max_sidelobe_ang = lobes[0] if lobes else (peak_spl - 40.0, 0.0)
    psll_db = round(max_sidelobe_spl - peak_spl, 2)

    return {
        "target_deg": steer_deg,
        "actual_peak_deg": peak_ang,
        "squint_deg": round(peak_ang - steer_deg, 2),
        "peak_spl_db": round(peak_spl, 2),
        "hpbw_deg": hpbw,
        "psll_db": psll_db,
        "highest_lobe_deg": max_sidelobe_ang,
        "angles": angles,
        "spls": [round(v, 2) for v in spls],
    }


def write_interactive_html(elements, geom, sweep_grouped, sweep_ideal):
    OUT_HTML.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {
            "elements": elements,
            "geom": geom,
            "freq_hz": FREQ_HZ,
            "c_air": C_AIR,
            "piston_radius_mm": PISTON_RADIUS_MM,
            "p1m_pa": SINGLE_ELEM_P1M_PA,
            "broadside_grouped": sweep_grouped[0],
            "broadside_ideal": sweep_ideal[0],
        }
    )

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Phonic Aegis v4.1 — 3D Acoustic Beam & Grating-Lobe Simulator</title>
<style>
  :root {{
    --bg: #0b0f17; --card: #131a27; --border: #233047;
    --text: #e2e8f0; --muted: #94a3b8; --accent: #38bdf8; --ok: #34d399; --warn: #fbbf24;
  }}
  * {{ box-sizing: border-box; font-family: 'Segoe UI', system-ui, sans-serif; }}
  body {{ margin: 0; padding: 20px; background: var(--bg); color: var(--text); }}
  h1 {{ margin: 0 0 4px; font-size: 1.4rem; color: #f8fafc; }}
  .sub {{ color: var(--muted); font-size: 0.9rem; margin-bottom: 18px; }}
  .grid {{ display: grid; grid-template-columns: 320px 1fr 1fr; gap: 16px; }}
  .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 16px; }}
  .card h2 {{ margin: 0 0 12px; font-size: 1rem; color: var(--accent); }}
  label {{ display: flex; justify-content: space-between; font-size: 0.85rem; margin: 10px 0 4px; color: var(--muted); }}
  label span {{ color: #f8fafc; font-weight: 600; font-variant-numeric: tabular-nums; }}
  input[type=range] {{ width: 100%; accent-color: var(--accent); }}
  .toggles {{ display: flex; flex-direction: column; gap: 8px; margin-top: 14px; font-size: 0.85rem; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 16px; }}
  .kpi {{ background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 12px; }}
  .kpi .lbl {{ font-size: 0.75rem; color: var(--muted); text-transform: uppercase; }}
  .kpi .val {{ font-size: 1.25rem; font-weight: 700; margin-top: 4px; color: var(--ok); }}
  canvas {{ width: 100%; background: #080b12; border: 1px solid var(--border); border-radius: 8px; display: block; }}
  .full-span {{ grid-column: 1 / -1; }}
</style>
</head>
<body>
  <h1>Phonic Aegis v4.1 — 32-Transducer Phased-Array Acoustic Simulator</h1>
  <div class="sub">Exact PCB Footprint Geometry ({geom['cols']}x{geom['rows']} TCT40-16T @ {geom['pitch_x_mm']}x{geom['pitch_y_mm']} mm pitch, {geom['pitch_x_lambda']}&lambda; x {geom['pitch_y_lambda']}&lambda;) &bull; 40.0 kHz Air-Coupled Rayleigh-Sommerfeld Diffraction</div>

  <div class="kpi-grid">
    <div class="kpi"><div class="lbl">Focal Peak SPL</div><div class="val" id="kpiSpl">-- dB</div></div>
    <div class="kpi"><div class="lbl">-3 dB Beamwidth (Az)</div><div class="val" id="kpiHpbw">--&deg;</div></div>
    <div class="kpi"><div class="lbl">Peak Side/Grating Lobe</div><div class="val" id="kpiPsll" style="color:var(--warn)">-- dB</div></div>
    <div class="kpi"><div class="lbl">Theoretical Grating Angle</div><div class="val" id="kpiGrating">--&deg;</div></div>
  </div>

  <div class="grid">
    <div class="card">
      <h2>Beamforming & Array Controls</h2>
      <label>Azimuth Steering (&theta;x) <span id="lblAz">0.0&deg;</span></label>
      <input type="range" id="slAz" min="-35" max="35" step="0.5" value="0">

      <label>Elevation Steering (&theta;y) <span id="lblEl">0.0&deg;</span></label>
      <input type="range" id="slEl" min="-35" max="35" step="0.5" value="0">

      <label>Focal Range (Z) <span id="lblZ">150 mm</span></label>
      <input type="range" id="slZ" min="40" max="350" step="5" value="150">

      <label>Ambient Air Temp <span id="lblT">20 &deg;C</span></label>
      <input type="range" id="slT" min="5" max="40" step="1" value="20">

      <div class="toggles">
        <label style="justify-content:flex-start; gap:8px; cursor:pointer; color:var(--text)">
          <input type="checkbox" id="chkGrouped" checked> Hardware 8-Channel Grouping (4 TCT/ch)
        </label>
        <label style="justify-content:flex-start; gap:8px; cursor:pointer; color:var(--text)">
          <input type="checkbox" id="chkDir" checked> 16 mm Piston Element Directivity D(&theta;)
        </label>
      </div>
    </div>

    <div class="card">
      <h2>PCB Array Phase Map (CH0&ndash;CH7)</h2>
      <canvas id="cvArray" width="440" height="360"></canvas>
    </div>

    <div class="card">
      <h2>2D Focal Plane SPL Heatmap (180&times;180 mm @ Z)</h2>
      <canvas id="cvField" width="440" height="360"></canvas>
    </div>

    <div class="card full-span">
      <h2>Azimuth Directivity & Grating-Lobe Cut (&theta; = -75&deg; to +75&deg; at Constant Range R = Z)</h2>
      <canvas id="cvCut" width="1100" height="270"></canvas>
    </div>
  </div>

<script>
const DATA = {payload};
const CH_COLORS = ['#38bdf8','#34d399','#fbbf24','#f87171','#a78bfa','#fb923c','#2dd4bf','#f472b6'];

function j1OverX(x) {{
  const ax = Math.abs(x);
  if (ax < 1e-6) return 1.0 - (x * x) / 8.0;
  let term = 1.0, sum = 1.0, hx2 = 0.25 * x * x;
  for (let m = 1; m < 26; m++) {{
    term *= -hx2 / (m * (m + 1));
    sum += term;
    if (Math.abs(term) < 1e-14) break;
  }}
  return sum;
}}

function simulate() {{
  const az = parseFloat(document.getElementById('slAz').value);
  const el = parseFloat(document.getElementById('slEl').value);
  const z = parseFloat(document.getElementById('slZ').value);
  const temp = parseFloat(document.getElementById('slT').value);
  const grouped = document.getElementById('chkGrouped').checked;
  const useDir = document.getElementById('chkDir').checked;

  document.getElementById('lblAz').textContent = az.toFixed(1) + '°';
  document.getElementById('lblEl').textContent = el.toFixed(1) + '°';
  document.getElementById('lblZ').textContent = z.toFixed(0) + ' mm';
  document.getElementById('lblT').textContent = temp.toFixed(0) + ' °C';

  const cAir = 331.3 * Math.sqrt(1 + temp / 273.15);
  const lam = (cAir / DATA.freq_hz) * 1000.0;
  const k = (2 * Math.PI) / lam;

  const fx = z * Math.tan(az * Math.PI / 180);
  const fy = z * Math.tan(el * Math.PI / 180);

  // Compute channel/element phases
  const chRe = new Float64Array(8), chIm = new Float64Array(8);
  const idealPhi = DATA.elements.map(e => {{
    const r = Math.hypot(fx - e.x_mm, fy - e.y_mm, z);
    const phi = (k * r) % (2 * Math.PI);
    if (e.channel >= 0 && e.channel < 8) {{
      chRe[e.channel] += Math.cos(phi);
      chIm[e.channel] += Math.sin(phi);
    }}
    return phi;
  }});

  const chPhi = Array.from({{length: 8}}, (_, c) => Math.atan2(chIm[c], chRe[c]));
  const phases = DATA.elements.map((e, idx) => grouped ? chPhi[e.channel] : idealPhi[idx]);

  function evalPa(px, py, pz) {{
    let re = 0, im = 0;
    for (let i = 0; i < DATA.elements.length; i++) {{
      const e = DATA.elements[i];
      const dx = px - e.x_mm, dy = py - e.y_mm;
      const rho = Math.hypot(dx, dy);
      const r = Math.hypot(rho, pz);
      const dir = useDir ? j1OverX(k * DATA.piston_radius_mm * (rho / r)) : 1.0;
      const amp = DATA.p1m_pa * (1000.0 / Math.max(r, 1.0)) * dir;
      const ang = phases[i] - k * r;
      re += amp * Math.cos(ang);
      im += amp * Math.sin(ang);
    }}
    return Math.hypot(re, im);
  }}

  const toSpl = pa => 20 * Math.log10(Math.max(pa, 1e-12) / 20e-6);

  // 1. Draw Array Phase Map
  const cvA = document.getElementById('cvArray'), ctxA = cvA.getContext('2d');
  ctxA.clearRect(0, 0, cvA.width, cvA.height);
  const scale = 2.2;
  DATA.elements.forEach((e, idx) => {{
    const cx = cvA.width / 2 + e.x_mm * scale;
    const cy = cvA.height / 2 - e.y_mm * scale;
    const col = CH_COLORS[e.channel % 8];
    ctxA.beginPath();
    ctxA.arc(cx, cy, 15, 0, 2 * Math.PI);
    ctxA.fillStyle = col + '28';
    ctxA.fill();
    ctxA.strokeStyle = col;
    ctxA.lineWidth = 2;
    ctxA.stroke();

    // Phase vector needle
    const phi = phases[idx];
    ctxA.beginPath();
    ctxA.moveTo(cx, cy);
    ctxA.lineTo(cx + 13 * Math.cos(phi), cy - 13 * Math.sin(phi));
    ctxA.strokeStyle = '#ffffff';
    ctxA.lineWidth = 2;
    ctxA.stroke();

    ctxA.fillStyle = '#cbd5e1';
    ctxA.font = '9px monospace';
    ctxA.textAlign = 'center';
    ctxA.fillText('CH' + e.channel, cx, cy + 24);
  }});

  // 2. Draw 2D XY Focal Heatmap (56x56 grid over 180x180 mm)
  const cvF = document.getElementById('cvField'), ctxF = cvF.getContext('2d');
  const N = 56, span = 90.0;
  const grid = new Float32Array(N * N);
  let maxSpl = -999;
  for (let iy = 0; iy < N; iy++) {{
    const py = span - (2 * span * iy) / (N - 1);
    for (let ix = 0; ix < N; ix++) {{
      const px = -span + (2 * span * ix) / (N - 1);
      const s = toSpl(evalPa(px, py, z));
      grid[iy * N + ix] = s;
      if (s > maxSpl) maxSpl = s;
    }}
  }}
  const cw = cvF.width / N, ch = cvF.height / N;
  for (let iy = 0; iy < N; iy++) {{
    for (let ix = 0; ix < N; ix++) {{
      const norm = Math.max(0, Math.min(1, (grid[iy * N + ix] - (maxSpl - 30)) / 30));
      const r = Math.round(255 * Math.min(1, Math.max(0, 1.5 * norm - 0.2)));
      const g = Math.round(255 * Math.sin(Math.PI * norm));
      const b = Math.round(255 * Math.max(0, 1 - 1.4 * norm));
      ctxF.fillStyle = `rgb(${{r}},${{g}},${{b}})`;
      ctxF.fillRect(ix * cw, iy * ch, cw + 0.6, ch + 0.6);
    }}
  }}

  // 3. Angular Cut (-75 to +75 deg)
  const cvC = document.getElementById('cvCut'), ctxC = cvC.getContext('2d');
  ctxC.clearRect(0, 0, cvC.width, cvC.height);
  const pts = [];
  let cutPeak = -999, peakIdx = 0;
  for (let a = -75; a <= 75; a += 0.5) {{
    const rad = a * Math.PI / 180;
    const s = toSpl(evalPa(z * Math.sin(rad), fy, z * Math.cos(rad)));
    if (s > cutPeak) {{ cutPeak = s; peakIdx = pts.length; }}
    pts.push({{a, s}});
  }}

  // Grid lines
  ctxC.strokeStyle = '#1e293b';
  ctxC.lineWidth = 1;
  for (let db = 0; db <= 40; db += 10) {{
    const y = 20 + (db / 40) * (cvC.height - 45);
    ctxC.beginPath(); ctxC.moveTo(45, y); ctxC.lineTo(cvC.width - 15, y); ctxC.stroke();
    ctxC.fillStyle = '#64748b'; ctxC.font = '11px monospace';
    ctxC.fillText('-' + db + ' dB', 6, y + 4);
  }}

  ctxC.beginPath();
  pts.forEach((p, idx) => {{
    const x = 45 + ((p.a + 75) / 150) * (cvC.width - 60);
    const rel = Math.max(-40, Math.min(0, p.s - cutPeak));
    const y = 20 + (-rel / 40) * (cvC.height - 45);
    if (idx === 0) ctxC.moveTo(x, y); else ctxC.lineTo(x, y);
  }});
  ctxC.strokeStyle = '#38bdf8';
  ctxC.lineWidth = 2.2;
  ctxC.stroke();

  // Compute HPBW and PSLL for KPIs
  let li = peakIdx, ri = peakIdx;
  while (li > 0 && pts[li].s >= cutPeak - 3) li--;
  while (ri < pts.length - 1 && pts[ri].s >= cutPeak - 3) ri++;
  let ln = li, rn = ri;
  while (ln > 1 && pts[ln - 1].s < pts[ln].s) ln--;
  while (rn < pts.length - 2 && pts[rn + 1].s < pts[rn].s) rn++;
  let maxSide = -999;
  for (let i = 1; i < pts.length - 1; i++) {{
    if (i >= ln && i <= rn) continue;
    if (pts[i].s >= pts[i - 1].s && pts[i].s > pts[i + 1].s && pts[i].s > maxSide) maxSide = pts[i].s;
  }}

  const sinG = Math.sin(az * Math.PI / 180) + (az >= 0 ? -1 : 1) * (lam / DATA.geom.pitch_x_mm);
  const gDeg = Math.abs(sinG) <= 1 ? (Math.asin(sinG) * 180 / Math.PI).toFixed(1) + '°' : 'None';

  document.getElementById('kpiSpl').textContent = cutPeak.toFixed(1) + ' dB';
  document.getElementById('kpiHpbw').textContent = (pts[ri].a - pts[li].a).toFixed(1) + '°';
  document.getElementById('kpiPsll').textContent = (maxSide - cutPeak).toFixed(1) + ' dB';
  document.getElementById('kpiGrating').textContent = gDeg;
}}

['slAz','slEl','slZ','slT','chkGrouped','chkDir'].forEach(id =>
  document.getElementById(id).addEventListener('input', simulate)
);
simulate();
</script>
</body>
</html>
"""
    OUT_HTML.write_text(html, encoding="utf-8")


def main():
    elements, centroid = extract_transducers()
    geom = compute_array_geometry(elements)

    sweep_angles = [0.0, 10.0, 15.0, 20.0, 30.0]
    sweep_grouped = [analyze_angular_cut(elements, a, z_mm=150.0, axis="x", grouped=True) for a in sweep_angles]
    sweep_ideal = [analyze_angular_cut(elements, a, z_mm=150.0, axis="x", grouped=False) for a in sweep_angles]

    # Axial focal intensity profile from z = 30 mm to 350 mm at broadside
    w_broadside = compute_weights(elements, (0.0, 0.0, 150.0), grouped=True)
    axial_profile = [
        {"z_mm": z, "spl_db": round(pa_to_spl(field_at_point(elements, w_broadside, (0.0, 0.0, float(z)))), 2)}
        for z in range(30, 360, 10)
    ]
    peak_axial = max(axial_profile, key=lambda r: r["spl_db"])

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "frequency_hz": FREQ_HZ,
        "wavelength_mm": round(LAMBDA_MM, 3),
        "piston_diameter_mm": PISTON_RADIUS_MM * 2.0,
        "pcb_centroid_mm": [round(centroid[0], 3), round(centroid[1], 3)],
        "geometry": geom,
        "peak_axial": peak_axial,
        "sweep_grouped_8ch": [{k: v for k, v in r.items() if k not in ("angles", "spls")} for r in sweep_grouped],
        "sweep_ideal_32ch": [{k: v for k, v in r.items() if k not in ("angles", "spls")} for r in sweep_ideal],
        "transducers": elements,
    }
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")
    write_interactive_html(elements, geom, sweep_grouped, sweep_ideal)

    print("\n================ 3D ACOUSTIC ARRAY SCORECARD ================")
    print(f"Array Grid    : {geom['cols']} cols x {geom['rows']} rows ({geom['count']} TCT40-16T elements)")
    print(f"Element Pitch : {geom['pitch_x_mm']} mm ({geom['pitch_x_lambda']} lambda) x {geom['pitch_y_mm']} mm ({geom['pitch_y_lambda']} lambda)")
    print(f"Total Aperture: {geom['aperture_x_mm']} mm x {geom['aperture_y_mm']} mm")
    print(f"Axial Peak    : {peak_axial['spl_db']} dB SPL @ Z = {peak_axial['z_mm']} mm (150 mm focus)")
    print("\n--- Steering Comparison @ Z = 150 mm (8-Ch Hardware vs 32-Ch Ideal) ---")
    print("Target | 8-Ch Peak | 8-Ch SPL   | HPBW  | PSLL (Grating) | 32-Ch Ideal SPL")
    for g, idl in zip(sweep_grouped, sweep_ideal):
        print(
            f"{g['target_deg']:5.1f}° | {g['actual_peak_deg']:8.1f}° | {g['peak_spl_db']:7.2f} dB | "
            f"{g['hpbw_deg']:4.1f}° | {g['psll_db']:6.2f} dB @{g['highest_lobe_deg']:5.1f}° | {idl['peak_spl_db']:7.2f} dB"
        )
    print(f"\n[OK  ] Metrics JSON -> {OUT_JSON}")
    print(f"[OK  ] Simulator UI -> {OUT_HTML}")
    print("=============================================================")


if __name__ == "__main__":
    main()
