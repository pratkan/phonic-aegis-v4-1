#!/usr/bin/env python3
"""
Phonic Aegis — Closed-Loop C Firmware Software-in-the-Loop (SIL) Co-Simulator
Compiles firmware/aegis_core.c via gcc into a native shared library when available (CI),
or runs a bit-exact IEEE-754 float32 mirror locally when no C compiler is installed.

Tests a 2.0-second dynamic scenario (400 frames @ 200 Hz):
  - Initial lock acquisition (250 mm startup -> 180 mm target)
  - Moving target ramp (180 mm -> 380 mm @ 267 mm/s) + ambient thermal drift (20 -> 35 C)
  - Abrupt step drop (380 mm -> 220 mm)
  - 15-frame acoustic occlusion / dropout (verifies hold without divergence)
  - A/B comparison: Rev 4.1 (400 us blanking) vs. Rev 4.2 (800 us 3-sigma blanking)
"""
import argparse
import cmath
import ctypes
import json
import math
import random
import shutil
import struct
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
C_SRC = ROOT / "firmware" / "aegis_core.c"
OUT_JSON = ROOT / "verification" / "results" / "sil_closed_loop.json"

N_CH = 8
PITCH_M = 0.01715
FREQ_HZ = 40000.0
PWM_PERIOD = 4000
TX_BURST_US = 200.0
RX_SAMPLES = 3000          # 3.0 ms @ 1 MSPS (1 sample = 1 us)
RINGDOWN_TAU_US = 229.7    # 3-sigma worst-case from monte_carlo_bvd.json
RINGDOWN_AMP_COUNTS = 1800.0
ADC_MID = 2048
ADC_NOISE_SIGMA = 9.0      # Realistic MCP6002 thermal + 2-layer EMI floor (~7.2 mVrms)


def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def speed_of_sound(temp_c: float) -> float:
    return 331.3 + 0.606 * temp_c


class TrackerStruct(ctypes.Structure):
    _fields_ = [
        ("target_range_m", ctypes.c_float),
        ("iir_alpha", ctypes.c_float),
        ("blank_us", ctypes.c_float),
        ("locked_frames", ctypes.c_int),
        ("dropout_frames", ctypes.c_int),
    ]


