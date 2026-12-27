#!/usr/bin/env python3
"""Stage 3C: Hex-37 3D nonlinear Westervelt k-Wave (Regime A birth + Regime C async kill)."""
import json
import math
import time
from pathlib import Path
import numpy as np
import pyvista as pv

from kwave.kgrid import kWaveGrid
from kwave.kmedium import kWaveMedium
from kwave.ksensor import kSensor
from kwave.ksource import kSource
from kwave.kspaceFirstOrder3D import kspaceFirstOrder3D
from kwave.options.simulation_options import SimulationOptions
from kwave.options.simulation_execution_options import SimulationExecutionOptions

PYR = Path("/mnt/d/CORTICAL EXOSLEEVE/CORTICAL EXOSLEEVE/phonic_aegis_pyramid_v5_2")
SIM = PYR / "07_hex37_digital_twin_video"
COORDS = json.loads((SIM / "01_cad_export/hex37_coords.json").read_text())
SPICE_TXT = SIM / "02_spice_drive/hex37_spice_transient.txt"
OUT = SIM / "03_acoustic_fields"
OUT_VTI = OUT / "regime_ac_vti"
OUT_VTI.mkdir(parents=True, exist_ok=True)

# Air & hardware constants (20 C, ISO 9613-1 @ 40 kHz)
C0 = 343.8
RHO0 = 1.204
FC = 40_000.0
TC = 1.0 / FC               # 25.0 us
PISTON_A = 0.0042           # 8.4 mm effective radiating diameter
STEER_DEG = 15.0
T_KILL = 354.0e-6           # mid-pulse async hw_safe_n trip (matches ngspice Stage 2)

# TC4427 + MA40S4S BVD parameters (from tc4427_ma40s4s_bvd.inc)
VDD = 12.0
R_TOT = 1000.0 + 14.0       # Rm + 2 * TC4427 Ron (7 ohm)
LM = 45.0e-3
CM = 351.8e-12
D_MAX = 833.0 / 1250.0      # 0.6664 (H3 null)


def simulate_bvd_rk4(t_end: float, dt_ode: float, duties: np.ndarray, delays_s: np.ndarray):
    """Vectorized 37-ch series RLC BVD ODE matching TC4427 3-level BTL + simultaneous kill."""
    n_steps = int(round(t_end / dt_ode)) + 1
    t = np.arange(n_steps, dtype=np.float64) * dt_ode
    n_ch = len(duties)
    q = np.zeros(n_ch, dtype=np.float64)
    i = np.zeros(n_ch, dtype=np.float64)
    i_hist = np.empty((n_ch, n_steps), dtype=np.float64)
    pulse_w = duties * (0.5 * TC)

    def v_th_at(ts: float) -> np.ndarray:
        if ts >= T_KILL:
            return np.zeros(n_ch, dtype=np.float64)
        ph = (ts - delays_s) % TC
        v = np.zeros(n_ch, dtype=np.float64)
        v[ph < pulse_w] = VDD
        v[(ph >= 0.5 * TC) & (ph < 0.5 * TC + pulse_w)] = -VDD
        return v

    for k, ts in enumerate(t):
        i_hist[:, k] = i
        if k == n_steps - 1:
            break
        v0 = v_th_at(ts)
        vm = v_th_at(ts + 0.5 * dt_ode)
        v1 = v_th_at(ts + dt_ode)

        k1_q, k1_i = i, (v0 - R_TOT * i - q / CM) / LM
        q2, i2 = q + 0.5 * dt_ode * k1_q, i + 0.5 * dt_ode * k1_i
        k2_q, k2_i = i2, (vm - R_TOT * i2 - q2 / CM) / LM
        q3, i3 = q + 0.5 * dt_ode * k2_q, i + 0.5 * dt_ode * k2_i
        k3_q, k3_i = i3, (vm - R_TOT * i3 - q3 / CM) / LM
        q4, i4 = q + dt_ode * k3_q, i + dt_ode * k3_i
        k4_q, k4_i = i4, (v1 - R_TOT * i4 - q4 / CM) / LM

        q += (dt_ode / 6.0) * (k1_q + 2.0 * k2_q + 2.0 * k3_q + k4_q)
        i += (dt_ode / 6.0) * (k1_i + 2.0 * k2_i + 2.0 * k3_i + k4_i)
    return t, i_hist


