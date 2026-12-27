#!/usr/bin/env python3
"""Stage 5B: Frame-locked HUD compositor + H.264 master encoder for Hex-37 3D Digital Twin."""
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

PYR = Path("/mnt/d/CORTICAL EXOSLEEVE/CORTICAL EXOSLEEVE/phonic_aegis_pyramid_v5_2")
SIM = PYR / "07_hex37_digital_twin_video"
ASSETS = SIM / "04_blender_assets"
FRAMES = ASSETS / "frames"
OUT_DIR = SIM / "05_final_video"
OUT_DIR.mkdir(parents=True, exist_ok=True)
OUT_MP4 = OUT_DIR / "phonic_aegis_hex37_DIGITAL_TWIN_1080p30.mp4"

W, H, FPS = 1920, 1080, 30
BG = (8, 12, 18)
CYAN = (76, 201, 240)
AMBER = (255, 166, 48)
MAGENTA = (247, 37, 133)
GREEN = (74, 222, 128)
TEXT = (232, 238, 245)
MUTED = (154, 166, 182)
RED = (248, 113, 113)

C0_MM_PER_US = 0.3438
T_KILL_US = 354.0


def load_font(size: int, mono: bool = False, bold: bool = False):
    if mono:
        cands = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf" if bold
            else "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
        ]
    else:
        cands = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold
            else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]
    for p in cands:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


F_TITLE = load_font(56, bold=True)
F_SUB = load_font(26, bold=False)
F_H2 = load_font(24, bold=True)
F_BIG_NUM = load_font(28, mono=True, bold=True)
F_HUD_B = load_font(20, mono=True, bold=True)
F_HUD = load_font(17, mono=True)
F_HUD_S = load_font(15, mono=True)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def fade_to_bg(img_rgb: Image.Image, alpha: float) -> Image.Image:
    if alpha >= 0.999:
        return img_rgb
    base = Image.new("RGB", img_rgb.size, BG)
    return Image.blend(base, img_rgb, max(0.0, min(1.0, alpha)))


def bilinear_sample(grid: np.ndarray, xs: np.ndarray, zs: np.ndarray, x_q: np.ndarray, z_q: np.ndarray) -> np.ndarray:
    ix = np.clip(np.searchsorted(xs, x_q) - 1, 0, len(xs) - 2)
    iz = np.clip(np.searchsorted(zs, z_q) - 1, 0, len(zs) - 2)
    tx = (x_q - xs[ix]) / (xs[ix + 1] - xs[ix])
    tz = (z_q - zs[iz]) / (zs[iz + 1] - zs[iz])
    return (
        (1 - tx) * (1 - tz) * grid[ix, iz]
        + tx * (1 - tz) * grid[ix + 1, iz]
        + (1 - tx) * tz * grid[ix, iz + 1]
        + tx * tz * grid[ix + 1, iz + 1]
    )


def cut_metrics(th_deg: np.ndarray, db_cut: np.ndarray):
    ip = int(np.argmax(db_cut))
    peak_db = float(db_cut[ip])
    il = ip
    while il > 0 and db_cut[il - 1] <= db_cut[il]:
        il -= 1
    ir = ip
    while ir < len(db_cut) - 1 and db_cut[ir + 1] <= db_cut[ir]:
        ir += 1
    mask = np.ones(len(db_cut), dtype=bool)
    mask[il:ir + 1] = False
    psl = float(np.max(db_cut[mask]) - peak_db) if np.any(mask) else -60.0
    return float(th_deg[ip]), psl


def draw_corners(draw: ImageDraw.ImageDraw, left_txt: str, right_txt: str, accent=CYAN):
    lw = int(draw.textlength(left_txt, font=F_HUD_B))
    draw.rounded_rectangle([28, 24, 28 + lw + 36, 66], radius=6, fill=(8, 12, 18, 200), outline=(*accent, 210), width=2)
    draw.rectangle([28, 24, 34, 66], fill=(*accent, 255))
    draw.text((48, 34), left_txt, font=F_HUD_B, fill=TEXT)

    rw = int(draw.textlength(right_txt, font=F_HUD_S))
    rx0 = W - 28 - (rw + 30)
    draw.rounded_rectangle([rx0, 24, W - 28, 62], radius=6, fill=(8, 12, 18, 185), outline=(65, 80, 100, 170), width=1)
    draw.text((rx0 + 15, 34), right_txt, font=F_HUD_S, fill=MUTED)


