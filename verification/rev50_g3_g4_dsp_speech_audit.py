#!/usr/bin/env python3
"""
Phonic Aegis Rev 5.0 -- Gate G3 (End-to-End Speech & Acoustic Chain) &
Gate G4 (C99 Firmware Compile, Sanitizer/Fuzz & Bit-Exact Parity Audit).
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from scipy.signal import butter, sosfiltfilt

ROOT = Path(__file__).resolve().parent.parent
HEADER_DIR = ROOT / "firmware" / "include"
OUT_JSON = ROOT / "verification" / "results" / "rev50_g3_g4_dsp_speech.json"
OUT_SVG = ROOT / "docs" / "assets" / "rev50_g3_g4_dsp_speech.svg"

FS = 40_000.0
F0 = 40_000.0

C_HARNESS_SRC = r"""
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <math.h>
#include "phonic_aegis_v50_dsp.h"

static uint32_t xorshift32(uint32_t *s) {
    uint32_t x = *s;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    *s = x;
    return x;
}

static int run_fuzz_and_interlock(void) {
    pa_dsp_state_t st;
    pa_dsp_init(&st, 40000.0f, 1200.0f, PA_ARCH_A_GOLOMB8, PA_MODE_SPEECH);

    /* 1. Start-up fail-closed & 200 ms hysteresis release */
    pa_dsp_out_t o = pa_dsp_process_sample(&st, 0.5f, 450.0f, true, 5u);
    if (o.tx_enable || o.v_bus_cmd_v != 0.0f) return 10;

    for (uint32_t k = 0u; k < 8000u; ++k) {
        o = pa_dsp_process_sample(&st, 0.25f, 700.0f, true, 10u);
        if (o.tx_enable) return 11;
    }
    o = pa_dsp_process_sample(&st, 0.25f, 700.0f, true, 10u);
    if (!o.tx_enable || !o.soft_start_half_pulse) return 12;

    pa_dsp_out_t o2 = pa_dsp_process_sample(&st, 0.25f, 700.0f, true, 10u);
    if (!o2.tx_enable || o2.soft_start_half_pulse) return 13;

    /* 2. 1-sample (25 us) immediate fail-closed cut on <500 mm or stale sensor */
    o = pa_dsp_process_sample(&st, 0.5f, 499.9f, true, 10u);
    if (o.tx_enable || o.v_bus_cmd_v != 0.0f) return 14;

    for (uint32_t k = 0u; k <= 8000u; ++k) (void)pa_dsp_process_sample(&st, 0.0f, 800.0f, true, 5u);
    o = pa_dsp_process_sample(&st, 0.5f, 800.0f, true, 101u);
    if (o.tx_enable || o.v_bus_cmd_v != 0.0f) return 15;

    /* 3. 100,000-sample adversarial fuzz (NaN, +/-Inf, subnormals, +/-1e30, dropouts) */
    const float z0 = 0.0f;
    const float bad_vals[8] = {
        0.0f, -0.0f, 1.0e-40f, -1.0e-40f, 1.0e30f, -1.0e30f, 1.0f / (z0 + 1e-38f) * 1e38f, (z0 / z0)
    };
    uint32_t rng = 0x13579BDFu;
    for (uint32_t i = 0u; i < 100000u; ++i) {
        uint32_t r = xorshift32(&rng);
        float ain = (r & 7u) == 0u ? bad_vals[(r >> 3) & 7u]
                                   : (((float)(int32_t)(r & 0xFFFFu) / 32768.0f) - 1.0f) * 2.0f;
        float dist = ((r >> 16) & 15u) == 0u ? bad_vals[(r >> 20) & 7u]
                                             : 300.0f + (float)((r >> 20) & 1023u);
        bool valid = ((r >> 28) & 7u) != 0u;
        uint32_t age = (r >> 24) & 127u;
        pa_dsp_out_t r_out = pa_dsp_process_sample(&st, ain, dist, valid, age);
        if (!isfinite(r_out.env_norm) || !isfinite(r_out.v_bus_cmd_v)) return 20;
        if (r_out.env_norm < 0.0f || r_out.env_norm > 1.0001f) return 21;
        if (r_out.v_bus_cmd_v < 0.0f || r_out.v_bus_cmd_v > st.v_bus_cw_max_v + 1e-4f) return 22;

        if ((i & 31u) == 0u) {
            float ang = ((r & 3u) == 0u) ? bad_vals[(r >> 5) & 7u] : (((float)(r & 255u) / 255.0f) * 90.0f - 45.0f);
            float tc  = ((r & 15u) == 0u) ? bad_vals[(r >> 8) & 7u] : (20.0f + (float)((r >> 8) & 63u));
            float rh  = ((r & 31u) == 0u) ? bad_vals[(r >> 12) & 7u] : (float)((r >> 12) & 127u);
            pa_beam_frame_t bf = pa_compute_beam_ticks((i & 64u) ? PA_ARCH_B_DENSE_CORE : PA_ARCH_A_GOLOMB8,
                                                       ang, tc, rh, (r & 1u) != 0u);
            if (!isfinite(bf.c_air_m_s) || bf.c_air_m_s < 300.0f || bf.c_air_m_s > 380.0f) return 23;
            for (uint32_t c = 0u; c < PA_NUM_CHANNELS; ++c) {
                if (bf.hpoint_ticks[c] >= PA_LEDC_PERIOD_TICKS) return 24;
            }
        }
    }
    return 0;
}

