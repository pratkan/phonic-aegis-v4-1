#!/usr/bin/env python3
"""Stage 2B: Convert real VTI + k-Wave/RS NPZ data into Blender-ready 3D PLYs + RGBA PNGs."""
import json
import time
from pathlib import Path
import numpy as np
import pyvista as pv
from PIL import Image

PYR = Path("/mnt/d/CORTICAL EXOSLEEVE/CORTICAL EXOSLEEVE/phonic_aegis_pyramid_v5_2")
SIM = PYR / "07_hex37_digital_twin_video"
OUT = SIM / "04_blender_assets"
PLY_DIR = OUT / "regime_b_shells_ply"
AC_XZ_DIR = OUT / "tex_ac_xz"
AC_XY_DIR = OUT / "tex_ac_xy"
RB_XZ_DIR = OUT / "tex_rb_xz"
for d in (PLY_DIR, AC_XZ_DIR, AC_XY_DIR, RB_XZ_DIR):
    d.mkdir(parents=True, exist_ok=True)

ISO_LEVELS_DB = [-3.0, -6.0, -12.0]


def schlieren_rgba_from_signed(arr_norm: np.ndarray, alpha_pow: float = 0.72, feather: np.ndarray | None = None) -> np.ndarray:
    """Map signed pressure array in [-1, 1] -> transparent-air RGBA uint8 (zero black box)."""
    x = np.clip(arr_norm, -1.0, 1.0)
    a = np.abs(x)
    r = np.interp(x, [-1.0, -0.35, 0.0, 0.35, 1.0], [0.00, 0.05, 0.00, 1.00, 1.00])
    g = np.interp(x, [-1.0, -0.35, 0.0, 0.35, 1.0], [0.95, 0.38, 0.00, 0.46, 0.96])
    b = np.interp(x, [-1.0, -0.35, 0.0, 0.35, 1.0], [1.00, 0.85, 0.00, 0.04, 0.72])
    al = np.clip(a ** alpha_pow, 0.0, 1.0)
    if feather is not None:
        al *= feather
    al[a < 0.012] = 0.0
    out = np.empty((*x.shape, 4), dtype=np.uint8)
    out[..., 0] = np.round(r * 255.0).astype(np.uint8)
    out[..., 1] = np.round(g * 255.0).astype(np.uint8)
    out[..., 2] = np.round(b * 255.0).astype(np.uint8)
    out[..., 3] = np.round(al * 255.0).astype(np.uint8)
    return out


def beam_db_rgba(db_arr: np.ndarray, floor_db: float = -32.0, feather: np.ndarray | None = None) -> np.ndarray:
    """Map relative SPL dB [-32..0] -> glowing inferno-cyan RGBA with transparent background."""
    t = np.clip((db_arr - floor_db) / (0.0 - floor_db), 0.0, 1.0)
    r = np.interp(t, [0.0, 0.35, 0.65, 0.88, 1.0], [0.05, 0.25, 0.88, 1.00, 1.00])
    g = np.interp(t, [0.0, 0.35, 0.65, 0.88, 1.0], [0.15, 0.08, 0.28, 0.78, 0.98])
    b = np.interp(t, [0.0, 0.35, 0.65, 0.88, 1.0], [0.45, 0.55, 0.22, 0.18, 0.78])
    al = np.clip((t ** 1.35) * 0.92, 0.0, 1.0)
    if feather is not None:
        al *= feather
    al[t < 0.02] = 0.0
    out = np.empty((*t.shape, 4), dtype=np.uint8)
    out[..., 0] = np.round(r * 255.0).astype(np.uint8)
    out[..., 1] = np.round(g * 255.0).astype(np.uint8)
    out[..., 2] = np.round(b * 255.0).astype(np.uint8)
    out[..., 3] = np.round(al * 255.0).astype(np.uint8)
    return out


def resize_float_bicubic(arr_2d: np.ndarray, w_out: int, h_out: int) -> np.ndarray:
    im = Image.fromarray(arr_2d.astype(np.float32), mode="F")
    return np.asarray(im.resize((w_out, h_out), Image.Resampling.BICUBIC), dtype=np.float32)