def make_title_card(hashes: dict) -> Image.Image:
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    for gx in range(0, W, 80):
        d.line([(gx, 0), (gx, H)], fill=(18, 26, 38), width=1)
    for gy in range(0, H, 80):
        d.line([(0, gy), (W, gy)], fill=(18, 26, 38), width=1)

    d.rectangle([140, 250, 152, 790], fill=CYAN)
    d.text((190, 260), "PHONIC AEGIS v5.2  ·  HEX-37 DIGITAL TWIN", font=F_H2, fill=CYAN)
    d.text((190, 320), "Physics-Grounded 3D Phased Array", font=F_TITLE, fill=TEXT)
    d.text((190, 392), "KiCad 9.0 CAD  ·  ngspice-42 BTL  ·  3D k-Wave Westervelt  ·  Cycles OptiX", font=F_SUB, fill=MUTED)

    specs = [
        ("ARRAY GEOMETRY", "37× Murata MA40S4S @ 10.1999–10.2000 mm hex pitch (HANN025 taper)"),
        ("STACK MECHANICS", "14.500 mm inter-board gap | C100 clearance 2.33 mm | CAD reg. err 0.0326 mm"),
        ("ELECTRICAL DRIVE", "TC4427 12 V 3-level BTL (D = 0.6664) | 9.663 Vrms | 8.990 mA i_mot | t_kill = 354.0 µs"),
        ("ACOUSTIC SOLVERS", "Regime A+C: k-Wave 0.6.2 (96×96×160, dx=1.50 mm, B/A=0.4)  |  Regime B: 3D RS + J1 + ISO 9613-1"),
        ("HARDWARE HASHES", f"emitter.glb:{hashes['emitter'][:12]}  carrier.glb:{hashes['carrier'][:12]}  spice:{hashes['spice'][:12]}"),
    ]
    y = 490
    for k, v in specs:
        d.text((190, y), k, font=F_HUD_B, fill=AMBER)
        d.text((430, y), v, font=F_HUD, fill=TEXT)
        y += 48

    d.rounded_rectangle([190, 755, 1180, 800], radius=6, fill=(14, 22, 34), outline=CYAN, width=1)
    d.text((210, 767), "SEQUENCE:  01 Hardware Reveal (4.0 s)   |   02 Slow-Mo Wavefront & Kill (9.1 s)   |   03 3D Beam Sweep (11.9 s)", font=F_HUD_S, fill=CYAN)
    return im


