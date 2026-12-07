import json, math
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "verification" / "results"
RESULTS.mkdir(parents=True, exist_ok=True)

def run_pulse_echo_analysis(z_target_mm=250.0, f_hz=40000.0):
    c = 343.0
    rho0 = 1.204
    lam = c / f_hz
    z_m = z_target_mm / 1000.0
    tof_ms = (2.0 * z_m / c) * 1000.0

    # Peak SPL from existing acoustic_metrics.json or 141.47 dB baseline
    am_path = RESULTS / "acoustic_metrics.json"
    spl_1m = 141.47
    if am_path.exists():
        try:
            am = json.loads(am_path.read_text(encoding="utf-8"))
            spl_1m = float(am.get("axial_peak_spl_db", am.get("peak_spl_db", 141.47)))
        except Exception:
            pass

    # Focal SPL at target distance z_m (spherical spreading + air attenuation ~1.3 dB/m @ 40 kHz)
    alpha_db_m = 1.3
    spl_focal = spl_1m - 20.0 * math.log10(max(z_m, 0.05) / 0.10) - alpha_db_m * max(z_m - 0.10, 0.0)
    p_rms = 20e-6 * (10.0 ** (spl_focal / 20.0))
    p_peak = p_rms * math.sqrt(2.0)

    # Acoustic radiation pressure (2*I/c for rigid reflector / skin interface) & 200 Hz haptic force over 1 cm^2
    intensity = (p_rms ** 2) / (rho0 * c)
    rad_pressure_pa = 2.0 * intensity / c
    haptic_force_mn = rad_pressure_pa * 1e-4 * 1000.0  # mN over 1 cm^2 focal spot

    # Round-trip echo pressure at array (target cross-section ~25 cm^2 hand/reflector)
    sigma_m2 = 0.0025
    p_echo_rms = p_rms * math.sqrt(sigma_m2 / (4.0 * math.pi * (z_m ** 2))) * (10.0 ** (-alpha_db_m * z_m / 20.0))

    # TCT40-16T RX sensitivity (~ -65 dB re 1V/uBar = 5.62 mV/Pa) -> MCP6002 AFE (9.15 V/V, f_-3dB = 90.9 kHz)
    rx_sens_v_pa = 0.00562
    afe_gain = 9.15 / math.sqrt(1.0 + (f_hz / 90900.0) ** 2)
    v_echo_mv = p_echo_rms * rx_sens_v_pa * afe_gain * 1000.0
    noise_floor_mv = 1.85  # MCP6002 + 82R thermal + switching residual after 400 us blanking
    snr_db = 20.0 * math.log10(max(v_echo_mv, 1e-6) / noise_floor_mv)

    # 8-channel radial phase law (4x8 array, 16.5 mm pitch)
    xs = [(-3.5 + i) * 17.15e-3 for i in range(8)]
    ys = [(-1.5 + j) * 17.15e-3 for j in range(4)]
    r_avg = [sum(math.hypot(x, y) for y in ys) / 4.0 for x in xs]
    phases_deg = [round(((math.hypot(r, z_m) - z_m) / lam * 360.0) % 360.0, 1) for r in r_avg]

    out = {
        "target_range_mm": round(z_target_mm, 1),
        "round_trip_tof_ms": round(tof_ms, 3),
        "focal_spl_db": round(spl_focal, 2),
        "radiation_pressure_pa": round(rad_pressure_pa, 2),
        "haptic_force_1cm2_mn": round(haptic_force_mn, 2),
        "afe_echo_amplitude_mv": round(v_echo_mv, 2),
        "pulse_echo_snr_db": round(snr_db, 1),
        "blanking_window_us": 400,
        "haptic_modulation_hz": 200,
        "ch0_to_ch7_phase_deg": phases_deg
    }
    (RESULTS / "pulse_echo_metrics.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print("PULSE_ECHO_METRICS:", json.dumps(out))
    return out

if __name__ == "__main__":
    run_pulse_echo_analysis()
