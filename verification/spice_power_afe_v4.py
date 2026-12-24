#!/usr/bin/env python3
"""
Phonic Aegis V4.0 — Stage 1: ngspice High-Q Resonant Power Stage & Sub-Vocal AFE Suite
Drives genuine ngspice (via KiCad's ngspice.dll on Windows or libngspice.so on Linux) to verify:
  1. 40 kHz 1.65 mH LC 48 Vrms step-up into 4x TCT40-16T BVD RLC model:
     - Output Vrms, Zero-Voltage Switching (ZVS) Vds at turn-on, conversion efficiency,
       and inductor saturation current headroom (Isat = 1.2 A).
  2. Open-Transducer (TVS clamp < 105 Vpk) & Short-Transducer (inherent XL current limiting) faults.
  3. Sub-Vocal Differential Piezo AFE AC CMRR sweep (10 Hz - 100 kHz) with worst-case 1% resistor
     and 5% thyroid/sternum piezo mismatch, proving >28 dB CMRR across the sub-vocal band.
Outputs:
  - verification/results/spice_power_afe_v4.json
  - docs/assets/spice_power_afe_v4.svg
"""
import ctypes
import json
import math
import os
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
OUT_JSON = ROOT / "verification" / "results" / "spice_power_afe_v4.json"
OUT_SVG = ROOT / "docs" / "assets" / "spice_power_afe_v4.svg"

I_SAT_LIMIT_A = 1.20  # 1.65 mH shielded power inductor saturation rating (A)


class NgComplex(ctypes.Structure):
    _fields_ = [("cx_real", ctypes.c_double), ("cx_imag", ctypes.c_double)]


class VectorInfo(ctypes.Structure):
    _fields_ = [
        ("v_name", ctypes.c_char_p),
        ("v_type", ctypes.c_int),
        ("v_flags", ctypes.c_short),
        ("v_realdata", ctypes.POINTER(ctypes.c_double)),
        ("v_compdata", ctypes.POINTER(NgComplex)),
        ("v_length", ctypes.c_int),
    ]