def verify_bvd_against_ngspice(t_ode: np.ndarray, i_ref: np.ndarray):
    raw = np.loadtxt(SPICE_TXT, skiprows=1)
    t_sp, i_sp = raw[:, 0], raw[:, 3]
    _, uniq = np.unique(t_sp, return_index=True)
    i_sp_u = np.interp(t_ode, t_sp[uniq], i_sp[uniq])
    nrmse = np.sqrt(np.mean((i_ref - i_sp_u) ** 2)) / np.sqrt(np.mean(i_sp_u ** 2)) * 100.0
    i_pre_ode = np.sqrt(np.mean(i_ref[(t_ode >= 300e-6) & (t_ode < 350e-6)] ** 2)) * 1e3
    i_pre_sp = np.sqrt(np.mean(i_sp_u[(t_ode >= 300e-6) & (t_ode < 350e-6)] ** 2)) * 1e3
    print(f"[BVD ODE vs ngspice-42] NRMSE={nrmse:.2f}% | i_pre ODE={i_pre_ode:.3f} mA vs ngspice={i_pre_sp:.3f} mA")
    assert nrmse < 5.0, f"BVD ODE deviated from ngspice-42 ({nrmse:.2f}%)"
    return i_pre_ode


def main():
    t_start = time.perf_counter()
    Nx, Ny, Nz = 96, 96, 160
    dx = 1.5e-3
    dt = 0.6e-6         # CFL = 0.1375; 41.67 steps / 40 kHz cycle
    Nt = 1084           # 650.4 us (0..354 us drive + 354..650 us kill ring-down)
    t_kw = np.arange(Nt, dtype=np.float64) * dt

    kgrid = kWaveGrid([Nx, Ny, Nz], [dx, dx, dx])
    kgrid.setTime(Nt, dt)
    medium = kWaveMedium(sound_speed=C0, density=RHO0, BonA=0.4, alpha_coeff=8.1875, alpha_power=2.0)

    # Exact 37 KiCad coordinates -> FPGA modulo-25us phase delays & HANN025 pulse-width taper
    xs_m = np.array([t["dx_mm"] * 1e-3 for t in COORDS["transducers"]])
    ys_m = np.array([t["dy_mm"] * 1e-3 for t in COORDS["transducers"]])
    weights = np.array([t["hann_weight"] for t in COORDS["transducers"]])
    sin_dmax = math.sin(0.5 * math.pi * D_MAX)
    duties = (2.0 / math.pi) * np.arcsin(np.clip(weights * sin_dmax, 0.0, 1.0))
    # Match verified Regime B sign: advancing elements at +X steers main lobe toward +X
    delays_s = (+xs_m * math.sin(math.radians(STEER_DEG)) / C0) % TC

    # Validate ODE against ngspice-42 on reference unapodized channel (w=1, delay=0)
    t_ode, i_ref = simulate_bvd_rk4(t_kw[-1], 50e-9, np.array([D_MAX]), np.array([0.0]))
    i_pre_ma = verify_bvd_against_ngspice(t_ode, i_ref[0])

    # Run all 37 channels with real HANN025 duty taper, mod-25us phase, and simultaneous t=354 us kill
    t_ode, i_37 = simulate_bvd_rk4(t_kw[-1], 50e-9, duties, delays_s)
    i_37_kw = np.empty((37, Nt), dtype=np.float64)
    for ch in range(37):
        i_37_kw[ch] = np.interp(t_kw, t_ode, i_37[ch])

    # Build non-overlapping 21-voxel (di^2+dj^2 <= 5) piston disks at z_emit=14
    z_emit = 14
    z_xy = z_emit + 16  # 24 mm off PCB face
    cx_idx, cy_idx = Nx // 2, Ny // 2
    offsets = [(di, dj) for di in range(-2, 3) for dj in range(-2, 3) if di * di + dj * dj <= 5]
    n_vox_el = len(offsets)  # 21 voxels = 47.25 mm^2

    # Calibrate single-element velocity so 10 Vrms -> 120 dB SPL (20 Pa_rms) @ 0.30 m, conserving volume velocity
    k0 = 2.0 * math.pi * FC / C0
    p_peak_030 = 20.0 * math.sqrt(2.0) * (9.663 / 10.0)
    v_face_peak = p_peak_030 / (RHO0 * C0 * k0 * PISTON_A ** 2 / (2.0 * 0.30))
    area_corr = (math.pi * PISTON_A ** 2) / (n_vox_el * dx * dx)
    i_ref_peak = np.max(np.abs(i_ref[0][(t_ode >= 300e-6) & (t_ode < 350e-6)]))
    v_scale = (v_face_peak * area_corr) / i_ref_peak
    print(f"[Velocity calibration] n_vox/el={n_vox_el} | area_corr={area_corr:.3f} | v_peak_el(w=1)={v_face_peak:.2f} m/s | v_cmd_vox={v_face_peak*area_corr:.2f} m/s")

    u_mask = np.zeros((Nx, Ny, Nz), dtype=bool)
    el_centers_vox = []
    # Map each voxel in u_mask to its element index (guaranteed Fortran order for k-Wave!)
    el_map = np.full((Nx, Ny, Nz), -1, dtype=np.int32)
    overlaps = 0
    for ch in range(37):
        ix0 = cx_idx + int(round(xs_m[ch] / dx))
        iy0 = cy_idx + int(round(ys_m[ch] / dx))
        el_centers_vox.append((ix0, iy0))
        for di, dj in offsets:
            if u_mask[ix0 + di, iy0 + dj, z_emit]:
                overlaps += 1
            u_mask[ix0 + di, iy0 + dj, z_emit] = True
            el_map[ix0 + di, iy0 + dj, z_emit] = ch
    assert overlaps == 0, f"Transducer disk overlap detected: {overlaps} voxels!"
    print(f"[Grid check] 37 elements placed, {int(u_mask.sum())} active source voxels, overlaps=0, z_emit={z_emit}, z_xy={z_xy}")

    # Fill uz strictly in Fortran order to match k-Wave's linear mask index
    active_el_ids_f = el_map.ravel(order="F")[np.flatnonzero(u_mask.ravel(order="F"))]
    uz = (i_37_kw[active_el_ids_f] * v_scale).astype(np.float32)

    source = kSource()
    source.u_mode = "additive"
    source.u_mask = u_mask
    source.ux = np.zeros_like(uz)
    source.uy = np.zeros_like(uz)
    source.uz = uz

    # Record XZ (Y=cy_idx) and XY (Z=z_xy) planes in one pass
    s_mask = np.zeros((Nx, Ny, Nz), dtype=bool)
    s_mask[:, cy_idx, :] = True
    s_mask[:, :, z_xy] = True
    mask_idx_f = np.flatnonzero(s_mask.ravel(order="F"))
    idx_flat = np.full(s_mask.size, -1, dtype=np.int32)
    idx_flat[mask_idx_f] = np.arange(len(mask_idx_f), dtype=np.int32)
    idx_vol_f = idx_flat.reshape((Nx, Ny, Nz), order="F")
    xz_idx = idx_vol_f[:, cy_idx, :]
    xy_idx = idx_vol_f[:, :, z_xy]
    assert np.all(xz_idx >= 0) and np.all(xy_idx >= 0)

    sensor = kSensor(mask=s_mask)
    sensor.record = ["p"]
    sim_opts = SimulationOptions(pml_size=10, data_cast="single", save_to_disk=True)
    exec_opts = SimulationExecutionOptions(is_gpu_simulation=False, num_threads=8, show_sim_log=False, delete_data=True)

    print(f"Launching 3D nonlinear k-Wave ({Nx}x{Ny}x{Nz}, dx={dx*1e3:.2f}mm, Nt={Nt}, {t_kw[-1]*1e6:.1f} us, {len(mask_idx_f)} sensor vox)...")
    t_kw0 = time.perf_counter()
    res = kspaceFirstOrder3D(kgrid, source, sensor, medium, sim_opts, exec_opts)
    kw_wall = time.perf_counter() - t_kw0
    p_raw = res["p"]
    assert p_raw.shape == (Nt, len(mask_idx_f)), f"Unexpected p shape {p_raw.shape}"
    assert np.isfinite(p_raw).all(), "Non-finite pressure detected in k-Wave output!"
    print(f"[k-Wave solve OK] wall={kw_wall:.1f} s ({kw_wall/Nt:.3f} s/step) | p.shape={p_raw.shape} | max|p|={np.max(np.abs(p_raw)):.1f} Pa")

    # Sanity-verify Fortran vs C flattening using wave energy confinement at t=45 us (step 75)
    chk_step = 75
    tmp_f = np.zeros(s_mask.size, dtype=np.float32)
    tmp_f[mask_idx_f] = p_raw[chk_step]
    vol_f = tmp_f.reshape((Nx, Ny, Nz), order="F")
    e_near_f = float(np.sum(vol_f[:, :, :z_emit + 20] ** 2)) / max(float(np.sum(vol_f ** 2)), 1e-20)

    mask_idx_c = np.flatnonzero(s_mask.ravel(order="C"))
    tmp_c = np.zeros(s_mask.size, dtype=np.float32)
    tmp_c[mask_idx_c] = p_raw[chk_step]
    vol_c = tmp_c.reshape((Nx, Ny, Nz), order="C")
    e_near_c = float(np.sum(vol_c[:, :, :z_emit + 20] ** 2)) / max(float(np.sum(vol_c ** 2)), 1e-20)
    print(f"[Index-order proof @ t={chk_step*dt*1e6:.0f} us] near-emitter energy: order='F'={e_near_f*100:.1f}% vs order='C'={e_near_c*100:.1f}%")
    assert e_near_f > 0.90 and e_near_f > e_near_c, "Sensor unpacking order check failed!"

    # Unpack full-time XZ and XY planes
    xz_full = p_raw[:, xz_idx]   # (Nt, Nx, Nz)
    xy_full = p_raw[:, xy_idx]   # (Nt, Nx, Ny)

    # Quantitative physics verification on the steered +15 deg axis
    def probe_series(z_mm: float, x_mm: float):
        iz = z_emit + int(round(z_mm / (dx * 1e3)))
        ix = cx_idx + int(round(x_mm / (dx * 1e3)))
        return xz_full[:, ix, iz], ix, iz

    # 1. Beam steering angle peak at z = 90 mm over steady window (280..540 us)
    iz_90 = z_emit + int(round(90.0 / (dx * 1e3)))
    win_90 = (t_kw >= 280e-6) & (t_kw < 540e-6)
    x_rms_90 = np.sqrt(np.mean(xz_full[win_90, :, iz_90] ** 2, axis=0))
    xs_rel_mm = (np.arange(Nx) - cx_idx) * dx * 1e3
    ix_pk = int(np.argmax(x_rms_90))
    x_pk_mm = float(xs_rel_mm[ix_pk])
    ang_meas = math.degrees(math.atan2(x_pk_mm, 90.0))
    spl_90 = 20.0 * math.log10(max(float(x_rms_90[ix_pk]), 1e-6) / 20e-6)
    print(f"[Steer check @ z=90 mm] x_peak={x_pk_mm:+.1f} mm -> θ={ang_meas:+.1f}° (cmd +15.0°) | RMS={x_rms_90[ix_pk]:.1f} Pa ({spl_90:.1f} dB SPL)")
    assert 10.0 <= ang_meas <= 20.0, f"Steering sign/angle failed: {ang_meas:+.1f}°"
    print(f"[Spatial Nyquist] f_Nyq={C0/(2*dx)*1e-3:.1f} kHz (2f0=80 kHz resolved; 3f0=120 kHz NOT spatially resolved)")

    # 2. Nonlinear harmonic check @ z = 60 mm on steered axis (steady 250..500 us = 10 cycles)
    x_60 = 60.0 * math.tan(math.radians(ang_meas))
    p_60, _, _ = probe_series(60.0, x_60)
    win_ff = (t_kw >= 250e-6) & (t_kw < 500e-6)
    sig_ff = p_60[win_ff]
    spec = np.abs(np.fft.rfft(sig_ff * np.hanning(len(sig_ff))))
    freqs = np.fft.rfftfreq(len(sig_ff), d=dt)
    f1_amp = float(np.max(spec[(freqs >= 36e3) & (freqs <= 44e3)]))
    f2_amp = float(np.max(spec[(freqs >= 76e3) & (freqs <= 84e3)]))
    f3_amp = float(np.max(spec[(freqs >= 116e3) & (freqs <= 124e3)]))
    h2_dbc = 20.0 * math.log10(max(f2_amp, 1e-12) / max(f1_amp, 1e-12))
    h3_dbc = 20.0 * math.log10(max(f3_amp, 1e-12) / max(f1_amp, 1e-12))
    p60_rms = float(np.sqrt(np.mean(sig_ff ** 2)))
    print(f"[Nonlinear FFT @ z=60 mm] RMS={p60_rms:.1f} Pa ({20*math.log10(p60_rms/20e-6):.1f} dB SPL) | 2f0(80kHz)={h2_dbc:.2f} dBc | 3f0(120kHz)={h3_dbc:.2f} dBc")

    # 3. Post-kill acoustic decay @ z = 30 mm (kill arrives ~441 us)
    p_30, _, _ = probe_series(30.0, 30.0 * math.tan(math.radians(ang_meas)))
    pre30 = float(np.sqrt(np.mean(p_30[(t_kw >= 280e-6) & (t_kw < 400e-6)] ** 2)))
    post30 = float(np.sqrt(np.mean(p_30[(t_kw >= 580e-6) & (t_kw < 645e-6)] ** 2)))
    print(f"[Kill acoustic decay @ z=30 mm] pre={pre30:.1f} Pa -> post(+140..205us)={post30:.1f} Pa ({20*math.log10(max(post30,1e-6)/max(pre30,1e-6)):.2f} dB)")

    # Export downsampled sequence (every 2 steps = 1.2 us/frame -> 542 frames = 9.03 s @ 60 fps = 13,889x slow-mo)
    stride = 2
    t_save = t_kw[::stride]
    xz_save = xz_full[::stride].astype(np.float32)
    xy_save = xy_full[::stride].astype(np.float32)
    # Reference channel (ch0 / center element) BVD electrical trace for HUD cursor sync
    i_ref_save = i_37_kw[0, ::stride].astype(np.float32)
    p_axis_30 = p_30[::stride].astype(np.float32)
    xs_mm_axis = (np.arange(Nx) - cx_idx) * dx * 1e3
    ys_mm_axis = (np.arange(Ny) - cy_idx) * dx * 1e3
    zs_mm_axis = (np.arange(Nz) - z_emit) * dx * 1e3

    np.savez_compressed(
        OUT / "regime_ac_kwave.npz",
        t_s=t_save, xs_mm=xs_mm_axis, ys_mm=ys_mm_axis, zs_mm=zs_mm_axis,
        xz_pa=xz_save, xy_pa=xy_save,
        t_kill_s=T_KILL, steer_deg=STEER_DEG, z_xy_mm=(z_xy - z_emit) * dx * 1e3,
        dx_m=dx, dt_s=dt, stride=stride,
        i_ref_a=i_ref_save, p_axis_30_pa=p_axis_30,
        metrics=json.dumps({
            "ang_meas_deg": round(ang_meas, 2),
            "spl_90_db": round(spl_90, 2),
            "h2_dbc": round(h2_dbc, 2),
            "h3_dbc": round(h3_dbc, 2),
            "kill_decay_db": round(20 * math.log10(max(post30, 1e-6) / max(pre30, 1e-6)), 2),
            "max_pa_abs": round(float(np.max(np.abs(xz_save))), 2),
            "p99_pa_abs": round(float(np.percentile(np.abs(xz_save), 99.5)), 2),
        }),
    )

    # Save 6 ParaView-ready XZ snapshot .vti files
    for t_us_snap in (120, 240, 348, 420, 520, 620):
        fi = int(np.argmin(np.abs(t_save * 1e6 - t_us_snap)))
        g = pv.ImageData(dimensions=(Nx, 1, Nz), spacing=(dx, dx, dx), origin=(xs_mm_axis[0]*1e-3, 0.0, zs_mm_axis[0]*1e-3))
        g.point_data["pressure_pa"] = xz_save[fi].ravel(order="F")
        g.save(str(OUT_VTI / f"kwave_xz_{t_us_snap:03d}us.vti"))

    print(f"REGIME_AC_OK: saved regime_ac_kwave.npz ({(OUT/'regime_ac_kwave.npz').stat().st_size/1e6:.1f} MB, {len(t_save)} frames) + 6 .vti snapshots in {time.perf_counter()-t_start:.1f} s")
    print(f"Color scale tip: max|p|={np.max(np.abs(xz_save)):.1f} Pa | 99.5th pct={np.percentile(np.abs(xz_save),99.5):.1f} Pa")


if __name__ == "__main__":
    main()