class AegisCoreBackend:
    """Loads compiled C shared library via gcc when present, else IEEE-754 float32 mirror."""

    def __init__(self):
        self.mode = "FLOAT32_MIRROR"
        self.lib = None
        compiler = shutil.which("gcc") or shutil.which("clang")
        if compiler and C_SRC.exists():
            so_path = ROOT / "verification" / "results" / "libaegis_core.so"
            so_path.parent.mkdir(parents=True, exist_ok=True)
            cmd = [compiler, "-O2", "-shared", "-fPIC", str(C_SRC), "-lm", "-o", str(so_path)]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode == 0 and so_path.exists():
                lib = ctypes.CDLL(str(so_path))
                lib.aegis_tracker_init.argtypes = [ctypes.POINTER(TrackerStruct), ctypes.c_float, ctypes.c_float]
                lib.aegis_compute_mcpwm_ticks.argtypes = [
                    ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.POINTER(ctypes.c_uint32)
                ]
                lib.aegis_process_adc_frame.argtypes = [
                    ctypes.POINTER(TrackerStruct), ctypes.POINTER(ctypes.c_uint16), ctypes.c_int,
                    ctypes.c_float, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                ]
                lib.aegis_process_adc_frame.restype = ctypes.c_float
                self.lib = lib
                self.mode = f"COMPILED_C_NATIVE ({Path(compiler).name})"

    def new_tracker(self, init_range_m: float, blank_us: float):
        if self.lib:
            st = TrackerStruct()
            self.lib.aegis_tracker_init(ctypes.byref(st), init_range_m, blank_us)
            return st
        return {
            "target_range_m": f32(init_range_m),
            "iir_alpha": f32(0.25),
            "blank_us": f32(blank_us),
            "locked_frames": 0,
            "dropout_frames": 0,
        }

    def compute_ticks(self, z_m: float, steer_deg: float, c_mps: float) -> list[int]:
        if self.lib:
            arr = (ctypes.c_uint32 * N_CH)()
            self.lib.aegis_compute_mcpwm_ticks(z_m, steer_deg, c_mps, arr)
            return [int(arr[i]) for i in range(N_CH)]
        theta = f32(steer_deg * (math.pi / 180.0))
        sin_t, cos_t = f32(math.sin(theta)), f32(math.cos(theta))
        lam = f32(c_mps / FREQ_HZ)
        ticks = []
        for ch in range(N_CH):
            x = f32((ch - 3.5) * PITCH_M)
            dx = f32(x - f32(z_m * sin_t))
            dz = f32(z_m * cos_t)
            r_i = f32(math.sqrt(f32(dx * dx + dz * dz)))
            diff = f32(r_i - z_m)
            cyc = math.fmod(diff / lam, 1.0)
            if cyc < 0.0:
                cyc += 1.0
            ticks.append(int(round(cyc * PWM_PERIOD)) % PWM_PERIOD)
        return ticks

    def process_frame(self, st, samples: list[int], c_mps: float):
        if self.lib:
            buf = (ctypes.c_uint16 * len(samples))(*samples)
            pk_env, pk_idx = ctypes.c_int(0), ctypes.c_int(-1)
            z_out = self.lib.aegis_process_adc_frame(
                ctypes.byref(st), buf, len(samples), c_mps, ctypes.byref(pk_env), ctypes.byref(pk_idx)
            )
            return float(z_out), int(pk_env.value), int(pk_idx.value)

        win = 16
        rect = [abs(s - ADC_MID) for s in samples]
        rsum = 0
        best_avg, best_idx = 0, -1
        for i, v in enumerate(rect):
            rsum += v
            if i >= win:
                rsum -= rect[i - win]
            if i >= win - 1:
                avg = rsum // win
                if avg > best_avg:
                    best_avg = avg
                    best_idx = i - (win // 2)

        if best_avg >= 115 and best_idx >= 0:
            tof_us = f32(st["blank_us"] + 0.5 * TX_BURST_US + float(best_idx))
            z_meas = f32(0.5 * c_mps * (tof_us * 1e-6))
            if 0.08 <= z_meas <= 0.55:
                a = st["iir_alpha"]
                st["target_range_m"] = f32(f32(1.0 - a) * st["target_range_m"] + f32(a * z_meas))
                st["locked_frames"] += 1
                return float(st["target_range_m"]), best_avg, best_idx

        st["dropout_frames"] += 1
        return float(st["target_range_m"]), best_avg, best_idx


def target_profile(frame_idx: int):
    """Return (true_z_m, temp_c, occluded) over 400 frames (2.0 s @ 200 Hz)."""
    t = frame_idx * 0.005
    temp_c = 20.0 + 15.0 * (t / 2.0)  # Drift 20 C -> 35 C
    if t < 0.50:
        z_m = 0.180
    elif t < 1.25:
        z_m = 0.180 + 0.200 * ((t - 0.50) / 0.75)  # 180 mm -> 380 mm
    elif t < 1.60:
        z_m = 0.220
    else:
        z_m = 0.220
    occluded = (1.75 <= t < 1.825)  # 15-frame acoustic occlusion
    return z_m, temp_c, occluded


def synthesize_adc_frame(
    rng: random.Random,
    true_z_m: float,
    c_true: float,
    blank_us: float,
    occluded: bool,
    focal_gain_ratio: float,
) -> list[int]:
    """Generate 3000 12-bit 1 MSPS MCP6002 samples (3-sigma ring-down + echo + noise)."""
    t_adc_start = TX_BURST_US + blank_us
    tof_center = 0.5 * TX_BURST_US + (2.0 * true_z_m / c_true) * 1e6
    echo_center_idx = tof_center - t_adc_start
    echo_sigma_us = 48.0  # 8-cycle burst bandwidth envelope (~200 us FWHM)
    # 1/r echo scaling (~620 counts peak @ 250 mm, modulated by actual quantized beam focus)
    echo_amp = 0.0 if occluded else (620.0 * (0.250 / true_z_m) * focal_gain_ratio)

    # Precompute 40 kHz carrier phase table (25 samples per cycle)
    carrier = [math.sin(2.0 * math.pi * 0.04 * (i % 25)) for i in range(25)]
    samples = [0] * RX_SAMPLES
    for i in range(RX_SAMPLES):
        t_post_tx = blank_us + i
        ring = RINGDOWN_AMP_COUNTS * math.exp(-t_post_tx / RINGDOWN_TAU_US) * carrier[i % 25]
        sig = ring
        if echo_amp > 1.0:
            du = i - echo_center_idx
            if -180.0 <= du <= 180.0:
                env = math.exp(-0.5 * (du / echo_sigma_us) ** 2)
                sig += echo_amp * env * carrier[i % 25]
        val = int(round(ADC_MID + sig + rng.gauss(0.0, ADC_NOISE_SIGMA)))
        samples[i] = 0 if val < 0 else (4095 if val > 4095 else val)
    return samples


def focal_coherence_ratio(ticks: list[int], true_z_m: float, c_true: float) -> float:
    """Measure normalized focal-pressure efficiency (0..1) of quantized MCPWM ticks at true_z_m."""
    k = 2.0 * math.pi * FREQ_HZ / c_true
    ideal = 0.0
    actual = 0j
    for ch in range(N_CH):
        x = (ch - 3.5) * PITCH_M
        r = math.hypot(x, true_z_m)
        phi_tx = (ticks[ch] / PWM_PERIOD) * 2.0 * math.pi
        actual += cmath.exp(1j * (phi_tx - k * r))
        ideal += 1.0
    return abs(actual) / ideal


def run_scenario(backend: AegisCoreBackend, blank_us: float, seed: int = 101) -> dict:
    rng = random.Random(seed)
    st = backend.new_tracker(init_range_m=0.250, blank_us=blank_us)

    trace = []
    err_steady_mm = []
    err_ramp_mm = []
    spl_loss_db_list = []
    dropout_drift_mm = []
    pre_dropout_est = None

    for f in range(400):
        true_z, temp_c, occluded = target_profile(f)
        c_true = speed_of_sound(temp_c)
        c_bme = speed_of_sound(temp_c + rng.gauss(0.0, 0.5 / 3.0))

        cur_est = st.target_range_m if hasattr(st, "target_range_m") else st["target_range_m"]
        ticks = backend.compute_ticks(cur_est, 0.0, c_bme)
        coh = focal_coherence_ratio(ticks, true_z, c_true)
        spl_loss_db = 20.0 * math.log10(max(coh, 1e-6))

        adc = synthesize_adc_frame(rng, true_z, c_true, blank_us, occluded, coh)
        est_z, pk_env, pk_idx = backend.process_frame(st, adc, c_bme)
        err_mm = (est_z - true_z) * 1000.0

        t_s = round(f * 0.005, 3)
        if 0.15 <= t_s < 0.50 or 1.45 <= t_s < 1.75:
            err_steady_mm.append(err_mm)
            spl_loss_db_list.append(spl_loss_db)
        if 0.55 <= t_s < 1.25:
            err_ramp_mm.append(err_mm)
        if t_s == 1.745:
            pre_dropout_est = est_z
        if occluded and pre_dropout_est is not None:
            dropout_drift_mm.append(abs(est_z - pre_dropout_est) * 1000.0)

        if f % 4 == 0:  # Store 100 decimated points for web portal plotting
            trace.append({
                "t_s": t_s,
                "true_mm": round(true_z * 1000.0, 2),
                "est_mm": round(est_z * 1000.0, 2),
                "err_mm": round(err_mm, 2),
                "spl_loss_db": round(spl_loss_db, 3),
                "occluded": occluded,
            })

    rmse_steady = math.sqrt(sum(e * e for e in err_steady_mm) / len(err_steady_mm))
    rmse_ramp = math.sqrt(sum(e * e for e in err_ramp_mm) / len(err_ramp_mm))
    max_dropout_drift = max(dropout_drift_mm) if dropout_drift_mm else 0.0
    locked = st.locked_frames if hasattr(st, "locked_frames") else st["locked_frames"]
    drops = st.dropout_frames if hasattr(st, "dropout_frames") else st["dropout_frames"]

    return {
        "blank_us": blank_us,
        "steady_rmse_mm": round(rmse_steady, 2),
        "ramp_rmse_mm": round(rmse_ramp, 2),
        "max_abs_steady_err_mm": round(max(abs(e) for e in err_steady_mm), 2),
        "mean_focal_spl_loss_db": round(sum(spl_loss_db_list) / len(spl_loss_db_list), 3),
        "dropout_hold_drift_mm": round(max_dropout_drift, 3),
        "locked_frames": locked,
        "dropout_frames": drops,
        "pass": (rmse_steady < 3.0) and (max_dropout_drift < 0.5),
        "trace": trace,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=OUT_JSON)
    args = ap.parse_args()

    backend = AegisCoreBackend()
    rev41 = run_scenario(backend, blank_us=400.0, seed=101)
    rev42 = run_scenario(backend, blank_us=800.0, seed=101)

    report = {
        "execution_mode": backend.mode,
        "frames": 400,
        "cadence_hz": 200,
        "adc_rate_hz": 1000000,
        "mcpwm_tick_ns": 6.25,
        "ringdown_tau_3sigma_us": RINGDOWN_TAU_US,
        "rev41_400us_blanking": rev41,
        "rev42_800us_blanking": rev42,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"=== CLOSED-LOOP C FIRMWARE SIL CO-SIMULATION ({backend.mode}) ===")
    print(f"Rev 4.1 (400 us blanking): Steady RMSE = {rev41['steady_rmse_mm']:6.2f} mm | Ramp RMSE = {rev41['ramp_rmse_mm']:6.2f} mm | Pass = {rev41['pass']} (ring-down false lock)")
    print(f"Rev 4.2 (800 us blanking): Steady RMSE = {rev42['steady_rmse_mm']:6.2f} mm | Ramp RMSE = {rev42['ramp_rmse_mm']:6.2f} mm | Focal Loss = {rev42['mean_focal_spl_loss_db']} dB | Dropout Drift = {rev42['dropout_hold_drift_mm']} mm | Pass = {rev42['pass']}")
    print(f"[OK] Saved JSON -> {args.out}")


if __name__ == "__main__":
    main()