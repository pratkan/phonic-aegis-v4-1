#!/usr/bin/env python3
"""Stage 3A: Exact Hex-37 Regime B Steering (Nominal vs Monte Carlo) + k-Wave CPU Bench."""
import inspect
import json
import math
import time
from pathlib import Path
import numpy as np
from scipy.special import j1
import pyvista as pv

PYR = Path("/mnt/d/CORTICAL EXOSLEEVE/CORTICAL EXOSLEEVE/phonic_aegis_pyramid_v5_2")
SIM = PYR / "07_hex37_digital_twin_video"
COORDS = json.loads((SIM / "01_cad_export/hex37_coords.json").read_text())
SPICE_TXT = SIM / "02_spice_drive/hex37_spice_transient.txt"
OUT = SIM / "03_acoustic_fields"
OUT_VTI = OUT / "regime_b_nominal_vti"
OUT_VTI.mkdir(parents=True, exist_ok=True)

C0 = 343.8            # m/s
RHO0 = 1.204          # kg/m^3
FC = 40_000.0         # Hz
K0 = 2.0 * math.pi * FC / C0
ALPHA_DB_M = 1.31     # ISO 9613-1 @ 40 kHz
PISTON_A = 0.0042     # 8.4 mm effective radiating diameter (sensitivity parameter; ~4.7 mm matches 80 deg -6 dB spec)


def piston_dir(sin_th: np.ndarray) -> np.ndarray:
    u = K0 * PISTON_A * np.clip(sin_th, 0.0, 1.0)
    out = np.ones_like(u)
    nz = u > 1e-8
    out[nz] = 2.0 * j1(u[nz]) / u[nz]
    return out


def verify_spice_uniform():
    raw = np.loadtxt(SPICE_TXT, skiprows=1)
    t_us, _, v_btl, i_mot, _ = raw[:, 0] * 1e6, raw[:, 1], raw[:, 2], raw[:, 3], raw[:, 4]
    _, uniq = np.unique(t_us, return_index=True)
    t_u = np.arange(0.0, 650.0, 0.05)  # uniform 50 ns grid
    i_u = np.interp(t_u, t_us[uniq], i_mot[uniq])
    v_u = np.interp(t_u, t_us[uniq], v_btl[uniq])
    v_rms = np.sqrt(np.mean(v_u[(t_u >= 300) & (t_u < 350)] ** 2))
    i_pre = np.sqrt(np.mean(i_u[(t_u >= 300) & (t_u < 350)] ** 2))
    i_post = np.sqrt(np.mean(i_u[(t_u >= 554) & (t_u < 604)] ** 2))
    print(f"[SPICE uniform-grid check] v_btl_rms={v_rms:.3f} V | i_pre={i_pre*1e3:.3f} mA | i_post(+200..250us)={i_post*1e3:.3f} mA | decay={20*math.log10(i_post/i_pre):.2f} dB")


def farfield_metrics(coords_m, weights, gain, phase_err, steer_deg, r_m=0.60):
    """Exact arc scan at r=0.60 m (Fraunhofer D^2/lambda = 0.59 m) in Y=0 plane."""
    az = np.linspace(-60.0, 60.0, 961)  # 0.125 deg resolution
    pts = np.column_stack([r_m * np.sin(np.deg2rad(az)), np.zeros_like(az), r_m * np.cos(np.deg2rad(az))])
    steer_phi = +K0 * coords_m[:, 0] * math.sin(math.radians(steer_deg))  # +phi advances delay -> steers toward +X
    p = np.zeros(len(az), dtype=np.complex128)
    for i in range(len(coords_m)):
        d = pts - coords_m[i]
        r = np.linalg.norm(d, axis=-1)
        sth = np.sqrt(d[:, 0] ** 2 + d[:, 1] ** 2) / r
        atten = 10.0 ** (-ALPHA_DB_M * r / 20.0)
        p += weights[i] * gain[i] * piston_dir(sth) * atten * np.exp(1j * (K0 * r + steer_phi[i] + phase_err[i])) / r
    db = 20.0 * np.log10(np.maximum(np.abs(p) / np.max(np.abs(p)), 1e-6))
    ipk = int(np.argmax(db))
    peak_deg = float(az[ipk])
    above3 = az[db >= -3.0]
    hpbw = float(above3[-1] - above3[0])
    # Sidelobe peak outside main lobe (beyond first null or > 12 deg from peak)
    # Find local nulls bracketing peak
    left = ipk
    while left > 1 and db[left - 1] <= db[left]:
        left -= 1
    right = ipk
    while right < len(db) - 2 and db[right + 1] <= db[right]:
        right += 1
    sl_mask = np.ones_like(db, dtype=bool)
    sl_mask[left:right + 1] = False
    psl = float(np.max(db[sl_mask]))
    return peak_deg, hpbw, psl, az, db