def make_feather_xz(h: int, w: int, margin_frac: float = 0.04) -> np.ndarray:
    """Fade top/left/right edges smoothly, leave bottom (z=0 emitter face) un-faded."""
    mx = max(2, int(round(w * margin_frac)))
    mt = max(2, int(round(h * margin_frac)))
    fx = np.ones(w, dtype=np.float32)
    ramp_x = np.linspace(0.0, 1.0, mx, dtype=np.float32)
    fx[:mx] = ramp_x
    fx[-mx:] = ramp_x[::-1]
    fy = np.ones(h, dtype=np.float32)
    fy[:mt] = np.linspace(0.0, 1.0, mt, dtype=np.float32)
    return fy[:, None] * fx[None, :]


def make_feather_xy(h: int, w: int, margin_frac: float = 0.12) -> np.ndarray:
    yy = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, None]
    xx = np.linspace(-1.0, 1.0, w, dtype=np.float32)[None, :]
    r = np.sqrt(xx * xx + yy * yy)
    return np.clip((1.0 - r) / margin_frac, 0.0, 1.0)


def main():
    t0 = time.perf_counter()
    coords = json.loads((SIM / "01_cad_export/hex37_coords.json").read_text())

    # 1. Extract 3D Regime B isosurface meshes (.ply)
    vti_files = sorted((SIM / "03_acoustic_fields/regime_b_nominal_vti").glob("*.vti"))
    assert len(vti_files) == 180, f"Expected 180 VTI files, found {len(vti_files)}"
    shell_stats = {str(lv): {"count": 0, "tris_total": 0, "tris_mid": 0} for lv in ISO_LEVELS_DB}
    clip_report = {}
    ply_index = []

    for fi, vf in enumerate(vti_files):
        grid = pv.read(str(vf))
        if fi in (0, 90, 179):
            dims = grid.dimensions
            vol = np.asarray(grid.point_data["spl_db_rel"]).reshape(dims, order="F")
            clip_report[vf.stem] = {
                "x_neg_wall_max_db": round(float(vol[0, :, :].max()), 2),
                "x_pos_wall_max_db": round(float(vol[-1, :, :].max()), 2),
                "y_wall_max_db": round(float(max(vol[:, 0, :].max(), vol[:, -1, :].max())), 2),
                "z_cap_max_db": round(float(vol[:, :, -1].max()), 2),
            }
        entry = {"idx": fi, "files": {}}
        for lv in ISO_LEVELS_DB:
            tag = f"m{int(abs(lv)):02d}db"
            surf = grid.contour(isosurfaces=[lv], scalars="spl_db_rel")
            if surf.n_points == 0 or surf.n_cells == 0:
                entry["files"][str(lv)] = None
                continue
            surf = surf.extract_surface().triangulate().clean()
            surf.compute_normals(point_normals=True, cell_normals=False, auto_orient_normals=True, inplace=True)
            rel = f"regime_b_shells_ply/steer_{fi:04d}_{tag}.ply"
            out_ply = OUT / rel
            surf.save(str(out_ply), binary=True)
            if fi == 0 and lv == -6.0:
                rt = pv.read(str(out_ply))
                assert rt.n_cells == surf.n_cells, "PLY round-trip triangle count mismatch!"
            entry["files"][str(lv)] = rel
            st = shell_stats[str(lv)]
            st["count"] += 1
            st["tris_total"] += int(surf.n_cells)
            if fi == 90:
                st["tris_mid"] = int(surf.n_cells)
        ply_index.append(entry)
        if (fi + 1) % 60 == 0:
            print(f"  [PLY] extracted {fi+1}/180 angles ({time.perf_counter()-t0:.1f} s)", flush=True)

    print("[VTI boundary clip check]", json.dumps(clip_report))
    print("[PLY shell stats]", json.dumps(shell_stats))

    # 2. Extract Regime A+C k-Wave RGBA textures (XZ forward half-space z>=0 & XY z=24mm)
    dac = np.load(SIM / "03_acoustic_fields/regime_ac_kwave.npz")
    t_s = dac["t_s"]
    xs_mm, ys_mm, zs_mm = dac["xs_mm"], dac["ys_mm"], dac["zs_mm"]
    xz_pa, xy_pa = dac["xz_pa"], dac["xy_pa"]
    iz_fwd = int(np.searchsorted(zs_mm, -1e-6))
    zs_fwd_mm = zs_mm[iz_fwd:]
    assert abs(float(zs_fwd_mm[0])) < 1e-4, f"Expected z_fwd start == 0.0 mm, got {zs_fwd_mm[0]}"

    fi_chk = int(np.argmin(np.abs(t_s * 1e6 - 400.0)))
    band = xz_pa[fi_chk][:, iz_fwd:][:, (zs_fwd_mm >= 40.0) & (zs_fwd_mm <= 120.0)]
    e_x = np.sum(band ** 2, axis=1)
    x_cent_mm = float(np.sum(xs_mm * e_x) / max(np.sum(e_x), 1e-20))
    print(f"[AC orientation proof @ t={t_s[fi_chk]*1e6:.1f} us] x-energy centroid (z=40..120mm) = {x_cent_mm:+.2f} mm")
    assert x_cent_mm > 5.0, f"Unexpected AC steering centroid {x_cent_mm:+.2f} mm!"

    vmax_ac = float(np.percentile(np.abs(xz_pa[:, :, iz_fwd:]), 99.5))
    w_xz, h_xz = 384, int(round(384 * (zs_fwd_mm[-1] - zs_fwd_mm[0]) / (xs_mm[-1] - xs_mm[0])))
    w_xy, h_xy = 288, 288
    f_xz = make_feather_xz(h_xz, w_xz, margin_frac=0.04)
    f_xy = make_feather_xy(h_xy, w_xy, margin_frac=0.12)

    n_ac = len(t_s)
    for fi in range(n_ac):
        sl_xz = np.flipud(xz_pa[fi][:, iz_fwd:].T) / vmax_ac
        sl_xz_up = resize_float_bicubic(sl_xz, w_xz, h_xz)
        Image.fromarray(schlieren_rgba_from_signed(sl_xz_up, feather=f_xz), mode="RGBA").save(
            AC_XZ_DIR / f"ac_xz_{fi:04d}.png", compress_level=1
        )
        sl_xy = np.flipud(xy_pa[fi].T) / vmax_ac
        sl_xy_up = resize_float_bicubic(sl_xy, w_xy, h_xy)
        Image.fromarray(schlieren_rgba_from_signed(sl_xy_up, feather=f_xy), mode="RGBA").save(
            AC_XY_DIR / f"ac_xy_{fi:04d}.png", compress_level=1
        )
        if (fi + 1) % 180 == 0 or fi + 1 == n_ac:
            print(f"  [AC PNG] rendered {fi+1}/{n_ac} RGBA pairs ({time.perf_counter()-t0:.1f} s)", flush=True)

    # 3. Extract Regime B Nominal XZ RGBA texture sequence
    drb = np.load(SIM / "03_acoustic_fields/regime_b_xz_slices.npz")
    rb_angles = drb["angles_deg"]
    rb_xs, rb_zs = drb["xs"], drb["zs"]
    xz_nom_db = drb["xz_nom_db"]
    iz_mid = rb_zs >= 0.20
    lin_e = np.sum(10.0 ** (xz_nom_db[179][:, iz_mid] / 10.0), axis=1)
    rb_x_cent = float(np.sum(rb_xs * lin_e) / max(np.sum(lin_e), 1e-20))
    print(f"[RB orientation proof @ +15 deg] x-energy centroid (z>=0.20m) = {rb_x_cent:+.3f} m")
    assert rb_x_cent > 0.05, f"Unexpected RB steering centroid {rb_x_cent:+.3f} m!"

    w_rb, h_rb = 320, int(round(320 * (rb_zs[-1] - rb_zs[0]) / (rb_xs[-1] - rb_xs[0])))
    f_rb = make_feather_xz(h_rb, w_rb, margin_frac=0.04)
    for fi in range(len(rb_angles)):
        sl_rb = np.flipud(xz_nom_db[fi].T)
        sl_rb_up = resize_float_bicubic(sl_rb, w_rb, h_rb)
        Image.fromarray(beam_db_rgba(sl_rb_up, floor_db=-32.0, feather=f_rb), mode="RGBA").save(
            RB_XZ_DIR / f"rb_xz_{fi:04d}.png", compress_level=1
        )
        if (fi + 1) % 90 == 0:
            print(f"  [RB PNG] rendered {fi+1}/{len(rb_angles)} RGBA frames ({time.perf_counter()-t0:.1f} s)", flush=True)

    # 4. Write asset_manifest.json (all bounds in METERS, PCB face z = 0)
    total_bytes = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
    manifest = {
        "hardware": {
            "emitter_glb": "../01_cad_export/hex37_emitter.glb",
            "carrier_glb": "../01_cad_export/hex37_carrier.glb",
            "stack_gap_m": float(coords["stack_gap_mm"]) * 1e-3,
            "board_center_kicad_mm": coords["board_center_kicad_mm"],
            "mounting_holes_m": [
                {"ref": h["ref"], "x_m": h["dx_mm"] * 1e-3, "y_m": h["dy_mm"] * 1e-3}
                for h in coords["mounting_holes"]
            ],
            "transducers_m": [
                {"x_m": tr["dx_mm"] * 1e-3, "y_m": tr["dy_mm"] * 1e-3, "w": tr["hann_weight"]}
                for tr in coords["transducers"]
            ],
        },
        "regime_ac": {
            "n_frames": int(n_ac),
            "t_us": [round(float(v * 1e6), 2) for v in t_s],
            "t_kill_us": round(float(dac["t_kill_s"]) * 1e6, 2),
            "vmax_pa": round(vmax_ac, 2),
            "metrics": json.loads(str(dac["metrics"])),
            "i_ref_ma": [round(float(v * 1e3), 3) for v in dac["i_ref_a"]],
            "p_axis_30_pa": [round(float(v), 2) for v in dac["p_axis_30_pa"]],
            "xz_dir": "tex_ac_xz",
            "xz_pattern": "ac_xz_{idx:04d}.png",
            "xz_bounds_m": [float(xs_mm[0]) * 1e-3, float(xs_mm[-1]) * 1e-3, float(zs_fwd_mm[0]) * 1e-3, float(zs_fwd_mm[-1]) * 1e-3],
            "xz_px": [w_xz, h_xz],
            "xy_dir": "tex_ac_xy",
            "xy_pattern": "ac_xy_{idx:04d}.png",
            "xy_z_m": float(dac["z_xy_mm"]) * 1e-3,
            "xy_bounds_m": [float(xs_mm[0]) * 1e-3, float(xs_mm[-1]) * 1e-3, float(ys_mm[0]) * 1e-3, float(ys_mm[-1]) * 1e-3],
            "xy_px": [w_xy, h_xy],
        },
        "regime_b": {
            "n_angles": len(rb_angles),
            "angles_deg": [round(float(v), 4) for v in rb_angles],
            "iso_levels_db": ISO_LEVELS_DB,
            "shell_stats": shell_stats,
            "vti_clip_report": clip_report,
            "shells": ply_index,
            "xz_dir": "tex_rb_xz",
            "xz_pattern": "rb_xz_{idx:04d}.png",
            "xz_bounds_m": [float(rb_xs[0]), float(rb_xs[-1]), float(rb_zs[0]), float(rb_zs[-1])],
            "xz_px": [w_rb, h_rb],
        },
        "total_bytes": int(total_bytes),
    }
    (OUT / "asset_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"ASSETS_OK: {OUT} ({total_bytes/1e6:.1f} MB total) in {time.perf_counter()-t0:.1f} s")


if __name__ == "__main__":
    main()
