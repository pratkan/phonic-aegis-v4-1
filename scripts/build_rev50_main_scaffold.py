#!/usr/bin/env python3
"""
Scaffold the Option B Rear Motherboard (4-Layer Schematic + Placed PCB):
  hardware/rev50_main/phonic_aegis_v5_0_main.kicad_sch
  hardware/rev50_main/phonic_aegis_v5_0_main.kicad_pcb

Locks 180.0 x 155.0 mm outline, 4x M3 mounting holes (H1..H4), and mating F.Cu
mezzanine sockets (J_MEZZ_HV, J_MEZZ_TOF) directly against the verified Front
Array PCB (hardware/rev50_array/phonic_aegis_v5_0_array.kicad_pcb), and places
all three Rev 5.0 hardware ECO blocks:
  - ECO-1: 8x EE16 N87 push-pull channels (UCC27525 + Dual NMOS + 470 uH + RCD)
  - ECO-2: 12 kHz Dynamic V_bus FPWM Buck + MCP4921 SPI DAC + 12V/3.3V rails
  - ECO-3: STM32G474RET6 DSP + SN74LVC1G08 Hardware ToF VETO_INT Interlock

Requires KiCad 9.0 bundled Python 3.11 (pcbnew + kicad-cli).
"""
from __future__ import annotations

from collections import Counter
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any
import uuid

import pcbnew

ROOT = Path(__file__).resolve().parent.parent
ARRAY_PCB = ROOT / "hardware" / "rev50_array" / "phonic_aegis_v5_0_array.kicad_pcb"
MAIN_DIR = ROOT / "hardware" / "rev50_main"
PROJECT_NAME = "phonic_aegis_v5_0_main"

BOARD_W_MM = 180.0
BOARD_H_MM = 155.0

KEEP_HEADER_KEYWORDS = {
    "version",
    "generator",
    "generator_version",
    "general",
    "paper",
    "setup",
}


def v2mm(x: float, y: float) -> pcbnew.VECTOR2I:
    return pcbnew.VECTOR2I(int(pcbnew.FromMM(x)), int(pcbnew.FromMM(y)))


def pad_xy_mm(pad: pcbnew.PAD) -> tuple[float, float]:
    pos = pad.GetPosition()
    return float(pcbnew.ToMM(pos.x)), float(pcbnew.ToMM(pos.y))