class NgSpiceSession:
    """Thin, crash-safe ctypes wrapper around ngspice shared library (Windows & Linux)."""

    def __init__(self):
        self.lib = self._load_library()
        self.logs = []

        self._send_char_t = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
        self._send_stat_t = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
        self._exit_t = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_bool, ctypes.c_bool, ctypes.c_int, ctypes.c_void_p)

        self._cb_char = self._send_char_t(self._on_char)
        self._cb_stat = self._send_stat_t(self._on_stat)
        self._cb_exit = self._exit_t(self._on_exit)

        self.lib.ngSpice_Init.argtypes = [
            self._send_char_t,
            self._send_stat_t,
            self._exit_t,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        self.lib.ngSpice_Init.restype = ctypes.c_int

        self.lib.ngSpice_Command.argtypes = [ctypes.c_char_p]
        self.lib.ngSpice_Command.restype = ctypes.c_int

        self.lib.ngSpice_Circ.argtypes = [ctypes.POINTER(ctypes.c_char_p)]
        self.lib.ngSpice_Circ.restype = ctypes.c_int

        self.lib.ngGet_Vec_Info.argtypes = [ctypes.c_char_p]
        self.lib.ngGet_Vec_Info.restype = ctypes.POINTER(VectorInfo)

        rc = self.lib.ngSpice_Init(self._cb_char, self._cb_stat, self._cb_exit, None, None, None, None)
        if rc != 0:
            raise RuntimeError(f"ngSpice_Init failed with code {rc}")

    @staticmethod
    def _load_library():
        if os.name == "nt":
            kicad_bin = Path(r"C:\Program Files\KiCad\9.0\bin")
            if kicad_bin.exists():
                os.add_dll_directory(str(kicad_bin))
                dll = kicad_bin / "ngspice.dll"
                if dll.exists():
                    return ctypes.CDLL(str(dll))
            return ctypes.CDLL("ngspice.dll")
        for cand in ("libngspice.so.0", "libngspice.so", "/usr/lib/x86_64-linux-gnu/libngspice.so.0"):
            try:
                return ctypes.CDLL(cand)
            except OSError:
                continue
        raise RuntimeError("Could not load libngspice.so (install libngspice0)")

    def _on_char(self, msg, ident, user):
        if msg:
            self.logs.append(msg.decode("utf-8", errors="ignore"))
        return 0

    def _on_stat(self, msg, ident, user):
        return 0

    def _on_exit(self, status, immediate, quit_exit, ident, user):
        return status

    def cmd(self, text: str) -> int:
        return self.lib.ngSpice_Command(text.encode("ascii"))

    def run_netlist(self, lines: list[str]) -> None:
        self.logs.clear()
        self.cmd("destroy all")
        self.cmd("remcirc")
        arr_t = ctypes.c_char_p * (len(lines) + 1)
        arr = arr_t(*[ln.encode("ascii") for ln in lines], None)
        rc = self.lib.ngSpice_Circ(arr)
        if rc != 0:
            raise RuntimeError("ngSpice_Circ failed:\n" + "\n".join(self.logs[-15:]))
        rc = self.cmd("run")
        if rc != 0:
            raise RuntimeError("ngSpice run failed:\n" + "\n".join(self.logs[-15:]))

    def get_real(self, vec_name: str) -> np.ndarray:
        ptr = self.lib.ngGet_Vec_Info(vec_name.encode("ascii"))
        if not ptr:
            raise KeyError(f"SPICE vector not found: {vec_name}\nLogs: " + "\n".join(self.logs[-10:]))
        vi = ptr.contents
        n = vi.v_length
        if not vi.v_realdata or n <= 0:
            raise ValueError(f"SPICE real vector empty: {vec_name}")
        return np.ctypeslib.as_array(vi.v_realdata, shape=(n,)).copy()

    def get_complex(self, vec_name: str) -> np.ndarray:
        ptr = self.lib.ngGet_Vec_Info(vec_name.encode("ascii"))
        if not ptr:
            raise KeyError(f"SPICE vector not found: {vec_name}")
        vi = ptr.contents
        n = vi.v_length
        if vi.v_compdata and n > 0:
            arr = np.ctypeslib.as_array(vi.v_compdata, shape=(n,))
            return arr["cx_real"].astype(np.float64) + 1j * arr["cx_imag"].astype(np.float64)
        if vi.v_realdata and n > 0:
            return np.ctypeslib.as_array(vi.v_realdata, shape=(n,)).astype(np.complex128)
        raise ValueError(f"SPICE complex vector empty: {vec_name}")


def build_power_stage_netlist(mode: str = "nominal", c_tune_nf: float = 9.72, t_end_ms: float = 3.0) -> list[str]:
    """
    40 kHz 12V Full-Bridge -> 1.65 mH Resonant Step-Up -> 4x TCT40-16T BVD Stack + TVS Clamp.
    Modes: 'nominal' | 'open_fault' | 'short_fault'
    """
    if mode == "nominal":
        # 4x TCT40-16T BVD stack in series (Rm=2040, Lm=286.54m, Cm=55.25p, C0=0.60n)
        load_lines = [
            "C_bvd0 tx_p sw_n 0.60n",
            "R_bvd  tx_p bvd1 2040",
            "L_bvd  bvd1 bvd2 286.54m",
            "C_bvd  bvd2 sw_n 55.25p",
        ]
    elif mode == "open_fault":
        # Transducer unplugged (10 Meg leakage only)
        load_lines = ["R_open tx_p sw_n 10Meg"]
    elif mode == "short_fault":
        # Dead short across ultrasonic transducer terminals (0.5 Ohm fault)
        load_lines = ["R_short tx_p sw_n 0.5"]
    else:
        raise ValueError(mode)

    return [
        f"* Phonic Aegis V4.0 High-Q 1.65mH 48Vrms Resonant Stage ({mode})",
        ".options reltol=1e-4 abstol=1e-10 vntol=1e-6 method=gear",
        "Vdd vdd 0 DC 12.0",
        # 40.0 kHz dead-time H-bridge gate drives (T=25us, 370ns dead-time)
        "VgA gA 0 PULSE(0 10 0.0u 30n 30n 12.10u 25.0u)",
        "VgB gB 0 PULSE(0 10 12.5u 30n 30n 12.10u 25.0u)",
        # MOSFET H-Bridge: 80 mOhm Ron + body diode & 180 pF Coss
        ".model SWFET SW(Ron=0.08 Roff=1e7 Vt=5.0 Vh=0.4)",
        ".model DBODY D(Is=1e-9 N=1.2 Rs=0.05 Cjo=180p Vj=0.7 M=0.5)",
        ".model DTVS D(Is=1e-12 N=1.0 Rs=1.5 BV=82.0 IBV=1m Cjo=35p)",
        "S1 vdd sw_p gA 0 SWFET",
        "D1 sw_p vdd DBODY",
        "S2 sw_p 0   gB 0 SWFET",
        "D2 0 sw_p   DBODY",
        "S3 vdd sw_n gB 0 SWFET",
        "D3 sw_n vdd DBODY",
        "S4 sw_n 0   gA 0 SWFET",
        "D4 0 sw_n   DBODY",
        # 1.65 mH High-Q resonant inductor (DCR = 1.5 Ohm, Isat = 1.2 A) + sensing source
        "V_il sw_p il_n DC 0",
        "R_lres il_n l_mid 1.5",
        "L_res l_mid tx_p 1.65m",
        # Shunt tuning capacitance (C0g/NP0 film) + bidirectional 75V standoff TVS clamp
        f"C_tune tx_p ct_n {c_tune_nf:.3f}n",
        "R_ctesr ct_n sw_n 0.05",
        "D_tvs1 tvs_m tx_p DTVS",
        "D_tvs2 tvs_m sw_n DTVS",
        *load_lines,
        f".tran 25n {t_end_ms:.3f}m 0 {('15n' if mode=='nominal' else '50n')} uic",
        ".end",
    ]


def analyze_power_stage(sp: NgSpiceSession) -> dict:
    # 1. Nominal 48 Vrms ZVS run
    sp.run_netlist(build_power_stage_netlist("nominal", c_tune_nf=9.72, t_end_ms=3.0))
    t = sp.get_real("time")
    v_tx = sp.get_real("tx_p") - sp.get_real("sw_n")
    v_swp = sp.get_real("sw_p")
    v_ga = sp.get_real("ga")
    i_l = sp.get_real("v_il#branch")
    i_vdd = -sp.get_real("vdd#branch")

    # Steady-state window: last 16 cycles (2.60 ms .. 3.00 ms, >10 tau BVD)
    mask = (t >= 2.60e-3) & (t <= 3.00e-3)
    ts, vtx_s, il_s, ivdd_s, vswp_s, vga_s = t[mask], v_tx[mask], i_l[mask], i_vdd[mask], v_swp[mask], v_ga[mask]
    dt = np.diff(ts)

    def trapz_mean(y):
        return float(np.sum(0.5 * (y[:-1] + y[1:]) * dt) / (ts[-1] - ts[0]))

    v_tx_rms = math.sqrt(trapz_mean(vtx_s ** 2))
    v_tx_pk = float(np.max(np.abs(vtx_s)))
    i_l_rms = math.sqrt(trapz_mean(il_s ** 2))
    i_l_pk = float(np.max(np.abs(il_s)))
    p_in_dc = 12.0 * trapz_mean(ivdd_s)

    # Active power delivered to transducer motional resistance R_bvd (2040 Ohm)
    v_bvd1 = sp.get_real("bvd1")[mask]
    v_txp = sp.get_real("tx_p")[mask]
    p_load = trapz_mean(((v_txp - v_bvd1) ** 2) / 2040.0)
    eff_pct = 100.0 * p_load / max(p_in_dc, 1e-9)

    # ZVS verification: sample V_ds(S1) = 12.0 - V(sw_p) at rising edge of VgA (5V crossing)
    crossings = np.where((vga_s[:-1] < 5.0) & (vga_s[1:] >= 5.0))[0]
    vds_at_turnon = [float(12.0 - vswp_s[idx]) for idx in crossings]
    zvs_vds_avg = float(np.mean(vds_at_turnon)) if vds_at_turnon else 12.0
    zvs_achieved = zvs_vds_avg < 1.0  # < 1V out of 12V bus proves ZVS commutation

    # Extract 2 cycles (2.90..2.95 ms) for plotting
    pm = (t >= 2.90e-3) & (t <= 2.95e-3)
    nom_wave = {
        "t_us": ((t[pm] - 2.90e-3) * 1e6).tolist()[::6],
        "v_tx": v_tx[pm].tolist()[::3],
        "i_l_ma": (i_l[pm] * 1e3).tolist()[::3],
        "v_swp": v_swp[pm].tolist()[::3],
    }

    # 2. Open-Transducer Fault (TVS clamp verification)
    sp.run_netlist(build_power_stage_netlist("open_fault", c_tune_nf=9.72, t_end_ms=0.8))
    t_op = sp.get_real("time")
    v_op = sp.get_real("tx_p") - sp.get_real("sw_n")
    il_op = sp.get_real("v_il#branch")
    op_v_pk = float(np.max(np.abs(v_op)))
    op_il_pk = float(np.max(np.abs(il_op)))
    op_wave = {
        "t_us": (t_op * 1e6).tolist()[::40],
        "v_tx": v_op.tolist()[::40],
        "i_l_ma": (il_op * 1e3).tolist()[::40],
    }

    # 3. Short-Transducer Fault (Inherent 1.65 mH reactance limiting)
    sp.run_netlist(build_power_stage_netlist("short_fault", c_tune_nf=9.72, t_end_ms=0.8))
    t_sh = sp.get_real("time")
    v_sh = sp.get_real("tx_p") - sp.get_real("sw_n")
    il_sh = sp.get_real("v_il#branch")
    sh_v_pk = float(np.max(np.abs(v_sh)))
    sh_il_pk = float(np.max(np.abs(il_sh)))
    sh_wave = {
        "t_us": (t_sh * 1e6).tolist()[::40],
        "i_l_ma": (il_sh * 1e3).tolist()[::40],
    }

    return {
        "nominal": {
            "inductance_mh": 1.65,
            "c_tune_nf": 9.72,
            "f_sw_khz": 40.0,
            "v_tx_rms_v": round(v_tx_rms, 2),
            "v_tx_pk_v": round(v_tx_pk, 2),
            "i_l_rms_ma": round(i_l_rms * 1e3, 1),
            "i_l_pk_ma": round(i_l_pk * 1e3, 1),
            "i_sat_limit_a": I_SAT_LIMIT_A,
            "i_sat_headroom_ratio": round(I_SAT_LIMIT_A / max(i_l_pk, 1e-6), 2),
            "p_in_dc_w": round(p_in_dc, 3),
            "p_load_bvd_w": round(p_load, 3),
            "zvs_efficiency_pct": round(eff_pct, 2),
            "zvs_turnon_vds_v": round(zvs_vds_avg, 3),
            "zvs_verified": zvs_achieved,
            "within_48vrms_band": 44.0 <= v_tx_rms <= 52.0,
        },
        "open_fault": {
            "v_tx_clamp_pk_v": round(op_v_pk, 2),
            "i_l_pk_ma": round(op_il_pk * 1e3, 1),
            "i_sat_safe": op_il_pk < I_SAT_LIMIT_A,
            "sim_completed": bool(len(t_op) > 100 and t_op[-1] >= 0.75e-3), "clamp_safe_lt_105v": bool(60.0 < op_v_pk < 105.0 and op_il_pk > 0.05),
        },
        "short_fault": {
            "v_tx_pk_v": round(sh_v_pk, 2),
            "i_l_pk_ma": round(sh_il_pk * 1e3, 1),
            "i_sat_safe": sh_il_pk < I_SAT_LIMIT_A,
            "current_limited_below_nominal": sh_il_pk < i_l_pk,
        },
        "_waves": {"nom": nom_wave, "open": op_wave, "short": sh_wave},
    }


def build_afe_ac_netlist(mode: str, c_hp_nf: float, gbwp_mhz: float, buffered: bool = False) -> list[str]:
    """
    Differential thyroid/sternum piezo AFE AC sweep (10 Hz - 100 kHz).
    Worst-case corner: +/-1% resistors (R_IN=10k, R_FB=100k), +/-5% piezo Cp (12nF), +/-5% C_HP.
    When buffered=True, unity-gain high-Z front-end buffers isolate the 12 nF piezo from R_IN=10k.
    """
    aol = 1.0e5
    fp_hz = (gbwp_mhz * 1e6) / aol
    c_pole = 1.0 / (2.0 * math.pi * 1.0e3 * fp_hz)

    if mode == "diff":
        v_src = ["V_p in_p 0 AC 0.5 0", "V_n in_n 0 AC 0.5 180"]
    else:
        v_src = ["V_p in_p 0 AC 1.0 0", "V_n in_n 0 AC 1.0 0"]

    c_hp_p = c_hp_nf * 1.05
    c_hp_n = c_hp_nf * 0.95

    if buffered:
        # High-Z unity-gain instrumentation buffers (Rin=100G, R_bias=10M +/-1% matched)
        front_stage = [
            "R_bias_p s_p 0 10.1Meg",
            "R_bias_n s_n 0 9.9Meg",
            "E_bfp bfp 0 s_p 0 1.0",
            "R_bfp bfp drv_p 50",
            "E_bfn bfn 0 s_n 0 1.0",
            "R_bfn bfn drv_n 50",
            f"C_hp_p drv_p hp_p {c_hp_p:.3f}n",
            f"C_hp_n drv_n hp_n {c_hp_n:.3f}n",
        ]
    else:
        front_stage = [
            "R_bias_p s_p 0 10Meg",
            "R_bias_n s_n 0 10Meg",
            f"C_hp_p s_p hp_p {c_hp_p:.3f}n",
            f"C_hp_n s_n hp_n {c_hp_n:.3f}n",
        ]

    return [
        f"* Phonic Aegis V4.0 Differential Sub-Vocal Piezo AFE ({mode}, C_HP={c_hp_nf}nF, GBWP={gbwp_mhz}MHz, buf={buffered})",
        *v_src,
        "C_piezo_p in_p s_p 12.6n",
        "C_piezo_n in_n s_n 11.4n",
        *front_stage,
        "R_in_p hp_p op_p 9.9k",
        "R_in_n hp_n op_n 10.1k",
        "R_fb_p op_p 0 101.0k",
        "R_fb_n op_n vout 99.0k",
        "R_op_in op_p op_n 100G",
        f"G_ol 0 pole op_p op_n {aol / 1000.0:.6e}",
        "R_pole pole 0 1k",
        f"C_pole pole 0 {c_pole:.6e}",
        "E_buf buf 0 pole 0 1.0",
        "R_out buf vout 100",
        ".ac dec 40 10 100k",
        ".end",
    ]


def analyze_afe_cmrr(sp: NgSpiceSession) -> dict:
    configs = [
        ("baseline_mcp6002_100nf", 100.0, 1.0, False),
        ("upgraded_mcp6022_1uf", 2200.0, 10.0, True),
    ]
    out = {}
    waves = {}
    for key, c_hp_nf, gbwp_mhz, buffered in configs:
        sp.run_netlist(build_afe_ac_netlist("diff", c_hp_nf, gbwp_mhz, buffered))
        freq = np.real(sp.get_complex("frequency"))
        v_diff = np.abs(sp.get_complex("vout"))

        sp.run_netlist(build_afe_ac_netlist("cm", c_hp_nf, gbwp_mhz, buffered))
        v_cm = np.abs(sp.get_complex("vout"))

        cmrr_db = 20.0 * np.log10(np.maximum(v_diff, 1e-12) / np.maximum(v_cm, 1e-12))
        ad_db = 20.0 * np.log10(np.maximum(v_diff, 1e-12))

        # Sub-vocal voiceband: 80 Hz .. 4000 Hz
        vb = (freq >= 80.0) & (freq <= 4000.0)
        idx_1k = int(np.argmin(np.abs(freq - 1000.0)))
        idx_40k = int(np.argmin(np.abs(freq - 40000.0)))

        out[key] = {
            "c_hp_nf": c_hp_nf,
            "gbwp_mhz": gbwp_mhz,
            "diff_gain_1khz_db": round(float(ad_db[idx_1k]), 2),
            "diff_gain_40khz_db": round(float(ad_db[idx_40k]), 2),
            "cmrr_min_voiceband_80_4k_db": round(float(np.min(cmrr_db[vb])), 2),
            "cmrr_1khz_db": round(float(cmrr_db[idx_1k]), 2),
            "cmrr_40khz_db": round(float(cmrr_db[idx_40k]), 2),
            "passes_28db_cmrr_spec": bool(float(np.min(cmrr_db[vb])) > 28.0),
        }
        waves[key] = {"freq": freq.tolist(), "cmrr_db": cmrr_db.tolist(), "ad_db": ad_db.tolist()}

    out["_waves"] = waves
    return out


def render_svg(pwr: dict, afe: dict) -> None:
    W, H = 1140, 410
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" style="background:#070c17;width:100%;height:auto;border-radius:10px;font-family:Segoe UI,system-ui,sans-serif">',
        f'<rect x="0" y="0" width="{W}" height="{H}" fill="#070c17" rx="10"/>',
    ]

    # --- Panel 1: Nominal 48 Vrms ZVS Waveforms ---
    p1x, p1y, p1w, p1h = 14, 14, 360, 382
    lines.append(f'<rect x="{p1x}" y="{p1y}" width="{p1w}" height="{p1h}" fill="#0f172a" stroke="#2b3952" stroke-width="1.2" rx="8"/>')
    lines.append(f'<text x="{p1x+14}" y="38" fill="#38bdf8" font-size="13" font-weight="700">1. ngspice 1.65 mH 48 Vrms ZVS Stage</text>')
    nom = pwr["nominal"]
    lines.append(f'<text x="{p1x+14}" y="54" fill="#94a3b8" font-size="10.2">V_tx={nom["v_tx_rms_v"]} Vrms | Eff={nom["zvs_efficiency_pct"]}% | ZVS Vds={nom["zvs_turnon_vds_v"]}V</text>')

    ax0, ay0, aw, ah = p1x + 44, 72, p1w - 60, 236
    lines.append(f'<rect x="{ax0}" y="{ay0}" width="{aw}" height="{ah}" fill="#090e1a" stroke="#1e293b"/>')
    # Zero line
    ymid = ay0 + ah / 2.0
    lines.append(f'<line x1="{ax0}" y1="{ymid:.1f}" x2="{ax0+aw}" y2="{ymid:.1f}" stroke="#334155" stroke-dasharray="3,3"/>')
    for lbl, yv in (("+80V", ay0 + 8), ("0V", ymid + 3), ("-80V", ay0 + ah - 4)):
        lines.append(f'<text x="{ax0-5}" y="{yv:.1f}" fill="#64748b" font-size="9.5" text-anchor="end">{lbl}</text>')
    for t_lbl in (0, 25, 50):
        tx = ax0 + (t_lbl / 50.0) * aw
        lines.append(f'<text x="{tx:.1f}" y="{ay0+ah+13}" fill="#64748b" font-size="9.5" text-anchor="middle">{t_lbl} us</text>')

    nw = pwr["_waves"]["nom"]
    pts_vtx = " ".join(f"{ax0 + (t/50.0)*aw:.1f},{ymid - (max(-80,min(80,v))/80.0)*(ah/2):.1f}" for t, v in zip(nw["t_us"], nw["v_tx"]))
    # Scale I_L (mA) onto +/-250 mA full-scale
    pts_il = " ".join(f"{ax0 + (t/50.0)*aw:.1f},{ymid - (max(-250,min(250,i))/250.0)*(ah/2):.1f}" for t, i in zip(nw["t_us"], nw["i_l_ma"]))
    # Scale V_swp (0..12V) onto bottom half
    pts_sw = " ".join(f"{ax0 + (t/50.0)*aw:.1f},{ay0+ah - (max(-2,min(14,v))/16.0)*55.0 - 10:.1f}" for t, v in zip(nw["t_us"], nw["v_swp"]))
    lines.append(f'<polyline fill="none" stroke="#38bdf8" stroke-width="2.0" points="{pts_vtx}"/>')
    lines.append(f'<polyline fill="none" stroke="#22c55e" stroke-width="1.8" points="{pts_il}"/>')
    lines.append(f'<polyline fill="none" stroke="#f59e0b" stroke-width="1.3" opacity="0.85" points="{pts_sw}"/>')
    lines.append(f'<rect x="{p1x+14}" y="330" width="{p1w-28}" height="52" fill="#090e1a" rx="6"/>')
    lines.append(f'<text x="{p1x+22}" y="348" fill="#38bdf8" font-size="10" font-weight="700">&#9644; V_tx ({nom["v_tx_rms_v"]} Vrms)  <tspan fill="#22c55e">&#9644; I_L ({nom["i_l_pk_ma"]} mApk)</tspan></text>')
    lines.append(f'<text x="{p1x+22}" y="366" fill="#f59e0b" font-size="10">&#9644; V_swp (12V H-bridge) &middot; Isat margin: {nom["i_sat_headroom_ratio"]}x</text>')

    # --- Panel 2: Open & Short Fault Protection ---
    p2x, p2y, p2w, p2h = 388, 14, 360, 382
    lines.append(f'<rect x="{p2x}" y="{p2y}" width="{p2w}" height="{p2h}" fill="#0f172a" stroke="#2b3952" stroke-width="1.2" rx="8"/>')
    lines.append(f'<text x="{p2x+14}" y="38" fill="#38bdf8" font-size="13" font-weight="700">2. Open &amp; Short Transducer Fault Envelopes</text>')
    op, sh = pwr["open_fault"], pwr["short_fault"]
    lines.append(f'<text x="{p2x+14}" y="54" fill="#94a3b8" font-size="10.2">Open TVS clamp: {op["v_tx_clamp_pk_v"]} Vpk | Short I_L: {sh["i_l_pk_ma"]} mApk</text>')

    bx0, by0, bw, bh = p2x + 48, 72, p2w - 64, 236
    lines.append(f'<rect x="{bx0}" y="{by0}" width="{bw}" height="{bh}" fill="#090e1a" stroke="#1e293b"/>')
    ym2 = by0 + bh / 2.0
    lines.append(f'<line x1="{bx0}" y1="{ym2:.1f}" x2="{bx0+bw}" y2="{ym2:.1f}" stroke="#334155" stroke-dasharray="3,3"/>')
    # +/-105V limit lines
    y_lim_p = ym2 - (105.0 / 120.0) * (bh / 2)
    y_lim_n = ym2 + (105.0 / 120.0) * (bh / 2)
    lines.append(f'<line x1="{bx0}" y1="{y_lim_p:.1f}" x2="{bx0+bw}" y2="{y_lim_p:.1f}" stroke="#ef4444" stroke-dasharray="4,3"/>')
    lines.append(f'<line x1="{bx0}" y1="{y_lim_n:.1f}" x2="{bx0+bw}" y2="{y_lim_n:.1f}" stroke="#ef4444" stroke-dasharray="4,3"/>')
    for lbl, yv in (("+120V", by0 + 8), ("0", ym2 + 3), ("-120V", by0 + bh - 4)):
        lines.append(f'<text x="{bx0-5}" y="{yv:.1f}" fill="#64748b" font-size="9.5" text-anchor="end">{lbl}</text>')
    for t_lbl in (0, 400, 800):
        tx = bx0 + (t_lbl / 800.0) * bw
        lines.append(f'<text x="{tx:.1f}" y="{by0+bh+13}" fill="#64748b" font-size="9.5" text-anchor="middle">{t_lbl} us</text>')

    ow, sw = pwr["_waves"]["open"], pwr["_waves"]["short"]
    pts_opv = " ".join(f"{bx0 + (t/800.0)*bw:.1f},{ym2 - (max(-120,min(120,v))/120.0)*(bh/2):.1f}" for t, v in zip(ow["t_us"], ow["v_tx"]))
    pts_shi = " ".join(f"{bx0 + (t/800.0)*bw:.1f},{ym2 - (max(-1200,min(1200,i))/1200.0)*(bh/2):.1f}" for t, i in zip(sw["t_us"], sw["i_l_ma"]))
    lines.append(f'<polyline fill="none" stroke="#f59e0b" stroke-width="1.6" points="{pts_opv}"/>')
    lines.append(f'<polyline fill="none" stroke="#a855f7" stroke-width="1.8" points="{pts_shi}"/>')
    lines.append(f'<rect x="{p2x+14}" y="330" width="{p2w-28}" height="52" fill="#090e1a" rx="6"/>')
    lines.append(f'<text x="{p2x+22}" y="348" fill="#f59e0b" font-size="10" font-weight="700">&#9644; Open V_tx ({op["v_tx_clamp_pk_v"]} Vpk &lt; 105V TVS)  <tspan fill="#ef4444">--- Clamp</tspan></text>')
    lines.append(f'<text x="{p2x+22}" y="366" fill="#a855f7" font-size="10">&#9644; Short I_L ({sh["i_l_pk_ma"]} mApk &lt;&lt; 1200 mA Isat)</text>')

    # --- Panel 3: Differential Sub-Vocal AFE CMRR Sweep ---
    p3x, p3y, p3w, p3h = 762, 14, 364, 382
    lines.append(f'<rect x="{p3x}" y="{p3y}" width="{p3w}" height="{p3h}" fill="#0f172a" stroke="#2b3952" stroke-width="1.2" rx="8"/>')
    lines.append(f'<text x="{p3x+14}" y="38" fill="#38bdf8" font-size="13" font-weight="700">3. Differential Piezo AFE CMRR (ngspice AC)</text>')
    a_base = afe["baseline_mcp6002_100nf"]
    a_upg = afe["upgraded_mcp6022_1uf"]
    lines.append(f'<text x="{p3x+14}" y="54" fill="#94a3b8" font-size="10.2">WC 1% R + 5% Piezo | Hi-Z Buf/MCP6022 min={a_upg["cmrr_min_voiceband_80_4k_db"]} dB</text>')

    cx0, cy0, cw, ch = p3x + 44, 72, p3w - 60, 236
    lines.append(f'<rect x="{cx0}" y="{cy0}" width="{cw}" height="{ch}" fill="#090e1a" stroke="#1e293b"/>')

    def fx(f_hz):
        return cx0 + ((math.log10(max(10.0, min(1e5, f_hz))) - 1.0) / 4.0) * cw

    def cy(db):
        return cy0 + ((60.0 - max(0.0, min(60.0, db))) / 60.0) * ch

    # Voiceband shading (80 Hz .. 4 kHz)
    vx1, vx2 = fx(80.0), fx(4000.0)
    lines.append(f'<rect x="{vx1:.1f}" y="{cy0}" width="{vx2-vx1:.1f}" height="{ch}" fill="#38bdf8" opacity="0.09"/>')
    lines.append(f'<text x="{(vx1+vx2)/2:.1f}" y="{cy0+13}" fill="#7dd3fc" font-size="9.5" text-anchor="middle">Sub-Vocal Band (80 Hz-4 kHz)</text>')

    for db_tick in (0, 20, 28, 40, 60):
        y = cy(db_tick)
        col = "#ef4444" if db_tick == 28 else "#1e293b"
        dash = ' stroke-dasharray="4,3"' if db_tick == 28 else ""
        lines.append(f'<line x1="{cx0}" y1="{y:.1f}" x2="{cx0+cw}" y2="{y:.1f}" stroke="{col}"{dash}/>')
        lines.append(f'<text x="{cx0-5}" y="{y+3:.1f}" fill="{"#fca5a5" if db_tick==28 else "#64748b"}" font-size="9.5" text-anchor="end">{db_tick}dB</text>')
    for f_tick, flbl in ((10, "10"), (100, "100"), (1000, "1k"), (10000, "10k"), (100000, "100k")):
        x = fx(f_tick)
        lines.append(f'<line x1="{x:.1f}" y1="{cy0}" x2="{x:.1f}" y2="{cy0+ch}" stroke="#1e293b"/>')
        lines.append(f'<text x="{x:.1f}" y="{cy0+ch+13}" fill="#64748b" font-size="9.5" text-anchor="middle">{flbl}</text>')

    wb = afe["_waves"]["baseline_mcp6002_100nf"]
    wu = afe["_waves"]["upgraded_mcp6022_1uf"]
    pts_b = " ".join(f"{fx(f):.1f},{cy(c):.1f}" for f, c in zip(wb["freq"], wb["cmrr_db"]))
    pts_u = " ".join(f"{fx(f):.1f},{cy(c):.1f}" for f, c in zip(wu["freq"], wu["cmrr_db"]))
    lines.append(f'<polyline fill="none" stroke="#f59e0b" stroke-width="1.8" points="{pts_b}"/>')
    lines.append(f'<polyline fill="none" stroke="#22c55e" stroke-width="2.1" points="{pts_u}"/>')
    lines.append(f'<rect x="{p3x+14}" y="330" width="{p3w-28}" height="52" fill="#090e1a" rx="6"/>')
    lines.append(f'<text x="{p3x+22}" y="348" fill="#22c55e" font-size="10" font-weight="700">&#9644; Hi-Z Buf+MCP6022 ({a_upg["cmrr_min_voiceband_80_4k_db"]} dB min) <tspan fill="#ef4444">--- 28 dB Spec</tspan></text>')
    lines.append(f'<text x="{p3x+22}" y="366" fill="#f59e0b" font-size="10">&#9644; Unbuf 10k+MCP6002 ({a_base["cmrr_min_voiceband_80_4k_db"]} dB min @ 80Hz, {a_base["cmrr_1khz_db"]} dB @ 1kHz)</text>')

    lines.append("</svg>")
    OUT_SVG.parent.mkdir(parents=True, exist_ok=True)
    OUT_SVG.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    sp = NgSpiceSession()
    pwr = analyze_power_stage(sp)
    afe = analyze_afe_cmrr(sp)
    render_svg(pwr, afe)

    # Clean JSON without raw waveform arrays
    pwr_clean = {k: v for k, v in pwr.items() if k != "_waves"}
    afe_clean = {k: v for k, v in afe.items() if k != "_waves"}
    nom = pwr_clean["nominal"]
    op = pwr_clean["open_fault"]
    sh = pwr_clean["short_fault"]
    a_base = afe_clean["baseline_mcp6002_100nf"]
    a_upg = afe_clean["upgraded_mcp6022_1uf"]

    overall_pass = (
        nom["zvs_verified"]
        and nom["within_48vrms_band"]
        and (80.0 <= nom["zvs_efficiency_pct"] < 100.0)
        and nom["i_sat_headroom_ratio"] >= 2.0
        and op["sim_completed"] and op["clamp_safe_lt_105v"]
        and op["i_sat_safe"]
        and sh["i_sat_safe"]
        and sh["current_limited_below_nominal"]
        and a_upg["passes_28db_cmrr_spec"]
    )

    report = {
        "engine": "ngspice_shared_ctypes",
        "power_stage_48vrms_1p65mh": pwr_clean,
        "subvocal_afe_cmrr": afe_clean,
        "overall_pass": overall_pass,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("=== STAGE 1: NGSPICE HIGH-Q POWER STAGE & SUB-VOCAL AFE AUDIT ===")
    print(f"48 Vrms ZVS Stage : V_tx={nom['v_tx_rms_v']} Vrms ({nom['v_tx_pk_v']} Vpk) | I_L={nom['i_l_rms_ma']} mArms ({nom['i_l_pk_ma']} mApk) | Isat headroom={nom['i_sat_headroom_ratio']}x")
    print(f"ZVS & Efficiency  : Vds@turn-on={nom['zvs_turnon_vds_v']} V (ZVS={nom['zvs_verified']}) | P_in={nom['p_in_dc_w']} W -> P_bvd={nom['p_load_bvd_w']} W | Eff={nom['zvs_efficiency_pct']}%")
    print(f"Open-Load Fault   : V_clamp={op['v_tx_clamp_pk_v']} Vpk (<105V={op['clamp_safe_lt_105v']}) | I_L_pk={op['i_l_pk_ma']} mA (Isat_safe={op['i_sat_safe']})")
    print(f"Short-Load Fault  : I_L_pk={sh['i_l_pk_ma']} mA (< nominal={sh['current_limited_below_nominal']}, Isat_safe={sh['i_sat_safe']})")
    print(f"AFE CMRR (100nF)  : min(80-4kHz)={a_base['cmrr_min_voiceband_80_4k_db']} dB | @1kHz={a_base['cmrr_1khz_db']} dB | @40kHz={a_base['cmrr_40khz_db']} dB")
    print(f"AFE CMRR (Hi-Z/22): min(80-4kHz)={a_upg['cmrr_min_voiceband_80_4k_db']} dB | @1kHz={a_upg['cmrr_1khz_db']} dB | @40kHz={a_upg['cmrr_40khz_db']} dB | >28dB={a_upg['passes_28db_cmrr_spec']}")
    print(f"OVERALL VERDICT   : {'PASS' if overall_pass else 'FAIL'}")
    print(f"[OK] Saved -> {OUT_JSON} & {OUT_SVG}")
    return 0 if overall_pass else 1


if __name__ == "__main__":
    sys.exit(main())