def make_end_card(hashes: dict) -> Image.Image:
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    for gx in range(0, W, 80):
        d.line([(gx, 0), (gx, H)], fill=(18, 26, 38), width=1)
    for gy in range(0, H, 80):
        d.line([(0, gy), (W, gy)], fill=(18, 26, 38), width=1)

    d.rectangle([120, 115, 1800, 121], fill=CYAN)
    d.text((120, 145), "VERIFICATION BOUNDARY & PROVENANCE STAMP", font=F_TITLE, fill=TEXT)
    d.text((120, 225), "Validated simulation results paired with explicit numerical & physical limits", font=F_SUB, fill=MUTED)

    d.rounded_rectangle([120, 290, 930, 780], radius=10, fill=(12, 18, 28), outline=GREEN, width=2)
    d.text((150, 320), "VERIFIED METRICS", font=F_H2, fill=GREEN)
    left_lines = [
        "• 37× MA40S4S GLB vs KiCad: 0.0326 mm max err",
        "• Inter-board gap: 14.500 mm (C100 clr 2.33 mm)",
        "• SPICE / BVD ODE match: 1.05% NRMSE (8.99 mA)",
        "• Async hw_safe_n @ 354.0 µs: -21.69 dB BVD decay",
        "• k-Wave acoustic decay @ z=30 mm: -15.26 dB",
        "• k-Wave 2f0 (80 kHz @ z=60 mm): -16.80 dBc",
        "• Regime B ±15° cmd -> ±14.62° peak (-29.02 dB PSL)",
        "• VTI wall max: -14.16 dB (zero shell clipping)",
    ]
    y = 378
    for ln in left_lines:
        d.text((150, y), ln, font=F_HUD, fill=TEXT)
        y += 46

    d.rounded_rectangle([990, 290, 1800, 780], radius=10, fill=(12, 18, 28), outline=AMBER, width=2)
    d.text((1020, 320), "EXPLICIT LIMITS & CAVEATS", font=F_H2, fill=AMBER)
    right_lines = [
        "• k-Wave spatial Nyquist: 114.6 kHz (dx = 1.50 mm)",
        "  -> 3f0 (120 kHz) EXCLUDED from validated claims",
        "• Source snapping: ±0.75 mm -> +15.8° vs +15.0°",
        "  (single-voxel 0.89° bin step at z = 90 mm)",
        "• Unbaffled u_mode='additive' radiates ±Z",
        "  (~6 dB below rigid infinite-baffle SPL)",
        "• Murata MC_seed42 (±3 dB / ±10°) tolerance",
        "  degrades +15° PSL: -29.02 -> -20.84 dB",
    ]
    y = 378
    for ln in right_lines:
        d.text((1020, y), ln, font=F_HUD, fill=TEXT)
        y += 46

    d.rounded_rectangle([120, 825, 1800, 965], radius=8, fill=(12, 16, 24), outline=(70, 85, 108), width=1)
    d.text((150, 845), "ARTIFACT SHA-256 PROVENANCE (COMPUTED LIVE)", font=F_HUD_B, fill=CYAN)
    d.text((150, 882), f"hex37_coords.json  {hashes['coords'][:32]}...   hex37_emitter.glb  {hashes['emitter'][:32]}...", font=F_HUD_S, fill=MUTED)
    d.text((150, 916), f"hex37_carrier.glb  {hashes['carrier'][:32]}...   regime_ac_kwave    {hashes['ac_npz'][:32]}...", font=F_HUD_S, fill=MUTED)
    d.text((120, 995), "Rendered in Blender 5.3.1 Cycles OptiX (32 spp, AgX - Medium High Contrast)  ·  RTX 3050 6GB Laptop GPU", font=F_HUD_S, fill=MUTED)
    return im