def find_kicad_dirs() -> tuple[Path, str | None]:
    fp_candidates = [
        Path(r"C:\Program Files\KiCad\9.0\share\kicad\footprints"),
        Path(r"C:\Program Files\KiCad\8.0\share\kicad\footprints"),
        Path("/usr/share/kicad/footprints"),
    ]
    fp_dir = next((p for p in fp_candidates if p.exists()), None)
    if fp_dir is None:
        raise RuntimeError("Could not locate KiCad standard footprints directory.")

    found = shutil.which("kicad-cli")
    cli_candidates = [
        Path(found) if found else None,
        Path(r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe"),
        Path(r"C:\Program Files\KiCad\8.0\bin\kicad-cli.exe"),
    ]
    kcli = next((str(p) for p in cli_candidates if p and p.exists()), None)
    return fp_dir, kcli


def resolve_fp(std_fp_dir: Path, lib_name: str, candidates: list[str]) -> tuple[Path, str, str]:
    """Return (pretty_dir, lib_name, fp_name) for the first matching KiCad footprint."""
    pretty_dir = (ROOT / f"{lib_name}.pretty") if lib_name == "Aegis_Custom" else (std_fp_dir / f"{lib_name}.pretty")
    if not pretty_dir.exists():
        raise RuntimeError(f"Footprint library directory not found: {pretty_dir}")
    for cand in candidates:
        if (pretty_dir / f"{cand}.kicad_mod").exists():
            return pretty_dir, lib_name, cand
    # Fallback prefix match
    for cand in candidates:
        hits = sorted(pretty_dir.glob(f"{cand}*.kicad_mod"))
        if hits:
            return pretty_dir, lib_name, hits[0].stem
    raise RuntimeError(f"No matching footprint in {lib_name}.pretty for candidates: {candidates}")


def ensure_lib_tables(dst_dir: Path) -> None:
    for fn in ("fp-lib-table", "sym-lib-table"):
        src = ROOT / fn
        dst = dst_dir / fn
        if src.exists():
            t = src.read_text(encoding="utf-8")
            dst.write_text(re.sub(r"\$\{KIPRJMOD\}[/\\]+", "${KIPRJMOD}/../../", t), encoding="utf-8")


def ensure_ee16_footprint() -> Path:
    """Create a clean 10-pin (5+5) EE16 N87 vertical transformer bobbin footprint in Aegis_Custom.pretty."""
    pretty_dir = ROOT / "Aegis_Custom.pretty"
    pretty_dir.mkdir(parents=True, exist_ok=True)
    fp_path = pretty_dir / "Transformer_EE16_5x2.kicad_mod"

    # Standard EE16 5+5 bobbin: 3.0 mm pin pitch (12.0 mm span), 12.5 mm pri-sec creepage, 17.5 x 15.5 mm body
    bw, bh = 8.75, 7.75
    cw, ch = 8.95, 7.95
    pads: list[str] = []
    for i in range(5):
        px = -6.0 + i * 3.0
        shape = "rect" if i == 0 else "circle"
        pads.append(
            f'  (pad "{i + 1}" thru_hole {shape} (at {px:.2f} -6.25) (size 1.80 1.80) (drill 1.00) '
            f'(layers "*.Cu" "*.Mask") (uuid "{uuid.uuid4()}"))'
        )
    for i in range(5):
        px = -6.0 + i * 3.0
        pads.append(
            f'  (pad "{6 + i}" thru_hole circle (at {px:.2f} 6.25) (size 1.80 1.80) (drill 1.00) '
            f'(layers "*.Cu" "*.Mask") (uuid "{uuid.uuid4()}"))'
        )

    lines = [
        '(footprint "Transformer_EE16_5x2"',
        "  (version 20241229)",
        '  (generator "pcbnew")',
        '  (generator_version "9.0")',
        '  (layer "F.Cu")',
        '  (descr "EE16 N87 5+5 Vertical Push-Pull Transformer Bobbin, 3.0mm pitch, 12.5mm row spacing")',
        '  (tags "transformer EE16 N87 push-pull")',
        '  (property "Reference" "T**" (at 0 -9.0 0) (layer "F.SilkS") (uuid "' + str(uuid.uuid4()) + '") (effects (font (size 1 1) (thickness 0.15))))',
        '  (property "Value" "EE16_N87" (at 0 9.0 0) (layer "F.Fab") (uuid "' + str(uuid.uuid4()) + '") (effects (font (size 1 1) (thickness 0.15))))',
        '  (property "Footprint" "" (at 0 0 0) (layer "F.Fab") (hide yes) (uuid "' + str(uuid.uuid4()) + '") (effects (font (size 1 1) (thickness 0.15))))',
        '  (property "Datasheet" "" (at 0 0 0) (layer "F.Fab") (hide yes) (uuid "' + str(uuid.uuid4()) + '") (effects (font (size 1 1) (thickness 0.15))))',
        "  (attr through_hole)",
        f'  (fp_rect (start {-bw:.2f} {-bh:.2f}) (end {bw:.2f} {bh:.2f}) (stroke (width 0.12) (type solid)) (fill none) (layer "F.SilkS") (uuid "{uuid.uuid4()}"))',
        f'  (fp_rect (start {-bw:.2f} {-bh:.2f}) (end {bw:.2f} {bh:.2f}) (stroke (width 0.10) (type solid)) (fill none) (layer "F.Fab") (uuid "{uuid.uuid4()}"))',
        f'  (fp_rect (start {-cw:.2f} {-ch:.2f}) (end {cw:.2f} {ch:.2f}) (stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd") (uuid "{uuid.uuid4()}"))',
        f'  (fp_circle (center -7.5 -7.0) (end -7.1 -7.0) (stroke (width 0.15) (type solid)) (fill solid) (layer "F.SilkS") (uuid "{uuid.uuid4()}"))',
        *pads,
        ")",
    ]
    fp_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return fp_path


def read_array_interface(array_pcb: Path) -> dict[str, Any]:
    """Extract exact Board A coordinates for H1..H4, J_MEZZ_HV, and J_MEZZ_TOF."""
    if not array_pcb.exists():
        raise RuntimeError(f"Front Array PCB not found: {array_pcb}")
    b = pcbnew.LoadBoard(str(array_pcb))
    info: dict[str, Any] = {"holes": [], "connectors": {}}

    for fp in b.GetFootprints():
        ref = fp.GetReference()
        if ref in ("H1", "H2", "H3", "H4"):
            pos = fp.GetPosition()
            info["holes"].append((ref, round(pcbnew.ToMM(pos.x), 3), round(pcbnew.ToMM(pos.y), 3)))
        elif ref in ("J_MEZZ_HV", "J_MEZZ_TOF"):
            pads: dict[str, tuple[float, float, str]] = {}
            for p in fp.Pads():
                px, py = pad_xy_mm(p)
                pads[p.GetNumber()] = (round(px, 3), round(py, 3), p.GetNetname())
            info["connectors"][ref] = pads

    info["holes"].sort(key=lambda item: item[0])
    if len(info["holes"]) != 4 or "J_MEZZ_HV" not in info["connectors"] or "J_MEZZ_TOF" not in info["connectors"]:
        raise RuntimeError("Front Array PCB is missing H1..H4, J_MEZZ_HV, or J_MEZZ_TOF.")
    return info


def solve_mating_socket(pretty_dir: Path, fp_name: str, target_pads: dict[str, tuple[float, float, str]]) -> dict[str, Any]:
    mod_txt = (pretty_dir / (fp_name + '.kicad_mod')).read_text(encoding='utf-8')
    raw_pads = [(m.group(1), float(m.group(2)), float(m.group(3))) for m in re.finditer('\\(pad\\s+\\x22([^\\x22]+)\\x22[^()]*?\\(at\\s+([-\\d.]+)\\s+([-\\d.]+)', mod_txt)]
    if not raw_pads: raise RuntimeError(fp_name)
    best = None
    target_pts = [(tx, ty, tnet, tnum) for tnum, (tx, ty, tnet) in target_pads.items()]
    anchor_x, anchor_y, _, anchor_num = target_pts[0]
    for angle in (0.0, 90.0, 180.0, -90.0):
        rad = math.radians(angle)
        ca, sa = math.cos(rad), math.sin(rad)
        local_pads = {pnum: (lx * ca + ly * sa, -lx * sa + ly * ca) for pnum, lx, ly in raw_pads}
        for cand_num, (lx, ly) in local_pads.items():
            dx, dy = anchor_x - lx, anchor_y - ly
            pin_to_net = {}
            max_err = 0.0
            exact_num_matches = 0
            used_targets = set()
            valid = True
            for snum, (sx, sy) in local_pads.items():
                wx, wy = sx + dx, sy + dy
                best_d, best_t = 999.0, None
                for tx, ty, tnet, tnum in target_pts:
                    d = math.hypot(wx - tx, wy - ty)
                    if d < best_d: best_d, best_t = d, (tnum, tnet)
                if best_t is None or best_d > 0.05 or best_t[0] in used_targets:
                    valid = False
                    break
                used_targets.add(best_t[0])
                max_err = max(max_err, best_d)
                pin_to_net[snum] = best_t[1]
                if snum == best_t[0]: exact_num_matches += 1
            if valid:
                cand_res = dict(x=round(dx, 3), y=round(dy, 3), angle=angle, max_err=max_err, exact_num_matches=exact_num_matches, pin_to_net=pin_to_net)
                if best is None or (cand_res['exact_num_matches'], -cand_res['max_err']) > (best['exact_num_matches'], -best['max_err']): best = cand_res
    if best is None: raise RuntimeError(fp_name)
    return best

def extract_seed_header(src_pcb: Path) -> list[str]:
    txt = src_pcb.read_text(encoding="utf-8")
    out: list[str] = []
    n = len(txt)
    depth = 0
    in_str = False
    esc = False
    i = 0
    while i < n:
        ch = txt[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            i += 1
            continue
        if ch == "(":
            if depth == 1:
                start = i
                m_kw = re.match(r"\(([A-Za-z0-9_.-]+)", txt[i : i + 64])
                kw = m_kw.group(1) if m_kw else ""
                sd = 0
                ss = False
                se = False
                j = i
                while j < n:
                    c2 = txt[j]
                    if ss:
                        if se:
                            se = False
                        elif c2 == "\\":
                            se = True
                        elif c2 == '"':
                            ss = False
                    else:
                        if c2 == '"':
                            ss = True
                        elif c2 == "(":
                            sd += 1
                        elif c2 == ")":
                            sd -= 1
                            if sd == 0:
                                if kw in KEEP_HEADER_KEYWORDS:
                                    out.append("\t" + txt[start : j + 1].strip())
                                i = j + 1
                                break
                    j += 1
                else:
                    break
                continue
            depth += 1
        elif ch == ")":
            depth -= 1
        i += 1
    return out


# ---------------------------------------------------------------------------
# 1. Design Component Registry (Shared by Both Schematic and PCB)
# ---------------------------------------------------------------------------
def build_design_spec(std_fp_dir: Path, array_if: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build unified component + pin-net + placement spec for Board B."""
    fp_mh = resolve_fp(std_fp_dir, "MountingHole", ["MountingHole_3.2mm_M3"])
    fp_sock2x8 = resolve_fp(std_fp_dir, "Connector_PinSocket_2.54mm", ["PinSocket_2x08_P2.54mm_Vertical"])
    fp_sock1x6 = resolve_fp(std_fp_dir, "Connector_PinSocket_2.54mm", ["PinSocket_1x06_P2.54mm_Vertical"])
    fp_hdr1x5 = resolve_fp(std_fp_dir, "Connector_PinHeader_2.54mm", ["PinHeader_1x05_P2.54mm_Vertical"])
    fp_pwr2 = resolve_fp(
        std_fp_dir,
        "TerminalBlock_Phoenix",
        [
            "TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm_Horizontal",
            "TerminalBlock_Phoenix_MKDS-1,5-2_1x02_P5.00mm_Horizontal",
            "TerminalBlock_Phoenix_MPT-0,5-2-2.54_1x02_P2.54mm_Horizontal",
        ],
    )
    fp_soic8 = resolve_fp(std_fp_dir, "Package_SO", ["SOIC-8_3.9x4.9mm_P1.27mm"])
    fp_sot23 = resolve_fp(std_fp_dir, "Package_TO_SOT_SMD", ["SOT-23"])
    fp_sot23_5 = resolve_fp(std_fp_dir, "Package_TO_SOT_SMD", ["SOT-23-5"])
    fp_sot223 = resolve_fp(std_fp_dir, "Package_TO_SOT_SMD", ["SOT-223-3_TabPin2"])
    fp_to252 = resolve_fp(std_fp_dir, "Package_TO_SOT_SMD", ["TO-252-2", "SOT-223-3_TabPin2"])
    fp_lqfp64 = resolve_fp(std_fp_dir, "Package_QFP", ["LQFP-64_10x10mm_P0.5mm"])
    fp_ee16 = resolve_fp(std_fp_dir, "Aegis_Custom", ["Transformer_EE16_5x2"])
    fp_l_ser = resolve_fp(
        std_fp_dir,
        "Inductor_SMD",
        ["L_Bourns_SRR1260", "L_10.4x10.4_H4.8", "L_10.4x10.4_H4.8_HandSoldering", "L_7.3x7.3_H4.5", "L_6.3x6.3_H3"],
    )
    fp_l_buck = resolve_fp(
        std_fp_dir,
        "Inductor_SMD",
        ["L_Bourns_SRR1260", "L_12x12mm_H4.5mm", "L_10.4x10.4_H4.8", "L_7.3x7.3_H4.5"],
    )
    fp_r0603 = resolve_fp(std_fp_dir, "Resistor_SMD", ["R_0603_1608Metric"])
    fp_r0805 = resolve_fp(std_fp_dir, "Resistor_SMD", ["R_0805_2012Metric"])
    fp_r1206 = resolve_fp(std_fp_dir, "Resistor_SMD", ["R_1206_3216Metric"])
    fp_c0603 = resolve_fp(std_fp_dir, "Capacitor_SMD", ["C_0603_1608Metric"])
    fp_c0805 = resolve_fp(std_fp_dir, "Capacitor_SMD", ["C_0805_2012Metric"])
    fp_c1206 = resolve_fp(std_fp_dir, "Capacitor_SMD", ["C_1206_3216Metric"])
    fp_c1210 = resolve_fp(std_fp_dir, "Capacitor_SMD", ["C_1210_3225Metric", "C_1206_3216Metric"])
    fp_led0805 = resolve_fp(std_fp_dir, "LED_SMD", ["LED_0805_2012Metric"])
    fp_xtal = resolve_fp(
        std_fp_dir,
        "Crystal",
        ["Crystal_SMD_3225-4Pin_3.2x2.5mm", "Crystal_SMD_5032-4Pin_5.0x3.2mm"],
    )

    hv_mate = solve_mating_socket(fp_sock2x8[0], fp_sock2x8[2], array_if["connectors"]["J_MEZZ_HV"])
    tof_mate = solve_mating_socket(fp_sock1x6[0], fp_sock1x6[2], array_if["connectors"]["J_MEZZ_TOF"])

    comps: list[dict[str, Any]] = []

    def add_comp(
        ref: str,
        val: str,
        sym: str,
        fp_tuple: tuple[Path, str, str],
        x: float,
        y: float,
        pin_nets: dict[str, str],
        angle: float = 0.0,
        in_bom: bool = True,
        show_ref: bool = False,
        block: str = "",
    ) -> None:
        comps.append(
            {
                "ref": ref,
                "val": val,
                "sym": sym,
                "fp_dir": fp_tuple[0],
                "fp_lib": fp_tuple[1],
                "fp_name": fp_tuple[2],
                "fp_id": f"{fp_tuple[1]}:{fp_tuple[2]}",
                "x": x,
                "y": y,
                "angle": angle,
                "pin_nets": pin_nets,
                "in_bom": in_bom,
                "show_ref": show_ref,
                "block": block,
            }
        )

    # --- Mechanical: 4x M3 Mounting Holes (Locked to Board A) ---
    for href, hx, hy in array_if["holes"]:
        add_comp(href, "MountingHole_M3", "Mechanical:MountingHole", fp_mh, hx, hy, {}, in_bom=False, block="MECH")

    # --- Mezzanine Mating Sockets (Locked to Board A) ---
    add_comp(
        "J_MEZZ_HV",
        "MEZZ_HV_2x08",
        "Connector_Generic:Conn_02x08_Odd_Even",
        fp_sock2x8,
        hv_mate["x"],
        hv_mate["y"],
        hv_mate["pin_to_net"],
        angle=hv_mate["angle"],
        show_ref=True,
        block="MEZZ",
    )
    add_comp(
        "J_MEZZ_TOF",
        "MEZZ_TOF_1x06",
        "Connector_Generic:Conn_01x06",
        fp_sock1x6,
        tof_mate["x"],
        tof_mate["y"],
        tof_mate["pin_to_net"],
        angle=tof_mate["angle"],
        show_ref=True,
        block="MEZZ",
    )

    # --- ECO-1: 8x EE16 N87 Push-Pull HV Driver Channels (CH0..CH7) ---
    for ch in range(8):
        cx = 20.0 + ch * 20.0
        # Row A (Y=94.5 mm): local decoupling & gate resistors
        add_comp(f"C_DRV{ch}", "1uF_25V", "Device:C", fp_c0805, cx - 6.0, 94.5, {"1": "PWR_12V", "2": "GND"}, block="ECO1")
        add_comp(
            f"R_GA{ch}", "10R", "Device:R", fp_r0603, cx - 1.8, 94.5,
            {"1": f"DRV_A_{ch}", "2": f"GATE_A_{ch}"}, block="ECO1"
        )
        add_comp(
            f"R_GB{ch}", "10R", "Device:R", fp_r0603, cx + 1.8, 94.5,
            {"1": f"DRV_B_{ch}", "2": f"GATE_B_{ch}"}, block="ECO1"
        )
        add_comp(
            f"C_VBUS{ch}", "10uF_50V", "Device:C", fp_c1206, cx + 6.2, 94.5,
            {"1": "V_BUS_DYN", "2": "GND"}, block="ECO1"
        )

        # Row B (Y=100.5 mm): UCC27525 driver + Dual N-ch MOSFET side-by-side
        add_comp(
            f"U_DRV{ch}",
            "UCC27525",
            "PhonicAegis:SOIC8_IC",
            fp_soic8,
            cx - 4.8,
            100.5,
            {
                "1": "EN_GATE",
                "2": f"PWM_CH{ch}_A",
                "3": "GND",
                "4": f"PWM_CH{ch}_B",
                "5": f"DRV_B_{ch}",
                "6": "PWR_12V",
                "7": f"DRV_A_{ch}",
                "8": "EN_GATE",
            },
            show_ref=True,
            block="ECO1",
        )
        add_comp(
            f"Q_DRV{ch}",
            "SI4944DY",
            "PhonicAegis:SOIC8_IC",
            fp_soic8,
            cx + 4.8,
            100.5,
            {
                "1": "GND",
                "2": f"GATE_A_{ch}",
                "3": "GND",
                "4": f"GATE_B_{ch}",
                "5": f"PRI_B_{ch}",
                "6": f"PRI_B_{ch}",
                "7": f"PRI_A_{ch}",
                "8": f"PRI_A_{ch}",
            },
            show_ref=True,
            block="ECO1",
        )

        # Row C (Y=113.5 mm): EE16 N87 5+5 Push-Pull Transformer
        add_comp(
            f"T_CH{ch}",
            "EE16_N87_1to3",
            "PhonicAegis:EE16_5x2",
            fp_ee16,
            cx,
            113.5,
            {
                "1": f"PRI_A_{ch}",
                "2": "",
                "3": "V_BUS_DYN",
                "4": "",
                "5": f"PRI_B_{ch}",
                "6": f"SEC_HV_{ch}",
                "7": "",
                "8": "",
                "9": "",
                "10": "GND",
            },
            show_ref=True,
            block="ECO1",
        )

        # Row D (Y=129.0 mm): 470 uH series tuning inductor + dual-diode RCD primary clamp
        add_comp(
            f"L_SER{ch}",
            "470uH",
            "Device:L",
            fp_l_ser,
            cx - 3.6,
            129.0,
            {"1": f"SEC_HV_{ch}", "2": f"HV_40KHZ_CH{ch}"},
            show_ref=True,
            block="ECO1",
        )
        add_comp(
            f"D_RCD{ch}",
            "BAV70",
            "PhonicAegis:SOT23_3",
            fp_sot23,
            cx + 5.5,
            125.2,
            {"1": f"PRI_A_{ch}", "2": f"PRI_B_{ch}", "3": f"SNUB_{ch}"},
            block="ECO1",
        )
        add_comp(
            f"R_RCD{ch}",
            "2.2k_0.25W",
            "Device:R",
            fp_r1206,
            cx + 5.5,
            129.5,
            {"1": f"SNUB_{ch}", "2": "V_BUS_DYN"},
            block="ECO1",
        )
        add_comp(
            f"C_RCD{ch}",
            "10nF_100V",
            "Device:C",
            fp_c0805,
            cx + 5.5,
            133.2,
            {"1": f"SNUB_{ch}", "2": "V_BUS_DYN"},
            block="ECO1",
        )

    # --- ECO-2: 12 kHz Dynamic V_bus FPWM Buck + MCP4921 SPI DAC + Aux Rails ---
    add_comp("J_PWR_IN", "PWR_24V_IN", "Connector_Generic:Conn_01x02", fp_pwr2, 20.0, 22.0, {"1": "PWR_24V", "2": "GND"}, show_ref=True, block="ECO2")
    add_comp("C_IN_BUCK1", "10uF_50V", "Device:C", fp_c1210, 34.0, 18.0, {"1": "PWR_24V", "2": "GND"}, block="ECO2")
    add_comp("C_IN_BUCK2", "10uF_50V", "Device:C", fp_c1210, 34.0, 26.0, {"1": "PWR_24V", "2": "GND"}, block="ECO2")
    add_comp(
        "U_BUCK1",
        "LM5164_FPWM",
        "PhonicAegis:SOIC8_IC",
        fp_soic8,
        48.0,
        22.0,
        {
            "1": "BUCK_BOOT",
            "2": "PWR_24V",
            "3": "BUCK_EN",
            "4": "BUCK_RT",
            "5": "BUCK_FB",
            "6": "BUCK_COMP",
            "7": "GND",
            "8": "BUCK_SW",
        },
        show_ref=True,
        block="ECO2",
    )
    add_comp("C_BOOT1", "100nF_50V", "Device:C", fp_c0603, 44.0, 14.5, {"1": "BUCK_BOOT", "2": "BUCK_SW"}, block="ECO2")
    add_comp("R_BUCK_EN", "100k", "Device:R", fp_r0603, 49.0, 14.5, {"1": "PWR_24V", "2": "BUCK_EN"}, block="ECO2")
    add_comp("R_BUCK_RT", "100k", "Device:R", fp_r0603, 54.0, 14.5, {"1": "BUCK_RT", "2": "GND"}, block="ECO2")
    add_comp("L_BUCK1", "22uH_5A", "Device:L", fp_l_buck, 64.0, 22.0, {"1": "BUCK_SW", "2": "V_BUS_DYN"}, show_ref=True, block="ECO2")
    add_comp("C_OUT_BUCK1", "10uF_50V", "Device:C", fp_c1210, 77.0, 18.0, {"1": "V_BUS_DYN", "2": "GND"}, block="ECO2")
    add_comp("C_OUT_BUCK2", "10uF_50V", "Device:C", fp_c1210, 77.0, 26.0, {"1": "V_BUS_DYN", "2": "GND"}, block="ECO2")
    # Feedback + 12 kHz DAC Injection Network
    add_comp("R_FB_TOP", "100k_1%", "Device:R", fp_r0805, 44.0, 34.0, {"1": "V_BUS_DYN", "2": "BUCK_FB"}, block="ECO2")
    add_comp("R_FB_BOT", "10k_1%", "Device:R", fp_r0805, 52.0, 34.0, {"1": "BUCK_FB", "2": "GND"}, block="ECO2")
    add_comp("R_FB_DAC", "20k_1%", "Device:R", fp_r0805, 60.0, 34.0, {"1": "DAC_VOUT", "2": "BUCK_FB"}, block="ECO2")
    add_comp("R_COMP1", "10k", "Device:R", fp_r0603, 36.0, 34.0, {"1": "BUCK_COMP", "2": "BUCK_COMP_RC"}, block="ECO2")
    add_comp("C_COMP1", "2.2nF", "Device:C", fp_c0603, 36.0, 40.0, {"1": "BUCK_COMP_RC", "2": "GND"}, block="ECO2")
    # MCP4921 12-bit SPI DAC
    add_comp(
        "U_DAC1",
        "MCP4921",
        "PhonicAegis:SOIC8_IC",
        fp_soic8,
        64.0,
        48.0,
        {
            "1": "PWR_3V3",
            "2": "DAC_CS_N",
            "3": "SPI_SCK",
            "4": "SPI_MOSI",
            "5": "DAC_LDAC_N",
            "6": "PWR_3V3",
            "7": "GND",
            "8": "DAC_VOUT",
        },
        show_ref=True,
        block="ECO2",
    )
    add_comp("C_DAC1", "100nF", "Device:C", fp_c0805, 74.0, 48.0, {"1": "PWR_3V3", "2": "GND"}, block="ECO2")
    # Aux 12V Gate Driver & 3.3V Logic/ToF Regulators
    add_comp("U_REG12", "LM78M12", "PhonicAegis:REG_3P", fp_to252, 24.0, 56.0, {"1": "PWR_24V", "2": "GND", "3": "PWR_12V"}, show_ref=True, block="ECO2")
    add_comp("C_12V_OUT", "10uF_25V", "Device:C", fp_c1206, 24.0, 68.0, {"1": "PWR_12V", "2": "GND"}, block="ECO2")
    add_comp("U_REG3V3", "AMS1117-3.3", "PhonicAegis:REG_3P", fp_sot223, 46.0, 56.0, {"1": "GND", "2": "PWR_3V3", "3": "PWR_12V"}, show_ref=True, block="ECO2")
    add_comp("C_3V3_OUT", "10uF_10V", "Device:C", fp_c0805, 46.0, 68.0, {"1": "PWR_3V3", "2": "GND"}, block="ECO2")

    # --- ECO-3: STM32G474RET6 DSP + Hardware ToF VETO_INT Interlock ---
    mcu_pins: dict[str, str] = {str(i): "" for i in range(1, 65)}
    mcu_active = {
        "1": "PWR_3V3", "19": "PWR_3V3", "32": "PWR_3V3", "48": "PWR_3V3", "64": "PWR_3V3",
        "18": "GND", "31": "GND", "47": "GND", "63": "GND",
        "5": "OSC_IN", "6": "OSC_OUT", "7": "MCU_NRST",
        "46": "SWDIO", "49": "SWCLK",
        "21": "SPI_SCK", "23": "SPI_MOSI", "20": "DAC_CS_N", "24": "DAC_LDAC_N",
        "58": "I2C_SCL", "59": "I2C_SDA", "55": "TOF_XSHUT", "56": "TOF_INT",
        "57": "MCU_EN_HV",
        "26": "PWM_CH0_A", "27": "PWM_CH0_B",
        "28": "PWM_CH1_A", "29": "PWM_CH1_B",
        "33": "PWM_CH2_A", "34": "PWM_CH2_B",
        "35": "PWM_CH3_A", "36": "PWM_CH3_B",
        "37": "PWM_CH4_A", "38": "PWM_CH4_B",
        "39": "PWM_CH5_A", "40": "PWM_CH5_B",
        "41": "PWM_CH6_A", "42": "PWM_CH6_B",
        "43": "PWM_CH7_A", "44": "PWM_CH7_B",
    }
    mcu_pins.update(mcu_active)
    add_comp("U_MCU1", "STM32G474RET6", "PhonicAegis:MCU_64", fp_lqfp64, 112.0, 40.0, mcu_pins, show_ref=True, block="ECO3")
    add_comp("C_MCU1", "100nF", "Device:C", fp_c0603, 100.5, 33.0, {"1": "PWR_3V3", "2": "GND"}, block="ECO3")
    add_comp("C_MCU2", "100nF", "Device:C", fp_c0603, 123.5, 33.0, {"1": "PWR_3V3", "2": "GND"}, block="ECO3")
    add_comp("C_MCU3", "100nF", "Device:C", fp_c0603, 100.5, 47.0, {"1": "PWR_3V3", "2": "GND"}, block="ECO3")
    add_comp("C_MCU4", "100nF", "Device:C", fp_c0603, 123.5, 47.0, {"1": "PWR_3V3", "2": "GND"}, block="ECO3")
    add_comp("Y_MCU1", "16MHz", "PhonicAegis:XTAL_4", fp_xtal, 112.0, 22.0, {"1": "OSC_IN", "2": "GND", "3": "OSC_OUT", "4": "GND"}, show_ref=True, block="ECO3")
    add_comp("C_OSC1", "18pF", "Device:C", fp_c0603, 105.0, 22.0, {"1": "OSC_IN", "2": "GND"}, block="ECO3")
    add_comp("C_OSC2", "18pF", "Device:C", fp_c0603, 119.0, 22.0, {"1": "OSC_OUT", "2": "GND"}, block="ECO3")
    add_comp(
        "J_SWD",
        "SWD_1x05",
        "Connector_Generic:Conn_01x05",
        fp_hdr1x5,
        94.0,
        16.0,
        {"1": "PWR_3V3", "2": "SWCLK", "3": "GND", "4": "SWDIO", "5": "MCU_NRST"},
        show_ref=True,
        block="ECO3",
    )
    # Hardware ToF VETO_INT Interlock Gate (EN_GATE = TOF_INT & MCU_EN_HV)
    add_comp(
        "U_VETO1",
        "SN74LVC1G08",
        "PhonicAegis:SOT23_5",
        fp_sot23_5,
        148.0,
        44.0,
        {"1": "TOF_INT", "2": "MCU_EN_HV", "3": "GND", "4": "EN_GATE", "5": "PWR_3V3"},
        show_ref=True,
        block="ECO3",
    )
    add_comp("C_VETO1", "100nF", "Device:C", fp_c0603, 156.0, 44.0, {"1": "PWR_3V3", "2": "GND"}, block="ECO3")
    add_comp("R_EN_PD", "10k", "Device:R", fp_r0603, 142.0, 54.0, {"1": "MCU_EN_HV", "2": "GND"}, block="ECO3")
    add_comp("R_GATE_PD", "10k", "Device:R", fp_r0603, 150.0, 54.0, {"1": "EN_GATE", "2": "GND"}, block="ECO3")
    add_comp("R_TOF_INT_PU", "10k", "Device:R", fp_r0603, 158.0, 54.0, {"1": "PWR_3V3", "2": "TOF_INT"}, block="ECO3")
    add_comp("R_I2C_SDA_PU", "4.7k", "Device:R", fp_r0603, 142.0, 32.0, {"1": "PWR_3V3", "2": "I2C_SDA"}, block="ECO3")
    add_comp("R_I2C_SCL_PU", "4.7k", "Device:R", fp_r0603, 150.0, 32.0, {"1": "PWR_3V3", "2": "I2C_SCL"}, block="ECO3")
    add_comp("R_XSHUT_PU", "10k", "Device:R", fp_r0603, 158.0, 32.0, {"1": "PWR_3V3", "2": "TOF_XSHUT"}, block="ECO3")
    add_comp("R_VETO_LED", "1k", "Device:R", fp_r0603, 152.0, 22.0, {"1": "EN_GATE", "2": "VETO_LED_A"}, block="ECO3")
    add_comp("D_VETO_LED", "LED_GRN", "Device:LED", fp_led0805, 160.0, 22.0, {"1": "GND", "2": "VETO_LED_A"}, block="ECO3")

    return comps, {"hv_mate": hv_mate, "tof_mate": tof_mate}


# ---------------------------------------------------------------------------
# 2. KiCad 9.0 Schematic Generator (0 ERC Errors, 100% Parity)
# ---------------------------------------------------------------------------
def build_generic_box_symbol(lib_id: str, ref_prefix: str, left_pins: list[str], right_pins: list[str]) -> tuple[str, dict[str, tuple[float, float, int]]]:
    """Build a clean KiCad 9.0 passive box symbol and return (sexp, {pin_num: (px, py, angle)})."""
    n_rows = max(len(left_pins), len(right_pins), 1)
    half_h = ((n_rows - 1) * 2.54) / 2.0
    box_w = 7.62 if (left_pins and right_pins) else 3.81
    pin_pos: dict[str, tuple[float, float, int]] = {}
    pin_lines: list[str] = []

    for idx, pnum in enumerate(left_pins):
        py = round(half_h - idx * 2.54, 2)
        px = round(-box_w - 2.54, 2)
        pin_pos[pnum] = (px, py, 0)
        pin_lines.append(
            f'        (pin passive line (at {px:.2f} {py:.2f} 0) (length 2.54) '
            f'(name "P{pnum}" (effects (font (size 1.0 1.0)))) '
            f'(number "{pnum}" (effects (font (size 1.0 1.0)))))'
        )
    for idx, pnum in enumerate(right_pins):
        py = round(half_h - idx * 2.54, 2)
        px = round(box_w + 2.54, 2)
        pin_pos[pnum] = (px, py, 180)
        pin_lines.append(
            f'        (pin passive line (at {px:.2f} {py:.2f} 180) (length 2.54) '
            f'(name "P{pnum}" (effects (font (size 1.0 1.0)))) '
            f'(number "{pnum}" (effects (font (size 1.0 1.0)))))'
        )

    short_name = lib_id.split(":", 1)[1]
    top_y = round(half_h + 2.54, 2)
    bot_y = round(-half_h - 2.54, 2)
    sexp = "\n".join(
        [
            f'    (symbol "{lib_id}"',
            "      (exclude_from_sim no) (in_bom yes) (on_board yes)",
            f'      (property "Reference" "{ref_prefix}" (at 0 {top_y + 1.27:.2f} 0) (effects (font (size 1.27 1.27))))',
            f'      (property "Value" "{short_name}" (at 0 {bot_y - 1.27:.2f} 0) (effects (font (size 1.27 1.27))))',
            '      (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            '      (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            f'      (symbol "{short_name}_0_1"',
            f"        (rectangle (start {-box_w:.2f} {top_y:.2f}) (end {box_w:.2f} {bot_y:.2f}) (stroke (width 0.254) (type default)) (fill (type background)))",
            "      )",
            f'      (symbol "{short_name}_1_1"',
            *pin_lines,
            "      )",
            "    )",
        ]
    )
    return sexp, pin_pos


def write_main_schematic(sch_path: Path, comps: list[dict[str, Any]]) -> dict[str, str]:
    root_uuid = str(uuid.uuid4())
    sym_defs_spec: dict[str, tuple[str, list[str], list[str]]] = {
        "Mechanical:MountingHole": ("H", [], []),
        "Device:R": ("R", ["1"], ["2"]),
        "Device:C": ("C", ["1"], ["2"]),
        "Device:L": ("L", ["1"], ["2"]),
        "Device:LED": ("D", ["1"], ["2"]),
        "Connector_Generic:Conn_01x02": ("J", [], ["1", "2"]),
        "Connector_Generic:Conn_01x05": ("J", [], [str(i) for i in range(1, 6)]),
        "Connector_Generic:Conn_01x06": ("J", [], [str(i) for i in range(1, 7)]),
        "Connector_Generic:Conn_02x08_Odd_Even": ("J", [str(2 * i + 1) for i in range(8)], [str(2 * i + 2) for i in range(8)]),
        "PhonicAegis:SOIC8_IC": ("U", ["1", "2", "3", "4"], ["8", "7", "6", "5"]),
        "PhonicAegis:SOT23_3": ("D", ["1", "2"], ["3"]),
        "PhonicAegis:SOT23_5": ("U", ["1", "2", "3"], ["5", "4"]),
        "PhonicAegis:REG_3P": ("U", ["1", "2"], ["3"]),
        "PhonicAegis:XTAL_4": ("Y", ["1", "2"], ["3", "4"]),
        "PhonicAegis:EE16_5x2": ("T", ["1", "2", "3", "4", "5"], ["6", "7", "8", "9", "10"]),
        "PhonicAegis:MCU_64": ("U", [str(i) for i in range(1, 33)], [str(i) for i in range(33, 65)]),
    }

    lib_blocks: list[str] = []
    sym_pin_maps: dict[str, dict[str, tuple[float, float, int]]] = {}
    for lib_id, (pfx, lp, rp) in sym_defs_spec.items():
        sexp, pmap = build_generic_box_symbol(lib_id, pfx, lp, rp)
        lib_blocks.append(sexp)
        sym_pin_maps[lib_id] = pmap

    sym_uuids: dict[str, str] = {}
    items: list[str] = []

    def add_wire(x1: float, y1: float, x2: float, y2: float) -> None:
        items.append(
            f'  (wire (pts (xy {x1:.2f} {y1:.2f}) (xy {x2:.2f} {y2:.2f})) '
            f'(stroke (width 0) (type default)) (uuid "{uuid.uuid4()}"))'
        )

    def add_glabel(name: str, x: float, y: float, angle: int) -> None:
        just = "right" if angle == 180 else "left"
        items.append(
            f'  (global_label "{name}" (shape passive) (at {x:.2f} {y:.2f} {angle}) (fields_autoplaced yes) '
            f'(effects (font (size 1.0 1.0)) (justify {just})) (uuid "{uuid.uuid4()}"))'
        )

    def add_nc(x: float, y: float) -> None:
        items.append(f'  (no_connect (at {x:.2f} {y:.2f}) (uuid "{uuid.uuid4()}"))')

    # Clean A2 schematic grid layout grouped by functional block
    block_cursors = {
        "MEZZ": [45.72, 35.56, 0],
        "ECO2": [147.32, 35.56, 0],
        "ECO3": [330.20, 35.56, 0],
        "ECO1": [45.72, 165.10, 0],
        "MECH": [45.72, 114.30, 0],
    }

    for comp in comps:
        blk = comp["block"] or "ECO2"
        if comp["ref"] == "U_MCU1":
            sx, sy = 457.20, 88.90
        elif blk == "ECO1":
            ch_m = re.search(r"(\d+)$", comp["ref"])
            ch = int(ch_m.group(1)) if ch_m else 0
            role_row = {
                "C_DRV": 0, "R_GA": 1, "R_GB": 2, "C_VBUS": 3,
                "U_DRV": 4, "Q_DRV": 5, "T_CH": 6, "L_SER": 7,
                "D_RCD": 8, "R_RCD": 9, "C_RCD": 10,
            }
            pfx = re.sub(r"\d+$", "", comp["ref"])
            row = role_row.get(pfx, 0)
            sx = round(45.72 + ch * 63.50, 2)
            sy = round(165.10 + row * 22.86, 2)
        else:
            bx, by, idx = block_cursors[blk]
            cols = 3 if blk in ("ECO2", "ECO3") else 2
            sx = round(bx + (idx % cols) * 58.42, 2)
            sy = round(by + (idx // cols) * 25.40, 2)
            block_cursors[blk][2] = idx + 1

        su = str(uuid.uuid4())
        sym_uuids[comp["ref"]] = su
        pmap = sym_pin_maps[comp["sym"]]
        pin_lines = [f'    (pin "{pnum}" (uuid "{uuid.uuid4()}"))' for pnum in pmap]
        bom_flag = "yes" if comp["in_bom"] else "no"
        items.append(
            "\n".join(
                [
                    f'  (symbol (lib_id "{comp["sym"]}") (at {sx:.2f} {sy:.2f} 0) (unit 1)',
                    f"    (exclude_from_sim no) (in_bom {bom_flag}) (on_board yes) (dnp no)",
                    f'    (uuid "{su}")',
                    f'    (property "Reference" "{comp["ref"]}" (at {sx:.2f} {sy - 5.08:.2f} 0) (effects (font (size 1.27 1.27))))',
                    f'    (property "Value" "{comp["val"]}" (at {sx:.2f} {sy + 5.08:.2f} 0) (effects (font (size 1.0 1.0))))',
                    f'    (property "Footprint" "{comp["fp_id"]}" (at {sx:.2f} {sy:.2f} 0) (effects (font (size 1.0 1.0)) (hide yes)))',
                    f'    (property "Datasheet" "" (at {sx:.2f} {sy:.2f} 0) (effects (font (size 1.0 1.0)) (hide yes)))',
                    *pin_lines,
                    "    (instances",
                    f'      (project "{PROJECT_NAME}"',
                    f'        (path "/{root_uuid}" (reference "{comp["ref"]}") (unit 1))',
                    "      )",
                    "    )",
                    "  )",
                ]
            )
        )

        # Wire every pin tip to a global_label or explicit no_connect
        for pnum, (px, py, pangle) in pmap.items():
            tip_x = round(sx + px, 2)
            tip_y = round(sy - py, 2)
            net_nm = comp["pin_nets"].get(pnum, "")
            if net_nm:
                dx = -5.08 if pangle == 0 else 5.08
                lbl_angle = 180 if pangle == 0 else 0
                add_wire(tip_x, tip_y, round(tip_x + dx, 2), tip_y)
                add_glabel(net_nm, round(tip_x + dx, 2), tip_y, lbl_angle)
            else:
                add_nc(tip_x, tip_y)

    sch_text = "\n".join(
        [
            "(kicad_sch",
            "  (version 20250114)",
            '  (generator "eeschema")',
            '  (generator_version "9.0")',
            f'  (uuid "{root_uuid}")',
            '  (paper "A1")',
            "  (title_block",
            '    (title "Phonic Aegis Rev 5.0 - Rear Motherboard (ECO-1/2/3, 4-Layer)")',
            '    (rev "5.0")',
            "  )",
            "  (lib_symbols",
            *lib_blocks,
            "  )",
            *items,
            '  (sheet_instances (path "/" (page "1")))',
            ")",
        ]
    )
    sch_path.write_text(sch_text + "\n", encoding="utf-8")
    return sym_uuids


# ---------------------------------------------------------------------------
# 3. 4-Layer KiCad 9.0 PCB Scaffold Builder via pcbnew
# ---------------------------------------------------------------------------
def build_main_pcb(
    pcb_path: Path,
    seed_headers: list[str],
    comps: list[dict[str, Any]],
    sym_uuids: dict[str, str],
) -> None:
    # Collect clean sorted net list
    net_names = {"", "GND"}
    for c in comps:
        for nm in c["pin_nets"].values():
            if nm:
                net_names.add(nm)
    ordered_nets = ["", "GND", *sorted(n for n in net_names if n not in ("", "GND"))]
    net_lines = [f'\t(net {idx} "{nm}")' for idx, nm in enumerate(ordered_nets)]

    seed_text = "\n".join(["(kicad_pcb", *seed_headers, *net_lines, ")"]) + "\n"
    pcb_path.parent.mkdir(parents=True, exist_ok=True)
    pcb_path.write_text(seed_text, encoding="utf-8")

    board = pcbnew.LoadBoard(str(pcb_path))

    # Upgrade board natively to 4-layer KiCad 9.0 copper stackup (F.Cu / In1.Cu / In2.Cu / B.Cu)
    if hasattr(board, "SetCopperLayerCount"):
        board.SetCopperLayerCount(4)
    else:
        board.GetDesignSettings().SetCopperLayerCount(4)
    if hasattr(board, "SetLayerName"):
        board.SetLayerName(pcbnew.In1_Cu, "In1.Cu")
        board.SetLayerName(pcbnew.In2_Cu, "In2.Cu")

    # Draw 180.0 x 155.0 mm Edge.Cuts outline (identical to Front Array)
    for x1, y1, x2, y2 in [
        (0.0, 0.0, BOARD_W_MM, 0.0),
        (BOARD_W_MM, 0.0, BOARD_W_MM, BOARD_H_MM),
        (BOARD_W_MM, BOARD_H_MM, 0.0, BOARD_H_MM),
        (0.0, BOARD_H_MM, 0.0, 0.0),
    ]:
        sh = pcbnew.PCB_SHAPE(board)
        sh.SetShape(pcbnew.SHAPE_T_SEGMENT)
        sh.SetLayer(pcbnew.Edge_Cuts)
        sh.SetStart(v2mm(x1, y1))
        sh.SetEnd(v2mm(x2, y2))
        sh.SetWidth(int(pcbnew.FromMM(0.15)))
        board.Add(sh)

    # Place all footprints and bind pad nets
    for comp in comps:
        fp = pcbnew.FootprintLoad(str(comp["fp_dir"]), comp["fp_name"])
        if fp is None:
            raise RuntimeError(f"Failed to load footprint {comp['fp_id']}")
        board.Add(fp)
        fp.SetFPID(pcbnew.LIB_ID(comp["fp_lib"], comp["fp_name"]))
        fp.SetReference(comp["ref"])
        fp.SetValue(comp["val"])
        fp.SetPosition(v2mm(comp["x"], comp["y"]))
        fp.SetOrientationDegrees(comp["angle"])
        try:
            fp.SetPath(pcbnew.KIID_PATH("/" + sym_uuids[comp["ref"]]))
        except Exception:
            pass
        fp.Reference().SetVisible(bool(comp["show_ref"]))
        fp.Value().SetVisible(False)
        for pad in fp.Pads():
            net_nm = comp["pin_nets"].get(pad.GetNumber(), "")
            if net_nm:
                net_obj = board.FindNet(net_nm)
                if net_obj is None:
                    raise RuntimeError(f"Net not found on board: {net_nm}")
                pad.SetNet(net_obj)

    # Solid In1.Cu (L2) GND Reference Plane
    gnd_net = board.FindNet("GND")
    zone = pcbnew.ZONE(board)
    zone.SetLayer(pcbnew.In1_Cu)
    zone.SetNet(gnd_net)
    zone.SetLocalClearance(int(pcbnew.FromMM(0.35)))
    zone.SetThermalReliefGap(int(pcbnew.FromMM(0.35)))
    zone.SetThermalReliefSpokeWidth(int(pcbnew.FromMM(0.35)))
    zone.SetMinThickness(int(pcbnew.FromMM(0.25)))
    if hasattr(pcbnew, "ISLAND_REMOVAL_MODE_ALWAYS"):
        zone.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
    outline = zone.Outline()
    outline.NewOutline()
    for zx, zy in [(1.0, 1.0), (BOARD_W_MM - 1.0, 1.0), (BOARD_W_MM - 1.0, BOARD_H_MM - 1.0), (1.0, BOARD_H_MM - 1.0)]:
        outline.Append(int(pcbnew.FromMM(zx)), int(pcbnew.FromMM(zy)))
    board.Add(zone)

    filler = pcbnew.ZONE_FILLER(board)
    filler.Fill(board.Zones())

    pcbnew.SaveBoard(str(pcb_path), board)


def verify_cross_board_mating(array_pcb: Path, main_pcb: Path) -> tuple[bool, str]:
    """Independently reload both boards and verify pin-for-pin X/Y & net mating."""
    ba = pcbnew.LoadBoard(str(array_pcb))
    bm = pcbnew.LoadBoard(str(main_pcb))
    max_err = 0.0
    checked = 0

    for ref in ("J_MEZZ_HV", "J_MEZZ_TOF"):
        fa = next((f for f in ba.GetFootprints() if f.GetReference() == ref), None)
        fm = next((f for f in bm.GetFootprints() if f.GetReference() == ref), None)
        if fa is None or fm is None:
            return False, f"Missing {ref} on one of the boards"
        b_pads = [(pad_xy_mm(p), p.GetNetname()) for p in fm.Pads()]
        for pa in fa.Pads():
            ax, ay = pad_xy_mm(pa)
            anet = pa.GetNetname()
            best = min(b_pads, key=lambda item: math.hypot(item[0][0] - ax, item[0][1] - ay))
            d = math.hypot(best[0][0] - ax, best[0][1] - ay)
            max_err = max(max_err, d)
            if d > 0.02 or best[1] != anet:
                return False, f"{ref} pin {pa.GetNumber()} mismatch: d={d:.3f}mm ({anet} vs {best[1]})"
            checked += 1

    return True, f"PASS ({checked}/22 mezzanine pins aligned, max delta = {max_err:.4f} mm)"


def run_cli_checks(kcli: str | None, sch_path: Path, pcb_path: Path) -> int:
    if not kcli:
        print("KiCad CLI Checks  : skipped (kicad-cli not found)")
        return 0

    with tempfile.TemporaryDirectory() as td_str:
        td = Path(td_str)
        erc_json = td / "erc.json"
        drc_json = td / "drc.json"

        subprocess.run(
            [kcli, "sch", "erc", "--format", "json", "--severity-all", "-o", str(erc_json), str(sch_path)],
            capture_output=True,
            text=True,
        )
        erc_errs = erc_warns = -1
        erc_err_types: dict[str, int] = {}
        if erc_json.exists():
            ed = json.loads(erc_json.read_text(encoding="utf-8"))
            vlist = list(ed.get("violations", []))
            for sh in ed.get("sheets", []):
                vlist.extend(sh.get("violations", []))
            errs = [v for v in vlist if v.get("severity") == "error"]
            warns = [v for v in vlist if v.get("severity") == "warning"]
            erc_errs, erc_warns = len(errs), len(warns)
            erc_err_types = dict(Counter(v.get("type") for v in errs))

        subprocess.run(
            [
                kcli, "pcb", "drc",
                "--schematic-parity",
                "--format", "json", "--severity-all",
                "-o", str(drc_json), str(pcb_path),
            ],
            capture_output=True,
            text=True,
        )
        drc_errs = drc_warns = drc_unconn = drc_parity = -1
        drc_err_types: dict[str, int] = {}
        drc_warn_types: dict[str, int] = {}
        if drc_json.exists():
            dd = json.loads(drc_json.read_text(encoding="utf-8"))
            vlist = dd.get("violations", [])
            errs = [v for v in vlist if v.get("severity") == "error"]
            warns = [v for v in vlist if v.get("severity") == "warning"]
            drc_errs, drc_warns = len(errs), len(warns)
            drc_unconn = len(dd.get("unconnected_items", []))
            drc_parity = sum(
                1 for x in dd.get("schematic_parity", []) if str(x.get("severity", "error")).lower() == "error"
            )
            drc_err_types = dict(Counter(v.get("type") for v in errs))
            drc_warn_types = dict(Counter(v.get("type") for v in warns))

        print(f"KiCad 9.0 ERC     : errors={erc_errs}, warnings={erc_warns}" + (f" {erc_err_types}" if erc_err_types else ""))
        print(
            f"KiCad 9.0 DRC     : errors={drc_errs}, warnings={drc_warns}, "
            f"unconnected={drc_unconn} (unrouted scaffold), parity_errors={drc_parity}"
        )
        if drc_err_types:
            print(f"  DRC Error Types : {drc_err_types}")
        if drc_warn_types:
            print(f"  DRC Warn Types  : {drc_warn_types}")

        clean = (erc_errs == 0) and (drc_errs == 0) and (drc_parity == 0)
        print(f"MAIN SCAFFOLD     : {'PASS (READY FOR ROUTING)' if clean else 'REVIEW NEEDED'}")
        return 0 if clean else 1


def main() -> int:
    std_fp_dir, kcli = find_kicad_dirs()
    MAIN_DIR.mkdir(parents=True, exist_ok=True)
    ensure_lib_tables(MAIN_DIR)
    ee16_path = ensure_ee16_footprint()

    # Clone project file from Front Array so KiCad 9.0 opens Board B cleanly
    src_pro = ARRAY_PCB.with_suffix(".kicad_pro")
    dst_pro = MAIN_DIR / f"{PROJECT_NAME}.kicad_pro"
    if src_pro.exists() and not dst_pro.exists():
        shutil.copy2(src_pro, dst_pro)

    array_if = read_array_interface(ARRAY_PCB)
    comps, mate_meta = build_design_spec(std_fp_dir, array_if)
    seed_headers = extract_seed_header(ARRAY_PCB)

    sch_path = MAIN_DIR / f"{PROJECT_NAME}.kicad_sch"
    pcb_path = MAIN_DIR / f"{PROJECT_NAME}.kicad_pcb"

    sym_uuids = write_main_schematic(sch_path, comps)
    build_main_pcb(pcb_path, seed_headers, comps, sym_uuids)
    mate_ok, mate_msg = verify_cross_board_mating(ARRAY_PCB, pcb_path)

    # Confirm 4-layer count on saved file
    reloaded = pcbnew.LoadBoard(str(pcb_path))
    n_layers = reloaded.GetCopperLayerCount()

    counts = Counter(c["block"] for c in comps)
    print("=== PHONIC AEGIS REV 5.0 -- REAR MOTHERBOARD SCAFFOLD (OPTION B) ===")
    print(f"Schematic         : {sch_path.relative_to(ROOT)}")
    print(f"4-Layer PCB       : {pcb_path.relative_to(ROOT)} ({n_layers} copper layers, In1.Cu GND filled)")
    print(f"Custom Footprint  : {ee16_path.relative_to(ROOT)}")
    print(
        f"Footprints Placed : {len(comps)} total "
        f"(ECO1={counts['ECO1']}, ECO2={counts['ECO2']}, ECO3={counts['ECO3']}, MEZZ={counts['MEZZ']}, MECH={counts['MECH']})"
    )
    print(
        f"J_MEZZ_HV Mating  : F.Cu @( {mate_meta['hv_mate']['x']:.2f}, {mate_meta['hv_mate']['y']:.2f} ) "
        f"rot={mate_meta['hv_mate']['angle']:.0f} deg"
    )
    print(
        f"J_MEZZ_TOF Mating : F.Cu @( {mate_meta['tof_mate']['x']:.2f}, {mate_meta['tof_mate']['y']:.2f} ) "
        f"rot={mate_meta['tof_mate']['angle']:.0f} deg"
    )
    print(f"Cross-Board Mate  : {mate_msg}")
    if not mate_ok:
        return 1
    return run_cli_checks(kcli, sch_path, pcb_path)


if __name__ == "__main__":
    sys.exit(main())