def run_regime_b(n_frames=180):
    t0 = time.perf_counter()
    coords_m = np.array([[t["dx_mm"] * 1e-3, t["dy_mm"] * 1e-3, 0.0] for t in COORDS["transducers"]])
    weights = np.array([t["hann_weight"] for t in COORDS["transducers"]])

    rng = np.random.default_rng(42)
    mc_gain = 10.0 ** (rng.normal(0.0, 1.0, size=37) / 20.0)   # ~+/-3 dB 3-sigma
    mc_phase = np.deg2rad(rng.normal(0.0, 10.0, size=37))       # ~+/-20% C0 spread

    print("=== [REGIME B: FAR-FIELD ARC VERIFICATION @ r=0.60 m (HANN025)] ===")
    for label, g, pe in [("Nominal ", np.ones(37), np.zeros(37)), ("MC_seed42", mc_gain, mc_phase)]:
        for deg in (-15.0, 0.0, 15.0):
            pk, bw, psl, _, _ = farfield_metrics(coords_m, weights, g, pe, deg)
            print(f"  {label} steer={deg:+5.1f} deg -> peak={pk:+6.2f} deg (err={pk-deg:+5.2f}) | HPBW={bw:4.2f} deg | PSL={psl:6.2f} dB")

    # 3D volumetric steering cube (81 x 41 x 101, 0.56 m x 0.28 m x 0.89 m)
    nx, ny, nz = 81, 41, 101
    xs = np.linspace(-0.28, 0.28, nx)
    ys = np.linspace(-0.14, 0.14, ny)
    zs = np.linspace(0.01, 0.90, nz)
    X, Y, Z = np.meshgrid(xs, ys, zs, indexing="ij")
    pts = np.stack([X.ravel(), Y.ravel(), Z.ravel()], axis=-1)

    G_nom = np.empty((37, len(pts)), dtype=np.complex64)
    for i in range(37):
        d = pts - coords_m[i]
        r = np.linalg.norm(d, axis=-1)
        sth = np.sqrt(d[:, 0] ** 2 + d[:, 1] ** 2) / np.maximum(r, 1e-6)
        atten = 10.0 ** (-ALPHA_DB_M * r / 20.0)
        G_nom[i] = (weights[i] * piston_dir(sth) * atten * np.exp(1j * K0 * r) / np.maximum(r, 1e-6)).astype(np.complex64)

    # Also build exact Y=0 center XZ plane matrix for fast nominal vs MC slice stack
    xs_s = np.linspace(-0.35, 0.35, 201)
    zs_s = np.linspace(0.01, 1.00, 241)
    Xs, Zs = np.meshgrid(xs_s, zs_s, indexing="ij")
    pts_s = np.stack([Xs.ravel(), np.zeros(Xs.size), Zs.ravel()], axis=-1)
    Gs_nom = np.empty((37, len(pts_s)), dtype=np.complex64)
    Gs_mc = np.empty((37, len(pts_s)), dtype=np.complex64)
    for i in range(37):
        d = pts_s - coords_m[i]
        r = np.linalg.norm(d, axis=-1)
        sth = np.abs(d[:, 0]) / np.maximum(r, 1e-6)
        atten = 10.0 ** (-ALPHA_DB_M * r / 20.0)
        base = weights[i] * piston_dir(sth) * atten * np.exp(1j * K0 * r) / np.maximum(r, 1e-6)
        Gs_nom[i] = base.astype(np.complex64)
        Gs_mc[i] = (base * mc_gain[i] * np.exp(1j * mc_phase[i])).astype(np.complex64)

    angles = np.linspace(-15.0, 15.0, n_frames)
    spacing = (float(xs[1] - xs[0]), float(ys[1] - ys[0]), float(zs[1] - zs[0]))
    origin = (float(xs[0]), float(ys[0]), float(zs[0]))

    xz_nom_db = np.empty((n_frames, len(xs_s), len(zs_s)), dtype=np.float32)
    xz_mc_db = np.empty((n_frames, len(xs_s), len(zs_s)), dtype=np.float32)

    for fi, deg in enumerate(angles):
        w_steer = np.exp(+1j * K0 * coords_m[:, 0] * math.sin(math.radians(deg))).astype(np.complex64)
        p_vol = np.abs(w_steer @ G_nom).reshape(nx, ny, nz)
        db_vol = 20.0 * np.log10(np.maximum(p_vol / p_vol.max(), 1e-4)).astype(np.float32)

        grid = pv.ImageData(dimensions=(nx, ny, nz), spacing=spacing, origin=origin)
        grid.point_data["spl_db_rel"] = db_vol.ravel(order="F")
        grid.save(str(OUT_VTI / f"steer_{fi:04d}.vti"))

        pn = np.abs(w_steer @ Gs_nom).reshape(len(xs_s), len(zs_s))
        pm = np.abs(w_steer @ Gs_mc).reshape(len(xs_s), len(zs_s))
        ref = pn.max()
        xz_nom_db[fi] = 20.0 * np.log10(np.maximum(pn / ref, 1e-4))
        xz_mc_db[fi] = 20.0 * np.log10(np.maximum(pm / ref, 1e-4))

    np.savez_compressed(
        OUT / "regime_b_xz_slices.npz",
        angles_deg=angles, xs=xs_s, zs=zs_s,
        xz_nom_db=xz_nom_db, xz_mc_db=xz_mc_db,
        mc_gain=mc_gain, mc_phase_deg=np.rad2deg(mc_phase),
    )
    print(f"Regime B done in {time.perf_counter()-t0:.2f} s: {n_frames} .vti files + regime_b_xz_slices.npz")