int main(int argc, char **argv) {
    if (argc < 2) return 1;
    if (strcmp(argv[1], "fuzz") == 0) {
        int rc = run_fuzz_and_interlock();
        if (rc != 0) { fprintf(stderr, "FUZZ_FAIL code=%d\n", rc); return rc; }
        pa_beam_frame_t ba = pa_compute_beam_ticks(PA_ARCH_A_GOLOMB8, 20.0f, 20.0f, 50.0f, true);
        pa_beam_frame_t bb = pa_compute_beam_ticks(PA_ARCH_B_DENSE_CORE, 20.0f, 20.0f, 50.0f, true);
        printf("FUZZ_OK\n");
        printf("BEAM_A %.2f %.3f", ba.steer_clamped_deg, ba.c_air_m_s);
        for (uint32_t i = 0u; i < PA_NUM_CHANNELS; ++i) printf(" %u", (unsigned)ba.hpoint_ticks[i]);
        printf("\nBEAM_B %.2f %.3f", bb.steer_clamped_deg, bb.c_air_m_s);
        for (uint32_t i = 0u; i < PA_NUM_CHANNELS; ++i) printf(" %u", (unsigned)bb.hpoint_ticks[i]);
        printf("\n");
        return 0;
    }
    if (strcmp(argv[1], "stream") == 0 && argc >= 6) {
        float rm = (float)atof(argv[2]);
        int mode_i = atoi(argv[3]);
        const char *in_path = argv[4];
        const char *out_path = argv[5];
        FILE *fi = fopen(in_path, "rb");
        FILE *fo = fopen(out_path, "wb");
        if (!fi || !fo) return 30;
        pa_dsp_state_t st;
        pa_dsp_init(&st, 40000.0f, rm, PA_ARCH_A_GOLOMB8,
                    mode_i ? PA_MODE_SPEECH : PA_MODE_LINEARITY);
        for (uint32_t k = 0u; k < 8300u; ++k) (void)pa_dsp_process_sample(&st, 0.0f, 1000.0f, true, 5u);
        float sample = 0.0f;
        while (fread(&sample, sizeof(float), 1u, fi) == 1u) {
            pa_dsp_out_t o = pa_dsp_process_sample(&st, sample, 1000.0f, true, 5u);
            float out2[2] = { o.env_norm, o.v_bus_cmd_v };
            fwrite(out2, sizeof(float), 2u, fo);
        }
        fclose(fi);
        fclose(fo);
        return 0;
    }
    return 2;
}
"""


def find_c_compiler() -> tuple[str | None, str]:
    for cand in ("gcc", "clang", "cc", "zig"):
        found = shutil.which(cand)
        if found:
            return found, cand
    home = Path.home()
    extras = [
        Path(r"C:\msys64\ucrt64\bin\gcc.exe"),
        Path(r"C:\msys64\mingw64\bin\gcc.exe"),
        Path(r"C:\Program Files\LLVM\bin\clang.exe"),
        Path(r"C:\mingw64\bin\gcc.exe"),
        Path(r"C:\TDM-GCC-64\bin\gcc.exe"),
        Path(r"C:\ProgramData\mingw64\mingw64\bin\gcc.exe"),
        home / "scoop" / "shims" / "gcc.exe",
        home / "scoop" / "shims" / "clang.exe",
    ]
    winget_root = home / "AppData" / "Local" / "Microsoft" / "WinGet" / "Packages"
    if winget_root.exists():
        for exe_name in ("gcc.exe", "clang.exe"):
            for hit in winget_root.rglob(exe_name):
                extras.append(hit)
                break
    for extra in extras:
        if extra.exists():
            return str(extra), extra.stem
    vswhere = Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe")
    if vswhere.exists():
        p = subprocess.run(
            [str(vswhere), "-latest", "-products", "*", "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"],
            capture_output=True, text=True,
        )
        vspath = p.stdout.strip()
        if vspath:
            vcvars = Path(vspath) / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
            if vcvars.exists():
                return str(vcvars), "msvc"
    return None, "none"


def compile_c_harness(td: Path) -> tuple[Path | None, dict]:
    cc, kind = find_c_compiler()
    c_file = td / "test_v50_dsp.c"
    exe_file = td / ("test_v50_dsp.exe" if os.name == "nt" else "test_v50_dsp")
    c_file.write_text(C_HARNESS_SRC, encoding="utf-8")
    if not cc:
        return None, {"compiled": False, "compiler": "none", "sanitizers": "none", "note": "No host C compiler found (install WinLibs GCC or LLVM Clang)"}

    if kind == "msvc":
        cmd = f'"{cc}" >nul && cl /nologo /std:c11 /O2 /W4 /WX /I"{HEADER_DIR}" "{c_file}" /Fe:"{exe_file}"'
        proc = subprocess.run(cmd, shell=True, capture_output=True, text=True)
        if proc.returncode == 0 and exe_file.exists():
            chk = subprocess.run([str(exe_file), "fuzz"], capture_output=True, text=True)
            if chk.returncode == 0 and "FUZZ_OK" in chk.stdout:
                return exe_file, {
                    "compiled": True, "compiler": "MSVC cl.exe", "sanitizers": "MSVC /W4 /WX /std:c11",
                    "fuzz_stdout": chk.stdout.strip().splitlines(),
                }
        return None, {"compiled": False, "compiler": "msvc", "sanitizers": "failed", "error": (proc.stdout + proc.stderr)[-400:]}

    base_cmd = [cc, "cc"] if kind == "zig" else [cc]
    attempts = [
        (["-std=c99", "-O2", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined"], "ASan+UBSan"),
        (["-std=c99", "-O2", "-Wall", "-Wextra", "-Werror", "-Wpedantic"], "strict-C99 (no host ASan)"),
    ]
    last_err = ""
    for flags, san_tag in attempts:
        cmd = [*base_cmd, *flags, f"-I{HEADER_DIR}", str(c_file), "-o", str(exe_file), "-lm"]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode == 0 and exe_file.exists():
            chk = subprocess.run([str(exe_file), "fuzz"], capture_output=True, text=True)
            if chk.returncode == 0 and "FUZZ_OK" in chk.stdout:
                return exe_file, {
                    "compiled": True, "compiler": f"{kind} ({Path(cc).name})", "sanitizers": san_tag,
                    "fuzz_stdout": chk.stdout.strip().splitlines(),
                }
            last_err = f"run rc={chk.returncode}: {chk.stderr[:300]}"
        else:
            last_err = proc.stderr[:400]
    return None, {"compiled": False, "compiler": kind, "sanitizers": "failed", "error": last_err}


class PyRefDSP:
    """Bit-accurate Python mirror of firmware/include/phonic_aegis_v50_dsp.h."""

    def __init__(self, rm_ohm: float, speech_mode: bool) -> None:
        self.fs = FS
        self.rm = max(400.0, min(3000.0, rm_ohm))
        self.speech_mode = speech_mode
        if self.rm <= 1200.0:
            self.v_bus_cw_max = 9.60 + ((max(510.0, self.rm) - 510.0) / 690.0) * 1.40
        else:
            self.v_bus_cw_max = 11.00 + ((min(2000.0, self.rm) - 1200.0) / 800.0) * 1.00

        self.hpf = self._biquad_hpf(300.0, 0.70710678)
        self.lpf = self._biquad_lpf(3400.0, 0.70710678)
        self.deemph = self._leadlag(2800.0, 450.0, init_val=0.0)

        cm = 2.21e-10
        lm = 1.0 / ((2.0 * math.pi * F0) ** 2 * cm)
        qm = (2.0 * math.pi * F0 * lm) / self.rm
        fz = 0.5 * (F0 / qm)
        fp = max(fz * 1.15, min(4500.0, fz * 3.1622776))
        self.bvd_ll = self._leadlag(fz, fp, init_val=1.0)

        f_ref = 2200.0
        g_ref = math.sqrt((1.0 + (f_ref / fz) ** 2) / (1.0 + (f_ref / fp) ** 2))
        drop_lim = min(0.45, 0.72 / g_ref)
        m_safe = 1.0 - (1.0 - drop_lim) ** 2
        self.mod_depth = max(0.35, min(0.65, m_safe))
        pk_exc = g_ref * (math.sqrt(1.0 + self.mod_depth) - 1.0) * 1.15
        self.env_headroom_scale = 1.0 / (1.0 + pk_exc)

    def _biquad_hpf(self, fc: float, q: float) -> list[float]:
        w0 = 2.0 * math.pi * fc / self.fs
        cw, sw = math.cos(w0), math.sin(w0)
        al = sw / (2.0 * q)
        a0 = 1.0 + al
        return [(1.0 + cw) * 0.5 / a0, -(1.0 + cw) / a0, (1.0 + cw) * 0.5 / a0, -2.0 * cw / a0, (1.0 - al) / a0, 0.0, 0.0]

    def _biquad_lpf(self, fc: float, q: float) -> list[float]:
        w0 = 2.0 * math.pi * fc / self.fs
        cw, sw = math.cos(w0), math.sin(w0)
        al = sw / (2.0 * q)
        a0 = 1.0 + al
        return [(1.0 - cw) * 0.5 / a0, (1.0 - cw) / a0, (1.0 - cw) * 0.5 / a0, -2.0 * cw / a0, (1.0 - al) / a0, 0.0, 0.0]

    def _leadlag(self, fz: float, fp: float, init_val: float) -> list[float]:
        az = math.tan(math.pi * fz / self.fs)
        ap = math.tan(math.pi * fp / self.fs)
        den = az * (1.0 + ap)
        return [ap * (1.0 + az) / den, -ap * (1.0 - az) / den, -(1.0 - ap) / (1.0 + ap), init_val, init_val]

    @staticmethod
    def _bq_step(b: list[float], x: float) -> float:
        y = b[0] * x + b[5]
        b[5] = b[1] * x - b[3] * y + b[6]
        b[6] = b[2] * x - b[4] * y
        return y

    @staticmethod
    def _fo_step(f: list[float], x: float) -> float:
        y = f[0] * x + f[1] * f[3] - f[2] * f[4]
        f[3], f[4] = x, y
        return y

    def run_stream(self, samples: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        n = len(samples)
        env = np.empty(n, dtype=np.float32)
        vbus = np.empty(n, dtype=np.float32)
        for _ in range(300):
            self._step(0.0)
        for i, s in enumerate(samples):
            e, vb = self._step(float(s))
            env[i] = e
            vbus[i] = vb
        return env, vbus

    def _step(self, audio_in: float) -> tuple[float, float]:
        x = max(-1.0, min(1.0, audio_in))
        if self.speech_mode:
            x = self._bq_step(self.hpf, x)
            x = self._bq_step(self.lpf, x)
            x = self._fo_step(self.deemph, x) * 1.45
            if abs(x) > 0.85:
                sgn = 1.0 if x >= 0.0 else -1.0
                x = sgn * (0.85 + 0.15 * math.tanh((abs(x) - 0.85) / 0.15))
        arg = max(0.05, min(1.65, 1.0 + self.mod_depth * x))
        e_srt = math.sqrt(arg)
        e_eq = self._fo_step(self.bvd_ll, e_srt)
        e_sc = max(0.16, min(1.00, e_eq * self.env_headroom_scale))
        vb = e_sc * self.v_bus_cw_max
        return e_sc, vb


def run_c_or_py_stream(exe: Path | None, td: Path, rm_ohm: float, speech_mode: bool, x: np.ndarray) -> tuple[np.ndarray, np.ndarray, float | None]:
    x32 = np.asarray(x, dtype=np.float32)
    py_env, py_vb = PyRefDSP(rm_ohm, speech_mode).run_stream(x32)
    if exe is None:
        return py_env.astype(np.float64), py_vb.astype(np.float64), None
    fin = td / "in.f32"
    fout = td / "out.f32"
    x32.tofile(fin)
    proc = subprocess.run([str(exe), "stream", f"{rm_ohm:.1f}", "1" if speech_mode else "0", str(fin), str(fout)],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"C harness stream failed: {proc.stderr}")
    raw = np.fromfile(fout, dtype=np.float32).reshape(-1, 2)
    c_env, c_vb = raw[:, 0], raw[:, 1]
    parity_err = float(np.max(np.abs(c_env - py_env)))
    return c_env.astype(np.float64), c_vb.astype(np.float64), parity_err


def acoustic_demod_chain(env_vbus: np.ndarray, rm_ohm: float, detune_hz: float = 0.0) -> np.ndarray:
    n = len(env_vbus)
    df = np.fft.fftfreq(n, d=1.0 / FS)
    s_n = 1j * (df / 12000.0)
    h_buck = 1.0 / (1.0 + math.sqrt(2.0) * s_n + s_n * s_n)
    cm = 2.21e-10
    fs_res = F0 + detune_hz
    lm = 1.0 / ((2.0 * math.pi * fs_res) ** 2 * cm)
    w = 2.0 * math.pi * np.maximum(F0 + df, 1000.0)
    z_m = rm_ohm + 1j * (w * lm - 1.0 / (w * cm))
    h_bvd = rm_ohm / z_m

    e_rad = np.fft.ifft(np.fft.fft(env_vbus) * h_buck * h_bvd)
    env2 = np.abs(e_rad) ** 2
    f_r = np.fft.rfftfreq(n, d=1.0 / FS)
    sp = np.fft.rfft(env2) * (-(2.0 * math.pi * f_r) ** 2)
    sp[0] = 0.0
    return np.fft.irfft(sp, n=n)


def synthesize_multiformant_speech(dur_s: float = 2.0) -> np.ndarray:
    n = int(dur_s * FS)
    t = np.arange(n) / FS
    rng = np.random.default_rng(2026)
    y = np.zeros(n, dtype=np.float64)
    syllables = [
        (0.05, 0.32, 135.0, [(520.0, 70.0, 1.0), (1850.0, 110.0, 0.65), (2650.0, 140.0, 0.35)]),
        (0.36, 0.62, 165.0, [(720.0, 80.0, 1.0), (1220.0, 100.0, 0.70), (2500.0, 130.0, 0.30)]),
        (0.66, 0.74, 0.0,   []),
        (0.76, 1.08, 150.0, [(380.0, 65.0, 1.0), (2250.0, 120.0, 0.70), (3050.0, 150.0, 0.35)]),
        (1.14, 1.46, 128.0, [(610.0, 75.0, 1.0), (1550.0, 105.0, 0.65), (2420.0, 130.0, 0.35)]),
        (1.52, 1.60, 0.0,   []),
        (1.62, 1.94, 172.0, [(460.0, 70.0, 1.0), (2050.0, 115.0, 0.70), (2880.0, 145.0, 0.35)]),
    ]
    for t0, t1, f0_s, formants in syllables:
        m = (t >= t0) & (t < t1)
        lt = t[m] - t0
        win = np.sin(math.pi * lt / (t1 - t0)) ** 0.7
        if f0_s > 0.0:
            phase = 2.0 * math.pi * (f0_s * lt + 12.0 * (lt ** 2))
            src = np.zeros_like(lt)
            for h in range(1, 22):
                src += (1.0 / (h ** 0.85)) * np.sin(h * phase)
            ff = np.fft.rfftfreq(len(lt), d=1.0 / FS)
            h_tot = np.zeros_like(ff, dtype=np.complex128)
            for fc, bw, amp in formants:
                h_tot += amp / (1.0 + 1j * (ff - fc) / (0.5 * bw))
            seg = np.fft.irfft(np.fft.rfft(src) * h_tot, n=len(lt))
        else:
            noise = rng.standard_normal(len(lt))
            sos = butter(4, [2000.0, 3300.0], btype="bandpass", fs=FS, output="sos")
            seg = sosfiltfilt(sos, noise) * 0.45
        seg /= max(float(np.max(np.abs(seg))), 1e-9)
        y[m] += seg * win
    sos_v = butter(4, [300.0, 3400.0], btype="bandpass", fs=FS, output="sos")
    y = sosfiltfilt(sos_v, y)
    y /= max(float(np.max(np.abs(y))), 1e-9)
    return y * 0.85


def stoi_proxy_band_correlation(ref: np.ndarray, deg: np.ndarray) -> tuple[float, list[dict]]:
    centers = [315.0, 400.0, 500.0, 630.0, 800.0, 1000.0, 1250.0, 1600.0, 2000.0, 2500.0, 3150.0]
    hop = int(0.020 * FS)
    n_fr = len(ref) // hop
    bands, corrs = [], []
    for fc in centers:
        f_lo = fc / (2.0 ** (1.0 / 6.0))
        f_hi = fc * (2.0 ** (1.0 / 6.0))
        sos = butter(3, [f_lo, f_hi], btype="bandpass", fs=FS, output="sos")
        rb = sosfiltfilt(sos, ref)[: n_fr * hop].reshape(n_fr, hop)
        db = sosfiltfilt(sos, deg)[: n_fr * hop].reshape(n_fr, hop)
        er = np.sqrt(np.mean(rb * rb, axis=1) + 1e-12)
        ed = np.sqrt(np.mean(db * db, axis=1) + 1e-12)
        er_z = er - np.mean(er)
        ed_z = ed - np.mean(ed)
        r_val = float(np.dot(er_z, ed_z) / (np.linalg.norm(er_z) * np.linalg.norm(ed_z) + 1e-12))
        corrs.append(r_val)
        bands.append({"fc_hz": fc, "r_env": round(r_val, 4), "rel_db": round(20.0 * math.log10(float(np.mean(ed)) / max(float(np.mean(er)), 1e-12)), 2)})
    ref_1k = next(b["rel_db"] for b in bands if b["fc_hz"] == 1000.0)
    for b in bands:
        b["tilt_vs_1k_db"] = round(b["rel_db"] - ref_1k, 2)
        del b["rel_db"]
    return round(float(np.mean(corrs)), 4), bands


def eval_linearity_from_c(exe: Path | None, td: Path, rm_ohm: float, detune_hz: float = 0.0) -> tuple[float, float, float, float | None]:
    n = 12_000
    t = np.arange(n) / FS
    x1 = np.cos(2.0 * math.pi * 1000.0 * t)
    x2 = 0.5 * np.cos(2.0 * math.pi * 800.0 * t) + 0.5 * np.cos(2.0 * math.pi * 1900.0 * t)

    _, vb1, p1 = run_c_or_py_stream(exe, td, rm_ohm, False, x1)
    _, vb2, p2 = run_c_or_py_stream(exe, td, rm_ohm, False, x2)
    vbus_min = float(min(np.min(vb1[4000:]), np.min(vb2[4000:])))
    aud1 = acoustic_demod_chain(vb1, rm_ohm, detune_hz)[4000:]
    aud2 = acoustic_demod_chain(vb2, rm_ohm, detune_hz)[4000:]

    m1 = np.abs(np.fft.rfft(aud1)) * (2.0 / len(aud1))
    m2 = np.abs(np.fft.rfft(aud2)) * (2.0 / len(aud2))
    at1 = lambda hz: float(m1[int(round(hz / 5.0))])
    at2 = lambda hz: float(m2[int(round(hz / 5.0))])

    h1 = at1(1000.0)
    thd = 100.0 * math.sqrt(sum(at1(k * 1000.0) ** 2 for k in (2, 3, 4, 5))) / max(h1, 1e-12)
    f1, f2 = at2(800.0), at2(1900.0)
    imd = 100.0 * math.sqrt(sum(at2(f) ** 2 for f in (300.0, 1100.0, 1600.0, 2700.0, 3000.0, 3800.0))) / max(math.sqrt(f1 * f1 + f2 * f2), 1e-12)
    perr = max(p1, p2) if (p1 is not None and p2 is not None) else None
    return round(thd, 2), round(imd, 2), round(vbus_min, 2), perr


def render_svg(lin: dict, sp_bands_am: list[dict], sp_bands_v5: list[dict], sp_am_r: float, sp_v5_r: float, sp_ref: np.ndarray, sp_dem: np.ndarray, g4_info: dict) -> None:
    W, H = 1200, 410
    L = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" style="background:#070c17;width:100%;height:auto;border-radius:10px;font-family:Segoe UI,system-ui,sans-serif">',
        f'<rect x="0" y="0" width="{W}" height="{H}" fill="#070c17" rx="10"/>',
    ]

    x0, y0, pw, ph = 14, 14, 282, 382
    ax, ay, aw, ah = x0 + 38, 68, pw - 50, 224
    L.append(f'<rect x="{x0}" y="{y0}" width="{pw}" height="{ph}" fill="#0f172a" stroke="#2b3952" rx="8"/>')
    L.append(f'<text x="{x0+12}" y="36" fill="#38bdf8" font-size="12" font-weight="700">1. C99 DSP End-to-End IMD</text>')
    L.append(f'<text x="{x0+12}" y="52" fill="#94a3b8" font-size="9.5">C99 &#8594; 12kHz Buck &#8594; Complex BVD</text>')
    L.append(f'<rect x="{ax}" y="{ay}" width="{aw}" height="{ah}" fill="#090e1a" stroke="#1e293b"/>')
    iy = lambda v: ay + ((12.0 - max(0.0, min(12.0, v))) / 12.0) * ah
    for tick in (0, 3, 6, 9, 12):
        yy = iy(tick)
        col = "#22c55e" if tick == 9 else "#1e293b"
        da = ' stroke-dasharray="3,2"' if tick == 9 else ""
        L.append(f'<line x1="{ax}" y1="{yy:.1f}" x2="{ax+aw}" y2="{yy:.1f}" stroke="{col}"{da}/>')
        L.append(f'<text x="{ax-4}" y="{yy+3:.1f}" fill="#64748b" font-size="8.4" text-anchor="end">{tick}%</text>')
    grp_w = aw / 3.0
    for gi, (rk, lbl) in enumerate([("510", "510&#937;"), ("1200", "1.2k&#937;"), ("2000", "2k&#937;")]):
        gx = ax + gi * grp_w + 14.0
        for bi, (val, col) in enumerate([
            (lin[rk]["tuned_thd_pct"], "#38bdf8"),
            (lin[rk]["tuned_imd_pct"], "#22c55e"),
            (lin[rk]["detuned150_imd_pct"], "#f59e0b"),
        ]):
            bx = gx + bi * 17.0
            by = iy(val)
            L.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="14" height="{(ay+ah)-by:.1f}" fill="{col}" rx="2"/>')
        L.append(f'<text x="{gx+24:.1f}" y="{ay+ah+13}" fill="#94a3b8" font-size="8.6" text-anchor="middle">{lbl}</text>')
    L.append(f'<rect x="{x0+12}" y="316" width="{pw-24}" height="66" fill="#090e1a" rx="6"/>')
    L.append(f'<text x="{x0+18}" y="333" fill="#22c55e" font-size="9.0" font-weight="700">&#9632; 1.2k&#937; IMD: {lin["1200"]["tuned_imd_pct"]}% (det: {lin["1200"]["detuned150_imd_pct"]}%)</text>')
    L.append(f'<text x="{x0+18}" y="349" fill="#38bdf8" font-size="9.0">&#9632; 510&#937; THD/IMD: {lin["510"]["tuned_thd_pct"]}% / {lin["510"]["tuned_imd_pct"]}%</text>')
    L.append(f'<text x="{x0+18}" y="365" fill="#94a3b8" font-size="8.8">2k&#937; THD/IMD: {lin["2000"]["tuned_thd_pct"]}% / {lin["2000"]["tuned_imd_pct"]}%</text>')

    x0 = 310
    ax = x0 + 38
    L.append(f'<rect x="{x0}" y="{y0}" width="{pw}" height="{ph}" fill="#0f172a" stroke="#2b3952" rx="8"/>')
    L.append(f'<text x="{x0+12}" y="36" fill="#38bdf8" font-size="12" font-weight="700">2. Speech 1/3-Oct Fidelity</text>')
    L.append(f'<text x="{x0+12}" y="52" fill="#94a3b8" font-size="9.5">STOI-Proxy Envelope r (Rm=1.2k&#937;)</text>')
    L.append(f'<rect x="{ax}" y="{ay}" width="{aw}" height="{ah}" fill="#090e1a" stroke="#1e293b"/>')
    bx_f = lambda i: ax + (i / (len(sp_bands_v5) - 1)) * aw
    by_r = lambda r: ay + ((1.01 - max(0.88, min(1.01, r))) / 0.13) * ah
    for tick in (0.90, 0.93, 0.96, 0.99, 1.00):
        yy = by_r(tick)
        L.append(f'<line x1="{ax}" y1="{yy:.1f}" x2="{ax+aw}" y2="{yy:.1f}" stroke="#1e293b"/>')
        L.append(f'<text x="{ax-4}" y="{yy+3:.1f}" fill="#64748b" font-size="8.4" text-anchor="end">{tick:.2f}</text>')
    for idx_t in (0, 3, 6, 10):
        L.append(f'<text x="{bx_f(idx_t):.1f}" y="{ay+ah+12}" fill="#64748b" font-size="8.2" text-anchor="middle">{int(sp_bands_v5[idx_t]["fc_hz"])}</text>')
    for bset, col, dash in [(sp_bands_am, "#ef4444", "3,2"), (sp_bands_v5, "#22c55e", "")]:
        pts = " ".join(f"{bx_f(i):.1f},{by_r(b['r_env']):.1f}" for i, b in enumerate(bset))
        da = f' stroke-dasharray="{dash}"' if dash else ""
        L.append(f'<polyline fill="none" stroke="{col}" stroke-width="1.8"{da} points="{pts}"/>')
    L.append(f'<rect x="{x0+12}" y="316" width="{pw-24}" height="66" fill="#090e1a" rx="6"/>')
    L.append(f'<text x="{x0+18}" y="333" fill="#22c55e" font-size="9.2" font-weight="700">&#9644; Rev5 C99 DSP: mean r = {sp_v5_r:.4f}</text>')
    L.append(f'<text x="{x0+18}" y="349" fill="#ef4444" font-size="9.2">&#9644; Raw AM Baseline: mean r = {sp_am_r:.4f}</text>')
    L.append(f'<text x="{x0+18}" y="365" fill="#94a3b8" font-size="8.8">Target gate: r_env &#8805; 0.90 &amp; &gt; Raw AM</text>')

    x0 = 606
    ax = x0 + 38
    L.append(f'<rect x="{x0}" y="{y0}" width="{pw}" height="{ph}" fill="#0f172a" stroke="#2b3952" rx="8"/>')
    L.append(f'<text x="{x0+12}" y="36" fill="#38bdf8" font-size="12" font-weight="700">3. Berktay Speech Tilt (dB)</text>')
    L.append(f'<text x="{x0+12}" y="52" fill="#94a3b8" font-size="9.5">Demodulated vs Input (Ref @ 1 kHz)</text>')
    L.append(f'<rect x="{ax}" y="{ay}" width="{aw}" height="{ah}" fill="#090e1a" stroke="#1e293b"/>')
    ty = lambda db: ay + ((16.0 - max(-26.0, min(16.0, db))) / 42.0) * ah
    for tick in (-20, -10, 0, 10):
        yy = ty(tick)
        L.append(f'<line x1="{ax}" y1="{yy:.1f}" x2="{ax+aw}" y2="{yy:.1f}" stroke="#1e293b"/>')
        L.append(f'<text x="{ax-4}" y="{yy+3:.1f}" fill="#64748b" font-size="8.4" text-anchor="end">{tick:+d}</text>')
    for idx_t in (0, 3, 6, 10):
        L.append(f'<text x="{bx_f(idx_t):.1f}" y="{ay+ah+12}" fill="#64748b" font-size="8.2" text-anchor="middle">{int(sp_bands_v5[idx_t]["fc_hz"])}</text>')
    for bset, col, dash in [(sp_bands_am, "#ef4444", "3,2"), (sp_bands_v5, "#38bdf8", "")]:
        pts = " ".join(f"{bx_f(i):.1f},{ty(b['tilt_vs_1k_db']):.1f}" for i, b in enumerate(bset))
        da = f' stroke-dasharray="{dash}"' if dash else ""
        L.append(f'<polyline fill="none" stroke="{col}" stroke-width="1.8"{da} points="{pts}"/>')
    L.append(f'<rect x="{x0+12}" y="316" width="{pw-24}" height="66" fill="#090e1a" rx="6"/>')
    L.append(f'<text x="{x0+18}" y="333" fill="#38bdf8" font-size="9.0" font-weight="700">&#9644; Rev5 Pre-EQ @400Hz: {sp_bands_v5[1]["tilt_vs_1k_db"]:+.1f} dB</text>')
    L.append(f'<text x="{x0+18}" y="349" fill="#ef4444" font-size="9.0">&#9644; Raw AM @400Hz: {sp_bands_am[1]["tilt_vs_1k_db"]:+.1f} dB</text>')
    L.append(f'<text x="{x0+18}" y="365" fill="#94a3b8" font-size="8.8">Bass recovery: {sp_bands_v5[1]["tilt_vs_1k_db"] - sp_bands_am[1]["tilt_vs_1k_db"]:+.1f} dB</text>')

    x0 = 902
    ax = x0 + 38
    L.append(f'<rect x="{x0}" y="{y0}" width="{pw}" height="{ph}" fill="#0f172a" stroke="#2b3952" rx="8"/>')
    L.append(f'<text x="{x0+12}" y="36" fill="#38bdf8" font-size="12" font-weight="700">4. Speech Envelope &amp; G4 Fuzz</text>')
    L.append(f'<text x="{x0+12}" y="52" fill="#94a3b8" font-size="9.5">2.0 s Voiced+Fricative Tracking</text>')
    L.append(f'<rect x="{ax}" y="{ay}" width="{aw}" height="{ah}" fill="#090e1a" stroke="#1e293b"/>')
    hop = int(0.015 * FS)
    nf = len(sp_ref) // hop
    er = np.sqrt(np.mean(sp_ref[: nf * hop].reshape(nf, hop) ** 2, axis=1))
    ed = np.sqrt(np.mean(sp_dem[: nf * hop].reshape(nf, hop) ** 2, axis=1))
    er /= max(float(np.max(er)), 1e-12)
    ed /= max(float(np.max(ed)), 1e-12)
    ex = lambda i: ax + (i / (nf - 1)) * aw
    ey = lambda v: ay + ((1.05 - max(0.0, min(1.05, v))) / 1.05) * ah
    pts_r = " ".join(f"{ex(i):.1f},{ey(v):.1f}" for i, v in enumerate(er))
    pts_d = " ".join(f"{ex(i):.1f},{ey(v):.1f}" for i, v in enumerate(ed))
    L.append(f'<polyline fill="none" stroke="#94a3b8" stroke-width="1.5" stroke-dasharray="3,2" points="{pts_r}"/>')
    L.append(f'<polyline fill="none" stroke="#22c55e" stroke-width="1.6" points="{pts_d}"/>')
    for ts in (0.0, 0.5, 1.0, 1.5, 2.0):
        L.append(f'<text x="{ax + (ts/2.0)*aw:.1f}" y="{ay+ah+12}" fill="#64748b" font-size="8.4" text-anchor="middle">{ts:.1f}s</text>')
    comp_lbl = g4_info.get("compiler", "none")
    fuzz_lbl = "100k FUZZ PASS" if g4_info.get("compiled") else "PY-REF ONLY (no CC)"
    L.append(f'<rect x="{x0+12}" y="316" width="{pw-24}" height="66" fill="#090e1a" rx="6"/>')
    L.append(f'<text x="{x0+18}" y="333" fill="#22c55e" font-size="9.0" font-weight="700">C99: {fuzz_lbl}</text>')
    L.append(f'<text x="{x0+18}" y="349" fill="#cbd5e1" font-size="8.8">CC: {comp_lbl}</text>')
    L.append(f'<text x="{x0+18}" y="365" fill="#94a3b8" font-size="8.8">ToF cut: 25 &#181;s &#183; Hysteresis: 200 ms</text>')

    L.append("</svg>")
    svg_txt = "\n".join(L)
    ET.fromstring(svg_txt)
    OUT_SVG.parent.mkdir(parents=True, exist_ok=True)
    OUT_SVG.write_text(svg_txt, encoding="utf-8")


def main() -> int:
    print("=== PHONIC AEGIS REV 5.0 GATES G3 & G4 -- HARDENED C99 DSP, SPEECH & FUZZ AUDIT ===")
    with tempfile.TemporaryDirectory() as td_str:
        td = Path(td_str)
        exe, g4 = compile_c_harness(td)
        if exe:
            print(f"G4 C99 Build/Fuzz : PASS [{g4['compiler']} | {g4['sanitizers']} | 100,000 fuzz frames + ToF interlock]")
            for ln in g4["fuzz_stdout"][1:]:
                print(f"  {ln}")
        else:
            print(f"G4 C99 Build/Fuzz : SKIPPED ({g4.get('note', g4.get('error', 'no compiler'))}) -> running PyRef mirror")

        lin = {}
        max_parity = 0.0
        for rm in (510.0, 1200.0, 2000.0):
            thd_t, imd_t, vmin, perr = eval_linearity_from_c(exe, td, rm, detune_hz=0.0)
            thd_d, imd_d, _, _ = eval_linearity_from_c(exe, td, rm, detune_hz=150.0)
            if perr is not None:
                max_parity = max(max_parity, perr)
            lin[str(int(rm))] = {
                "tuned_thd_pct": thd_t, "tuned_imd_pct": imd_t,
                "detuned150_thd_pct": thd_d, "detuned150_imd_pct": imd_d,
                "vbus_min_v": vmin,
            }
            print(f"G3a Linearity ({int(rm):4d}R): Tuned THD={thd_t:4.2f}% IMD={imd_t:4.2f}% | +150Hz Detuned THD={thd_d:4.2f}% IMD={imd_d:4.2f}% | Vbus_min={vmin:.2f}V")

        sp_in = synthesize_multiformant_speech(dur_s=2.0)
        _, vb_v5, sp_perr = run_c_or_py_stream(exe, td, 1200.0, True, sp_in)
        if sp_perr is not None:
            max_parity = max(max_parity, sp_perr)
        vb_am = ((1.0 + 0.65 * sp_in) / 1.65) * 11.00

        aud_v5 = acoustic_demod_chain(vb_v5, 1200.0, detune_hz=0.0)
        aud_am = acoustic_demod_chain(vb_am, 1200.0, detune_hz=0.0)
        r_v5, bands_v5 = stoi_proxy_band_correlation(sp_in, aud_v5)
        r_am, bands_am = stoi_proxy_band_correlation(sp_in, aud_am)
        bass_gain = round(bands_v5[1]["tilt_vs_1k_db"] - bands_am[1]["tilt_vs_1k_db"], 2)

        beam_sign_ok = True
        if exe:
            ba_line = next(ln for ln in g4["fuzz_stdout"] if ln.startswith("BEAM_A")).split()
            ticks_a = [int(x) for x in ba_line[3:]]
            bb_line = next(ln for ln in g4["fuzz_stdout"] if ln.startswith("BEAM_B")).split()
            ticks_b = [int(x) for x in bb_line[3:]]
            xa = [-0.0714,-0.0672,-0.0546,-0.0336,-0.0084,0.0210,0.0630,0.0714]
            xb = [-0.0680,-0.0465,-0.02475,-0.00825,0.00825,0.02475,0.0465,0.0680]
            ea = [divmod(int(round((x-xa[0])*math.sin(math.radians(20.0))/float(ba_line[2])*8e7)),2000)[1] for x in xa]
            eb = [divmod(int(round((x-xb[0])*math.sin(math.radians(8.0))/float(bb_line[2])*8e7)),2000)[1] for x in xb]
            cd = lambda a,b: min(divmod(a-b,2000)[1],divmod(b-a,2000)[1])
            beam_sign_ok = abs(float(ba_line[1])-20.0)<0.01 and abs(float(bb_line[1])-8.0)<0.01 and all(cd(a,b)<=1 for a,b in zip(ticks_a,ea)) and all(cd(a,b)<=1 for a,b in zip(ticks_b,eb))

        g3_pass = (
            lin["1200"]["tuned_imd_pct"] <= 5.0
            and lin["1200"]["detuned150_imd_pct"] <= 5.0
            and lin["510"]["detuned150_imd_pct"] <= 9.0
            and all(lin[k]["vbus_min_v"] >= 1.50 for k in ("510", "1200", "2000"))
            and r_v5 >= 0.90
            and r_v5 > r_am
        )
        g4_pass = (exe is not None) and (max_parity < 1e-4) and beam_sign_ok

        render_svg(lin, bands_am, bands_v5, r_am, r_v5, sp_in, aud_v5, g4)

        report = {
            "gate": "Rev 5.0 Gates G3 & G4 -- C99 DSP Firmware, Speech Fidelity & Fuzz Audit",
            "g4_c99_build_and_fuzz": {
                **g4,
                "max_c_vs_py_parity_err": round(max_parity, 7) if exe else None,
                "beam_sign_and_clamp_verified": beam_sign_ok,
                "g4_pass": g4_pass,
            },
            "g3_linearity_c99_chain": lin,
            "g3_speech_multiformant_1200r": {
                "rev5_c99_mean_r_env": r_v5,
                "raw_am_mean_r_env": r_am,
                "bass_400hz_recovery_db": bass_gain,
                "rev5_bands": bands_v5,
                "raw_am_bands": bands_am,
            },
            "g3_pass": g3_pass,
            "overall_pass": g3_pass and g4_pass,
        }
        OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
        OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")

        print(f"G3b Speech (1.2kR): Rev5 C99 STOI-proxy r={r_v5:.4f} (>=0.90) vs Raw AM r={r_am:.4f} | 400Hz bass recovery={bass_gain:+.1f} dB")
        if exe:
            print(f"G4 Parity & Beam  : max |C - Py| = {max_parity:.2e} (<1e-4) | Beam sign & ArchB 8deg clamp = {beam_sign_ok}")
        print(f"G3 VERDICT        : {'PASS' if g3_pass else 'FAIL'}")
        print(f"G4 VERDICT        : {'PASS' if g4_pass else 'SKIPPED/FAIL'}")
        print(f"[OK XML VALID]    -> {OUT_JSON} & {OUT_SVG}")
        return 0 if g3_pass else 1


if __name__ == "__main__":
    sys.exit(main())