def main():
    t0 = time.perf_counter()

    s1_files = sorted((FRAMES / "shot1_hw_reveal").glob("s1_*.png"))
    s2_files = sorted((FRAMES / "shot2_ac_kwave").glob("s2_*.png"))
    s3_files = sorted((FRAMES / "shot3_rb_sweep").glob("s3_*.png"))
    print(f"[FRAME AUDIT] Shot1={len(s1_files)}/120 | Shot2={len(s2_files)}/272 | Shot3={len(s3_files)}/180")
    if len(s1_files) < 120 or len(s2_files) < 272 or len(s3_files) < 180:
        sys.exit("Incomplete Blender frames!")

    manifest = json.loads((ASSETS / "asset_manifest.json").read_text())
    rac = manifest["regime_ac"]
    rb = manifest["regime_b"]
    s2_k = json.loads((FRAMES / "shot2_k_indices.json").read_text())
    assert len(s2_k) == len(s2_files), f"shot2_k_indices ({len(s2_k)}) != s2_files ({len(s2_files)})"

    spice = np.loadtxt(SIM / "02_spice_drive/hex37_spice_transient.txt", skiprows=1)
    sp_t_us = spice[:, 0] * 1e6
    sp_vbtl = spice[:, 2]
    sp_imot = spice[:, 3] * 1e3
    t_grid = np.linspace(0.0, 650.0, 651)
    v_grid = np.interp(t_grid, sp_t_us, sp_vbtl)
    i_grid = np.interp(t_grid, sp_t_us, sp_imot)

    zb = np.load(SIM / "03_acoustic_fields/regime_b_xz_slices.npz")
    rb_xs, rb_zs = zb["xs"], zb["zs"]
    xz_nom, xz_mc = zb["xz_nom_db"], zb["xz_mc_db"]
    th_arc = np.linspace(-35.0, 35.0, 281)
    r_arc = 0.60
    x_arc = r_arc * np.sin(np.radians(th_arc))
    z_arc = r_arc * np.cos(np.radians(th_arc))

    hashes = {
        "coords": sha256_file(SIM / "01_cad_export/hex37_coords.json"),
        "emitter": sha256_file(SIM / "01_cad_export/hex37_emitter.glb"),
        "carrier": sha256_file(SIM / "01_cad_export/hex37_carrier.glb"),
        "spice": sha256_file(SIM / "02_spice_drive/hex37_spice_transient.txt"),
        "ac_npz": sha256_file(SIM / "03_acoustic_fields/regime_ac_kwave.npz"),
        "rb_npz": sha256_file(SIM / "03_acoustic_fields/regime_b_xz_slices.npz"),
    }

    s3_seq = list(range(len(s3_files))) + list(range(len(s3_files) - 2, 0, -1))
    n_title, n_end = 60, 90
    total_frames = n_title + len(s1_files) + len(s2_files) + len(s3_seq) + n_end
    print(f"[ENCODE PLAN] {total_frames} frames @ {FPS} fps = {total_frames/FPS:.2f} s -> {OUT_MP4}")

    ff_cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "warning",
        "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
        "-c:v", "libx264", "-preset", "medium", "-crf", "17",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        str(OUT_MP4),
    ]
    proc = subprocess.Popen(ff_cmd, stdin=subprocess.PIPE)
    assert proc.stdin is not None

    written = 0

    def emit(img_rgb: Image.Image):
        nonlocal written
        proc.stdin.write(img_rgb.tobytes())
        written += 1

    # 1. Title Card (2.00 s)
    title_im = make_title_card(hashes)
    for i in range(n_title):
        f = min(1.0, (i + 1) / 10.0, (n_title - i) / 8.0)
        emit(fade_to_bg(title_im, f))
    print(f"  [1/5] Title card done ({written}/{total_frames})", flush=True)

    # 2. Shot 1: Hardware Reveal (4.00 s)
    n1 = len(s1_files)
    for fi, path in enumerate(s1_files):
        im = Image.open(path).convert("RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        p_close = ease_out_cubic(min(1.0, fi / 78.0))
        gap_mm = 14.5 + 26.0 * (1.0 - p_close)
        locked = gap_mm <= 14.52
        draw_corners(d, "SHOT 01  |  REAL KiCad 9.0 HARDWARE STACK", "1:1 METRIC CAD  ·  OPTIX 32 SPP", CYAN)

        d.rectangle([0, H - 150, W, H], fill=(8, 12, 18, 214))
        d.line([(0, H - 150), (W, H - 150)], fill=(*CYAN, 200), width=2)
        d.text((42, H - 126), "BOARD A: hex37_emitter.glb (37× MA40S4S, 557k tris)", font=F_HUD_B, fill=TEXT)
        d.text((42, H - 92), "BOARD B: hex37_carrier.glb (ESP32-S3, Colorlight i9 SODIMM-200, 2× Mezz 2×25)", font=F_HUD, fill=MUTED)
        d.text((42, H - 56), "REGISTRATION: max_err = 0.0326 mm  |  C100 DIRECT-XY CLR: 2.33 mm  |  PITCH: 10.1999–10.2000 mm", font=F_HUD_S, fill=CYAN)

        st_col = GREEN if locked else AMBER
        st_txt = "STACK MATED  ·  LOCKED" if locked else "EXPLODED INSPECTION"
        d.rounded_rectangle([W - 430, H - 130, W - 40, H - 30], radius=8, fill=(14, 20, 30, 220), outline=(*st_col, 220), width=2)
        d.text((W - 405, H - 114), st_txt, font=F_HUD_S, fill=st_col)
        d.text((W - 405, H - 84), f"GAP: {gap_mm:6.3f} mm", font=F_BIG_NUM, fill=TEXT)

        comp = Image.alpha_composite(im, ov).convert("RGB")
        fade = min(1.0, (fi + 1) / 8.0, (n1 - fi) / 8.0)
        emit(fade_to_bg(comp, fade))
    print(f"  [2/5] Shot 1 done ({written}/{total_frames})", flush=True)

    # 3. Shot 2: Regime A+C k-Wave + Live ngspice Oscilloscope (9.07 s)
    n2 = len(s2_files)
    ox0, ox1, oy0, oy1 = 910, 1875, H - 166, H - 22
    t_to_x = lambda tv: float(ox0 + (tv / 650.0) * (ox1 - ox0))
    v_to_y = lambda vv: float(0.5 * (oy0 + oy1) - (vv / 16.0) * (0.42 * (oy1 - oy0)))
    i_to_y = lambda iv: float(0.5 * (oy0 + oy1) - (iv / 18.0) * (0.42 * (oy1 - oy0)))
    v_pts_all = [(t_to_x(t_grid[j]), v_to_y(v_grid[j])) for j in range(len(t_grid))]
    i_pts_all = [(t_to_x(t_grid[j]), i_to_y(i_grid[j])) for j in range(len(t_grid))]

    for fi, (path, k) in enumerate(zip(s2_files, s2_k)):
        t_us = float(rac["t_us"][k])
        killed = t_us >= T_KILL_US
        r_kill = max(0.0, (t_us - T_KILL_US) * C0_MM_PER_US)
        accent = RED if killed else CYAN

        im = Image.open(path).convert("RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        draw_corners(d, "SHOT 02  |  REGIME A+C  ·  3D WESTERVELT k-WAVE (B/A = 0.4)", "TIME-DILATED SLOW-MO  ·  STEER +15°  ·  XZ + XY@24 mm", accent)

        d.rectangle([0, H - 186, W, H], fill=(8, 12, 18, 222))
        d.line([(0, H - 186), (W, H - 186)], fill=(*accent, 210), width=2)

        state_lbl = f"hw_safe_n TRIPPED  ·  r_front ≈ {r_kill:5.1f} mm" if killed else "ENERGIZED  ·  40 kHz 3-LEVEL BTL (+15° CMD)"
        d.text((38, H - 166), f"t = {t_us:6.1f} µs   |   {state_lbl}", font=F_HUD_B, fill=RED if killed else GREEN)
        d.text((38, H - 130), "k-Wave 0.6.2 (96×96×160, dx=1.50 mm, f_Nyq=114.6 kHz)  |  unbaffled u_mode='additive'", font=F_HUD_S, fill=MUTED)
        d.text((38, H - 96), "2f0 (80 kHz @ z=60 mm): -16.80 dBc   |   Steer @ z=90 mm: +15.8° (0.89° voxel bin)", font=F_HUD, fill=TEXT)
        d.text((38, H - 62), "Kill decay @ z=30 mm (arr. 441.3 µs): -15.26 dB   |   BVD ODE vs ngspice: 1.05% NRMSE", font=F_HUD_S, fill=CYAN)

        d.rectangle([ox0, oy0, ox1, oy1], fill=(12, 17, 26, 235), outline=(60, 75, 96, 200), width=1)
        d.line([(ox0, int(0.5 * (oy0 + oy1))), (ox1, int(0.5 * (oy0 + oy1)))], fill=(40, 52, 70, 200), width=1)
        xk = t_to_x(T_KILL_US)
        for yy in range(oy0 + 4, oy1 - 4, 8):
            d.line([(xk, yy), (xk, min(yy + 4, oy1 - 4))], fill=(*RED, 200), width=2)
        d.line(v_pts_all, fill=(*CYAN, 60), width=1)
        d.line(i_pts_all, fill=(*MAGENTA, 60), width=1)
        n_act = max(2, min(len(v_pts_all), int(round(t_us)) + 1))
        d.line(v_pts_all[:n_act], fill=(*CYAN, 240), width=2)
        d.line(i_pts_all[:n_act], fill=(*MAGENTA, 230), width=2)
        xp = t_to_x(t_us)
        d.line([(xp, oy0), (xp, oy1)], fill=(255, 255, 255, 220), width=2)
        d.text((ox0 + 10, oy0 + 6), "ngspice-42:  v_btl (cyan, ±12 V)   i_mot (magenta, mA)", font=F_HUD_S, fill=MUTED)
        d.text((xk + 6, oy1 - 22), "354µs kill", font=F_HUD_S, fill=RED)

        comp = Image.alpha_composite(im, ov).convert("RGB")
        fade = min(1.0, (fi + 1) / 8.0, (n2 - fi) / 8.0)
        emit(fade_to_bg(comp, fade))
    print(f"  [3/5] Shot 2 done ({written}/{total_frames})", flush=True)

    # 4. Shot 3: Regime B 3D Shell Sweep (Ping-Pong, 11.93 s)
    n3 = len(s3_seq)
    px0, px1, py0, py1 = 980, 1875, H - 166, H - 22
    th_to_x = lambda th: float(px0 + ((th + 35.0) / 70.0) * (px1 - px0))
    db_to_y = lambda dv: float(py1 - ((np.clip(dv, -45.0, 0.0) + 45.0) / 45.0) * (py1 - py0))

    for step, ri in enumerate(s3_seq):
        ang_cmd = float(rb["angles_deg"][ri])
        nom_cut = bilinear_sample(xz_nom[ri], rb_xs, rb_zs, x_arc, z_arc)
        mc_cut = bilinear_sample(xz_mc[ri], rb_xs, rb_zs, x_arc, z_arc)
        nom_cut -= float(np.max(nom_cut))
        mc_cut -= float(np.max(mc_cut))
        pk_nom, psl_nom = cut_metrics(th_arc, nom_cut)
        _, psl_mc = cut_metrics(th_arc, mc_cut)

        im = Image.open(s3_files[ri]).convert("RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        draw_corners(d, "SHOT 03  |  REGIME B  ·  3D RAYLEIGH-SOMMERFELD ISOSURFACES", "PING-PONG SWEEP  ·  -3 / -6 / -12 dB SHELLS  ·  HANN025", AMBER)

        d.rectangle([0, H - 186, W, H], fill=(8, 12, 18, 222))
        d.line([(0, H - 186), (W, H - 186)], fill=(*AMBER, 210), width=2)

        d.text((38, H - 166), f"CMD STEER: {ang_cmd:+5.1f}°   |   NOM PEAK (r=0.60 m): {pk_nom:+5.1f}°", font=F_HUD_B, fill=AMBER)
        d.text((38, H - 130), f"PSL @ r=0.60 m  —  Nominal: {psl_nom:6.2f} dB   |   MC_seed42 (±3 dB/±10°): {psl_mc:6.2f} dB", font=F_HUD, fill=TEXT)
        d.text((38, H - 96), "3D Fresnel Shells:  -3 dB (gold)   -6 dB (amber)   -12 dB (cyan)   |   max VTI wall = -14.16 dB", font=F_HUD_S, fill=MUTED)
        d.text((38, H - 62), "Unquantized KiCad coords  ·  J1 piston directivity (±0.38° pull-in @ ±15°)  ·  ISO 9613-1", font=F_HUD_S, fill=CYAN)

        d.rectangle([px0, py0, px1, py1], fill=(12, 17, 26, 235), outline=(60, 75, 96, 200), width=1)
        for gdb in (-15, -30):
            gy = db_to_y(gdb)
            d.line([(px0, gy), (px1, gy)], fill=(38, 48, 66, 200), width=1)
            d.text((px0 + 6, gy - 16), f"{gdb} dB", font=F_HUD_S, fill=(100, 114, 132))
        xc = th_to_x(ang_cmd)
        d.line([(xc, py0), (xc, py1)], fill=(255, 255, 255, 110), width=1)

        nom_pts = [(th_to_x(th_arc[j]), db_to_y(nom_cut[j])) for j in range(len(th_arc))]
        mc_pts = [(th_to_x(th_arc[j]), db_to_y(mc_cut[j])) for j in range(len(th_arc))]
        d.line(mc_pts, fill=(*AMBER, 225), width=2)
        d.line(nom_pts, fill=(*CYAN, 245), width=2)
        d.text((px0 + 10, py0 + 6), "r=0.60 m Azimuth (-35°..+35°):  Nominal (cyan)  vs  MC_seed42 (amber)", font=F_HUD_S, fill=MUTED)

        comp = Image.alpha_composite(im, ov).convert("RGB")
        fade = min(1.0, (step + 1) / 8.0, (n3 - step) / 8.0)
        emit(fade_to_bg(comp, fade))
    print(f"  [4/5] Shot 3 done ({written}/{total_frames})", flush=True)

    # 5. End-Card (3.00 s)
    end_im = make_end_card(hashes)
    for i in range(n_end):
        f = min(1.0, (i + 1) / 10.0, (n_end - i) / 10.0)
        emit(fade_to_bg(end_im, f))
    print(f"  [5/5] End-card done ({written}/{total_frames})", flush=True)

    proc.stdin.close()
    rc = proc.wait()
    if rc != 0:
        sys.exit(f"ffmpeg failed with return code {rc}")

    size_mb = OUT_MP4.stat().st_size / 1e6
    print(f"STAGE_5B_OK: {OUT_MP4} ({size_mb:.2f} MB, {written} frames) in {time.perf_counter()-t0:.1f} s")


if __name__ == "__main__":
    main()