def bench_kwave():
    print("=== [K-WAVE 3D CPU BENCHMARK: 96x96x160, dx=1.5 mm, 10 steps] ===")
    import kwave
    from kwave.kgrid import kWaveGrid
    from kwave.kmedium import kWaveMedium
    from kwave.ksensor import kSensor
    from kwave.ksource import kSource
    from kwave.kspaceFirstOrder3D import kspaceFirstOrder3D
    from kwave.options.simulation_options import SimulationOptions
    from kwave.options.simulation_execution_options import SimulationExecutionOptions

    print(f"kwave version: {getattr(kwave, '__version__', 'unknown')}")
    print(f"SimulationExecutionOptions sig: {inspect.signature(SimulationExecutionOptions.__init__)}")

    Nx, Ny, Nz = 96, 96, 160
    dx = 1.5e-3
    Nt, dt = 10, 0.6e-6
    kgrid = kWaveGrid([Nx, Ny, Nz], [dx, dx, dx])
    kgrid.setTime(Nt, dt)

    medium = kWaveMedium(sound_speed=C0, density=RHO0, BonA=0.4, alpha_coeff=8.1875, alpha_power=2.0)

    u_mask = np.zeros((Nx, Ny, Nz), dtype=bool)
    u_mask[46:51, 46:51, 12] = True
    source = kSource()
    source.u_mask = u_mask
    source.uz = np.full((int(u_mask.sum()), Nt), 0.1, dtype=np.float32)

    s_mask = np.zeros((Nx, Ny, Nz), dtype=bool)
    s_mask[:, Ny // 2, :] = True
    sensor = kSensor(mask=s_mask)
    sensor.record = ["p"]

    sim_opts = SimulationOptions(pml_size=10, data_cast="single", save_to_disk=True)
    exec_opts = SimulationExecutionOptions(is_gpu_simulation=False)

    t0 = time.perf_counter()
    res = kspaceFirstOrder3D(kgrid, source, sensor, medium, sim_opts, exec_opts)
    elapsed = time.perf_counter() - t0
    p = res["p"]
    print(f"Bench OK: wall={elapsed:.2f} s ({elapsed/Nt:.3f} s/step including startup) | p.shape={p.shape} | dtype={p.dtype} | finite={bool(np.isfinite(p).all())} | max|p|={float(np.max(np.abs(p))):.3f} Pa")
    print(f"Projected 1084 steps (~650 us full drive+kill): ~{elapsed/Nt*1084/60:.1f} min (upper bound incl. startup overhead)")


if __name__ == "__main__":
    verify_spice_uniform()
    run_regime_b(n_frames=180)
    bench_kwave()
