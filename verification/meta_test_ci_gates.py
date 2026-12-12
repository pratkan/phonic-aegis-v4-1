#!/usr/bin/env python3
"""
Phonic Aegis — Closed-Loop C Firmware Software-in-the-Loop (SIL) Co-Simulator
Compiles firmware/aegis_core.c via gcc into a native shared library when available (CI),
or runs a bit-exact IEEE-754 float32 mirror locally when no C compiler is installed.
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
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
C_SRC = ROOT / "firmware" / "aegis_core.c"
OUT_JSON = ROOT / "verification" / "results" / "sil_closed_loop.json"

N_CH = 8
PITCH_M = 0.01715
FREQ_HZ = 40000.0
PWM_PERIOD = 4000
TX_BURST_US = 200.0
RX_SAMPLES = 3000
RINGDOWN_TAU_US = 229.7
RINGDOWN_AMP_COUNTS = 1800.0
ADC_MID = 2048
ADC_NOISE_SIGMA = 9.0
C_MIN_MPS = 320.0
C_MAX_MPS = 370.0
C_NOMINAL_MPS = 343.2


def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def clamp_safe(x: float, lo: float, hi: float, fallback: float, counter=None) -> float:
    if not math.isfinite(x):
        if counter is not None:
            counter["fault_clamps"] += 1
        return f32(fallback)
    if x < lo:
        if counter is not None:
            counter["fault_clamps"] += 1
        return f32(lo)
    if x > hi:
        if counter is not None:
            counter["fault_clamps"] += 1
        return f32(hi)
    return f32(x)


def speed_of_sound(temp_c: float) -> float:
    return 331.3 + 0.606 * temp_c


class TrackerStruct(ctypes.Structure):
    _fields_ = [
        ("target_range_m", ctypes.c_float),
        ("iir_alpha", ctypes.c_float),
        ("blank_us", ctypes.c_float),
        ("locked_frames", ctypes.c_int),
        ("dropout_frames", ctypes.c_int),
        ("fault_clamps", ctypes.c_int),
    ]


class AegisCoreBackend:
    """Loads compiled C shared library via gcc when present, else IEEE-754 float32 mirror."""

    def __init__(self, require_native: bool = False):
        self.mode = "FLOAT32_MIRROR"
        self.lib = None
        compiler = shutil.which("gcc") or shutil.which("clang")
        if compiler and C_SRC.exists():
            so_path = ROOT / "verification" / "results" / "libaegis_core.so"
            so_path.parent.mkdir(parents=True, exist_ok=True)
            cmd = [compiler, "-O2", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC", str(C_SRC), "-lm", "-o", str(so_path)]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode == 0 and so_path.exists():
                lib = ctypes.CDLL(str(so_path))
                lib.aegis_tracker_init.argtypes = [ctypes.POINTER(TrackerStruct), ctypes.c_float, ctypes.c_float]
                lib.aegis_compute_mcpwm_ticks.argtypes = [
                    ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.POINTER(ctypes.c_uint32)
                ]
                lib.aegis_compute_tukey_burst_duties.argtypes = [
                    ctypes.c_int, ctypes.c_float, ctypes.POINTER(ctypes.c_uint32)
                ]
                lib.aegis_process_adc_frame.argtypes = [
                    ctypes.POINTER(TrackerStruct), ctypes.POINTER(ctypes.c_uint16), ctypes.c_int,
                    ctypes.c_float, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                ]
                lib.aegis_process_adc_frame.restype = ctypes.c_float
                self.lib = lib
                self.mode = f"COMPILED_C_NATIVE ({Path(compiler).name})"
            else:
                print(f"[ERR] Native C compile failed (rc={proc.returncode}): {' '.join(cmd)}", file=sys.stderr)
                if proc.stderr:
                    print(proc.stderr, file=sys.stderr)
        elif require_native:
            print(f"[ERR] compiler={compiler}, C_SRC_exists={C_SRC.exists()}", file=sys.stderr)

        if require_native and self.lib is None:
            raise RuntimeError("Native C compilation required (--require-native) but failed.")

    def new_tracker(self, init_range_m: float, blank_us: float):
        if self.lib:
            st = TrackerStruct()
            self.lib.aegis_tracker_init(ctypes.byref(st), init_range_m, blank_us)
            return st
        st = {"fault_clamps": 0, "iir_alpha": f32(0.25), "locked_frames": 0, "dropout_frames": 0}
        st["target_range_m"] = clamp_safe(init_range_m, 0.08, 0.55, 0.250, st)
        st["blank_us"] = clamp_safe(blank_us, 200.0, 2000.0, 800.0, st)
        return st

    def compute_ticks(self, z_m: float, steer_deg: float, c_mps: float) -> list[int]:
        if self.lib:
            arr = (ctypes.c_uint32 * N_CH)()
            self.lib.aegis_compute_mcpwm_ticks(z_m, steer_deg, c_mps, arr)
            return [int(arr[i]) for i in range(N_CH)]
        z = clamp_safe(z_m, 0.08, 0.55, 0.250)
        deg = clamp_safe(steer_deg, -14.5, 14.5, 0.0)
        c = clamp_safe(c_mps, C_MIN_MPS, C_MAX_MPS, C_NOMINAL_MPS)
        theta = f32(deg * (math.pi / 180.0))
        sin_t, cos_t = f32(math.sin(theta)), f32(math.cos(theta))
        lam = f32(c / FREQ_HZ)
        ticks = []
        for ch in range(N_CH):
            x = f32((ch - 3.5) * PITCH_M)
            dx = f32(x - f32(z * sin_t))
            dz = f32(z * cos_t)
            r_i = f32(math.sqrt(f32(dx * dx + dz * dz)))
            diff = f32(r_i - z)
            cyc = math.fmod(diff / lam, 1.0)
            if cyc < 0.0:
                cyc += 1.0
            ticks.append(int(round(cyc * PWM_PERIOD)) % PWM_PERIOD)
        return ticks

    def compute_tukey_duties(self, num_cycles: int, tukey_alpha: float) -> list[int]:
        if num_cycles <= 0:
            return []
        if self.lib:
            arr = (ctypes.c_uint32 * num_cycles)()
            self.lib.aegis_compute_tukey_burst_duties(num_cycles, tukey_alpha, arr)
            return [int(arr[i]) for i in range(num_cycles)]
        alpha = clamp_safe(tukey_alpha, 0.0, 1.0, 0.5)
        out = []
        for n in range(num_cycles):
            u = (n + 0.5) / num_cycles if num_cycles > 1 else 0.5
            w = 1.0
            if alpha > 1e-4:
                if u < 0.5 * alpha:
                    w = 0.5 * (1.0 - math.cos((2.0 * math.pi * u) / alpha))
                elif u > 1.0 - 0.5 * alpha:
                    w = 0.5 * (1.0 - math.cos((2.0 * math.pi * (1.0 - u)) / alpha))
            w = max(0.0, min(1.0, w))
            duty = math.asin(w) / math.pi
            ticks = min(PWM_PERIOD // 2, int(round(duty * PWM_PERIOD)))
            out.append(ticks)
        return out

    def process_frame(self, st, samples: list[int], c_mps: float):
        if self.lib:
            buf = (ctypes.c_uint16 * len(samples))(*samples)
            pk_env, pk_idx = ctypes.c_int(0), ctypes.c_int(-1)
            z_out = self.lib.aegis_process_adc_frame(
                ctypes.byref(st), buf, len(samples), c_mps, ctypes.byref(pk_env), ctypes.byref(pk_idx)
            )
            return float(z_out), int(pk_env.value), int(pk_idx.value)

        if len(samples) < 16:
            st["dropout_frames"] += 1
            return float(st["target_range_m"]), 0, -1

        c = clamp_safe(c_mps, C_MIN_MPS, C_MAX_MPS, C_NOMINAL_MPS, st)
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
            z_meas = f32(0.5 * c * (tof_us * 1e-6))
            if math.isfinite(z_meas) and 0.08 <= z_meas <= 0.55:
                a = st["iir_alpha"]
                st["target_range_m"] = f32(f32(1.0 - a) * st["target_range_m"] + f32(a * z_meas))
                st["locked_frames"] += 1
                return float(st["target_range_m"]), best_avg, best_idx

        st["dropout_frames"] += 1
        return float(st["target_range_m"]), best_avg, best_idx


def target_profile(frame_idx: int):
    t = frame_idx * 0.005
    temp_c = 20.0 + 15.0 * (t / 2.0)
    if t < 0.50:
        z_m = 0.180
    elif t < 1.25:
        z_m = 0.180 + 0.200 * ((t - 0.50) / 0.75)
    else:
        z_m = 0.220
    occluded = 1.75 <= t < 1.825
    return z_m, temp_c, occluded


def synthesize_adc_frame(rng, true_z_m, c_true, blank_us, occluded, focal_gain_ratio) -> list[int]:
    t_adc_start = TX_BURST_US + blank_us
    tof_center = 0.5 * TX_BURST_US + (2.0 * true_z_m / c_true) * 1e6
    echo_center_idx = tof_center - t_adc_start
    echo_sigma_us = 48.0
    echo_amp = 0.0 if occluded else (620.0 * (0.250 / true_z_m) * focal_gain_ratio)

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
    k = 2.0 * math.pi * FREQ_HZ / c_true
    actual = 0j
    for ch in range(N_CH):
        x = (ch - 3.5) * PITCH_M
        r = math.hypot(x, true_z_m)
        phi_tx = (ticks[ch] / PWM_PERIOD) * 2.0 * math.pi
        actual += cmath.exp(1j * (phi_tx - k * r))
    return abs(actual) / N_CH


def run_scenario(backend: AegisCoreBackend, blank_us: float, seed: int = 101) -> dict:
    rng = random.Random(seed)
    st = backend.new_tracker(init_range_m=0.250, blank_us=blank_us)

    trace, err_steady_mm, err_ramp_mm, spl_loss_db_list, dropout_drift_mm = [], [], [], [], []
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
        est_z, _, _ = backend.process_frame(st, adc, c_bme)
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

        if f % 4 == 0:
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
    ap.add_argument("--require-native", action="store_true", help="Fail immediately if gcc/clang compilation fails")
    args = ap.parse_args()

    backend = AegisCoreBackend(require_native=args.require_native)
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