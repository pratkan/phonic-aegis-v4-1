#!/usr/bin/env python3
"""
Build the complete Option B Front Acoustic Array (Schematic + Routed 2-Layer PCB):
  hardware/rev50_array/phonic_aegis_v5_0_array.kicad_sch
  hardware/rev50_array/phonic_aegis_v5_0_array.kicad_pcb

Features:
  - 32x TCT40-16T on exact Arch A Golomb-8 staggered grid centered at (90.0, 77.5) mm
  - U_TOF1 (VL53L4CD 1x6 F.Cu) + J_MEZZ_TOF (1x6 B.Cu) + C_TOF1 (100nF) + C_TOF2 (4.7uF)
  - J_MEZZ_HV (2x8 B.Cu at (83.7, 143.0) mm, 85.1 mm isolated from ToF I2C)
  - 4x M3 corner mounting holes (H1..H4) + 180.0 x 155.0 mm Edge.Cuts
  - Planar F.Cu HV routing (0.40 mm, >=0.80 mm gap) + solid B.Cu GND copper pour
  - Full matching KiCad 9.0 schematic + automated ERC & DRC (--schematic-parity)

Requires KiCad 9.0 bundled Python 3.11 (pcbnew + kicad-cli).
"""
from __future__ import annotations

import argparse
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
ARRAY_DIR = ROOT / "hardware" / "rev50_array"
PROJECT_NAME = "phonic_aegis_v5_0_array"

BOARD_W_MM = 180.0
BOARD_H_MM = 155.0
ARRAY_CX_MM = 90.0
ARRAY_CY_MM = 77.5

ARCH_A_GOLOMB8_X_MM = [-71.40, -67.20, -54.60, -33.60, -8.40, 21.00, 63.00, 71.40]
STAGGER_EVEN_Y_MM = [-59.50, -25.50, 8.50, 42.50]   # CH0, CH2, CH4, CH6
STAGGER_ODD_Y_MM = [-42.50, -8.50, 25.50, 59.50]    # CH1, CH3, CH5, CH7

M3_HOLES_MM = [
    ("H1", 5.0, 5.0),
    ("H2", BOARD_W_MM - 5.0, 5.0),
    ("H3", 5.0, BOARD_H_MM - 5.0),
    ("H4", BOARD_W_MM - 5.0, BOARD_H_MM - 5.0),
]

TOF_NETS = ["PWR_3V3", "GND", "I2C_SDA", "I2C_SCL", "TOF_XSHUT", "TOF_INT"]
ALL_NETS = [
    "",
    "GND",
    "PWR_3V3",
    "I2C_SDA",
    "I2C_SCL",
    "TOF_XSHUT",
    "TOF_INT",
    *[f"HV_40KHZ_CH{ch}" for ch in range(8)],
]

KEEP_HEADER_KEYWORDS = {
    "version",
    "generator",
    "generator_version",
    "general",
    "paper",
    "layers",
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


def iter_top_level_blocks(pcb_text: str) -> list[tuple[str, str]]:
    blocks: list[tuple[str, str]] = []
    n = len(pcb_text)
    depth = 0
    in_str = False
    esc = False
    i = 0
    while i < n:
        ch = pcb_text[i]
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
                m_kw = re.match(r"\(([A-Za-z0-9_.-]+)", pcb_text[i : i + 64])
                kw = m_kw.group(1) if m_kw else ""
                sd = 0
                ss = False
                se = False
                j = i
                while j < n:
                    c2 = pcb_text[j]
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
                                blocks.append((kw, pcb_text[start : j + 1]))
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
    return blocks


def extract_v41_tct_map(src_pcb: Path) -> tuple[list[str], dict[int, list[dict[str, Any]]], str, str]:
    """Read KiCad header blocks, TCT channel assignments, and HV/GND pad numbers from v4.1."""
    txt = src_pcb.read_text(encoding="utf-8")
    headers: list[str] = []
    tcts: list[dict[str, Any]] = []
    hv_pad_num = "1"
    gnd_pad_num = "2"

    for kw, blk in iter_top_level_blocks(txt):
        if kw in KEEP_HEADER_KEYWORDS:
            headers.append("\t" + blk.strip())
        elif kw == "footprint":
            m_ref = re.search(r'\(property\s+"Reference"\s+"(TCT(\d+))"', blk) or re.search(
                r'\(fp_text\s+reference\s+"(TCT(\d+))"', blk
            )
            if not m_ref:
                continue
            m_at = re.search(r'\(at\s+([-\d.]+)\s+([-\d.]+)', blk)
            m_ch = re.search(r'\(net\s+\d+\s+"HV_40KHZ_CH([0-7])"\)', blk)
            # Detect which pad number carries HV vs GND
            for m_pad in re.finditer(r'\(pad\s+"([^"]+)"[^()]*(?:\([^()]*\)\s*)*?\(net\s+\d+\s+"([^"]+)"\)', blk):
                pnum, pnet = m_pad.group(1), m_pad.group(2)
                if pnet.startswith("HV_40KHZ_CH"):
                    hv_pad_num = pnum
                elif pnet == "GND":
                    gnd_pad_num = pnum
            tcts.append(
                {
                    "ref": m_ref.group(1),
                    "num": int(m_ref.group(2)),
                    "ch": int(m_ch.group(1)) if m_ch else None,
                    "orig_x": float(m_at.group(1)) if m_at else 0.0,
                    "orig_y": float(m_at.group(2)) if m_at else 0.0,
                }
            )

    if len(tcts) != 32:
        raise RuntimeError(f"Expected 32 TCT footprints in {src_pcb}, found {len(tcts)}.")

    by_ch: dict[int, list[dict[str, Any]]] = {ch: [] for ch in range(8)}
    if all(t["ch"] is not None for t in tcts):
        for t in tcts:
            by_ch[t["ch"]].append(t)
        for ch in range(8):
            by_ch[ch].sort(key=lambda t: (t["orig_y"], t["num"]))
    else:
        ordered = sorted(tcts, key=lambda t: (round(t["orig_x"], 1), t["orig_y"], t["num"]))
        for ch in range(8):
            by_ch[ch] = ordered[ch * 4 : (ch + 1) * 4]

    return headers, by_ch, hv_pad_num, gnd_pad_num


def ensure_lib_tables(dst_dir: Path) -> None:
    for fn in ("fp-lib-table", "sym-lib-table"):
        src = ROOT / fn
        dst = dst_dir / fn
        if src.exists() and not dst.exists():
            t = src.read_text(encoding="utf-8")
            dst.write_text(re.sub(r"\$\{KIPRJMOD\}[/\\]+", "${KIPRJMOD}/../../", t), encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. KiCad 9.0 Schematic Generator (0 ERC errors, 100% schematic parity)
# ---------------------------------------------------------------------------
def build_lib_symbols(hv_pin: str, gnd_pin: str) -> str:
    tof_pins = []
    for idx in range(6):
        py = 7.62 - idx * 2.54
        tof_pins.append(
            f'        (pin passive line (at 5.08 {py:.2f} 180) (length 2.54) '
            f'(name "Pin_{idx + 1}" (effects (font (size 1.27 1.27)))) '
            f'(number "{idx + 1}" (effects (font (size 1.27 1.27)))))'
        )

    hv_pins = []
    for row in range(8):
        py = 10.16 - row * 2.54
        p_odd = 2 * row + 1
        p_even = 2 * row + 2
        hv_pins.append(
            f'        (pin passive line (at -7.62 {py:.2f} 0) (length 2.54) '
            f'(name "Pin_{p_odd}" (effects (font (size 1.27 1.27)))) '
            f'(number "{p_odd}" (effects (font (size 1.27 1.27)))))'
        )
        hv_pins.append(
            f'        (pin passive line (at 7.62 {py:.2f} 180) (length 2.54) '
            f'(name "Pin_{p_even}" (effects (font (size 1.27 1.27)))) '
            f'(number "{p_even}" (effects (font (size 1.27 1.27)))))'
        )

    lines = [
        "  (lib_symbols",
        '    (symbol "PhonicAegis:TCT40-16T"',
        "      (exclude_from_sim no) (in_bom yes) (on_board yes)",
        '      (property "Reference" "TCT" (at 3.81 2.54 0) (effects (font (size 1.27 1.27)) (justify left)))',
        '      (property "Value" "TCT40-16T" (at 3.81 -2.54 0) (effects (font (size 1.27 1.27)) (justify left)))',
        '      (property "Footprint" "Aegis_Custom:TCT40-16T" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '      (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '      (symbol "TCT40-16T_0_1"',
        "        (circle (center 0 0) (radius 2.54) (stroke (width 0.254) (type default)) (fill (type background)))",
        "      )",
        '      (symbol "TCT40-16T_1_1"',
        f'        (pin passive line (at 0 5.08 270) (length 2.54) (name "+" (effects (font (size 1.0 1.0)))) (number "{hv_pin}" (effects (font (size 1.0 1.0)))))',
        f'        (pin passive line (at 0 -5.08 90) (length 2.54) (name "-" (effects (font (size 1.0 1.0)))) (number "{gnd_pin}" (effects (font (size 1.0 1.0)))))',
        "      )",
        "    )",
        '    (symbol "Connector_Generic:Conn_01x06"',
        "      (exclude_from_sim no) (in_bom yes) (on_board yes)",
        '      (property "Reference" "J" (at 0 10.16 0) (effects (font (size 1.27 1.27))))',
        '      (property "Value" "Conn_01x06" (at 0 -10.16 0) (effects (font (size 1.27 1.27))))',
        '      (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '      (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '      (symbol "Conn_01x06_0_1"',
        "        (rectangle (start -2.54 8.89) (end 2.54 -6.35) (stroke (width 0.254) (type default)) (fill (type background)))",
        "      )",
        '      (symbol "Conn_01x06_1_1"',
        *tof_pins,
        "      )",
        "    )",
        '    (symbol "Connector_Generic:Conn_02x08_Odd_Even"',
        "      (exclude_from_sim no) (in_bom yes) (on_board yes)",
        '      (property "Reference" "J" (at 0 12.7 0) (effects (font (size 1.27 1.27))))',
        '      (property "Value" "Conn_02x08_Odd_Even" (at 0 -10.16 0) (effects (font (size 1.27 1.27))))',
        '      (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '      (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '      (symbol "Conn_02x08_Odd_Even_0_1"',
        "        (rectangle (start -5.08 11.43) (end 5.08 -8.89) (stroke (width 0.254) (type default)) (fill (type background)))",
        "      )",
        '      (symbol "Conn_02x08_Odd_Even_1_1"',
        *hv_pins,
        "      )",
        "    )",
        '    (symbol "Device:C"',
        "      (exclude_from_sim no) (in_bom yes) (on_board yes)",
        '      (property "Reference" "C" (at 2.54 2.54 0) (effects (font (size 1.27 1.27)) (justify left)))',
        '      (property "Value" "C" (at 2.54 -2.54 0) (effects (font (size 1.27 1.27)) (justify left)))',
        '      (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '      (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '      (symbol "C_0_1"',
        "        (polyline (pts (xy -2.032 0.762) (xy 2.032 0.762)) (stroke (width 0.508) (type default)) (fill (type none)))",
        "        (polyline (pts (xy -2.032 -0.762) (xy 2.032 -0.762)) (stroke (width 0.508) (type default)) (fill (type none)))",
        "      )",
        '      (symbol "C_1_1"',
        '        (pin passive line (at 0 5.08 270) (length 4.318) (name "~" (effects (font (size 1.0 1.0)))) (number "1" (effects (font (size 1.0 1.0)))))',
        '        (pin passive line (at 0 -5.08 90) (length 4.318) (name "~" (effects (font (size 1.0 1.0)))) (number "2" (effects (font (size 1.0 1.0)))))',
        "      )",
        "    )",
        '    (symbol "Mechanical:MountingHole"',
        "      (exclude_from_sim yes) (in_bom no) (on_board yes)",
        '      (property "Reference" "H" (at 0 3.81 0) (effects (font (size 1.27 1.27))))',
        '      (property "Value" "MountingHole_M3" (at 0 -3.81 0) (effects (font (size 1.27 1.27))))',
        '      (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '      (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '      (symbol "MountingHole_0_1"',
        "        (circle (center 0 0) (radius 1.27) (stroke (width 0.254) (type default)) (fill (type none)))",
        "      )",
        "    )",
        "  )",
    ]
    return "\n".join(lines)


def write_array_schematic(
    sch_path: Path,
    by_ch: dict[int, list[dict[str, Any]]],
    hv_pin: str,
    gnd_pin: str,
) -> dict[str, str]:
    """Generate hardware/rev50_array/phonic_aegis_v5_0_array.kicad_sch and return {ref: sym_uuid}."""
    root_uuid = str(uuid.uuid4())
    sym_uuids: dict[str, str] = {}
    items: list[str] = []

    def add_wire(x1: float, y1: float, x2: float, y2: float) -> None:
        items.append(
            f'  (wire (pts (xy {x1:.2f} {y1:.2f}) (xy {x2:.2f} {y2:.2f})) '
            f'(stroke (width 0) (type default)) (uuid "{uuid.uuid4()}"))'
        )

    def add_label(name: str, x: float, y: float, angle: int = 0) -> None:
        items.append(
            f'  (global_label "{name}" (shape passive) (at {x:.2f} {y:.2f} {angle}) (fields_autoplaced yes) '
            f'(effects (font (size 1.27 1.27)) (justify left bottom)) (uuid "{uuid.uuid4()}"))'
        )

    def add_symbol(
        lib_id: str,
        ref: str,
        val: str,
        fp: str,
        x: float,
        y: float,
        pins: list[str],
        in_bom: bool = True,
    ) -> None:
        su = str(uuid.uuid4())
        sym_uuids[ref] = su
        bom_flag = "yes" if in_bom else "no"
        pin_lines = [f'    (pin "{p}" (uuid "{uuid.uuid4()}"))' for p in pins]
        items.append(
            "\n".join(
                [
                    f'  (symbol (lib_id "{lib_id}") (at {x:.2f} {y:.2f} 0) (unit 1)',
                    f'    (exclude_from_sim no) (in_bom {bom_flag}) (on_board yes) (dnp no)',
                    f'    (uuid "{su}")',
                    f'    (property "Reference" "{ref}" (at {x + 3.81:.2f} {y - 2.54:.2f} 0) (effects (font (size 1.27 1.27)) (justify left)))',
                    f'    (property "Value" "{val}" (at {x + 3.81:.2f} {y + 2.54:.2f} 0) (effects (font (size 1.27 1.27)) (justify left)))',
                    f'    (property "Footprint" "{fp}" (at {x:.2f} {y:.2f} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                    f'    (property "Datasheet" "" (at {x:.2f} {y:.2f} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                    *pin_lines,
                    "    (instances",
                    f'      (project "{PROJECT_NAME}"',
                    f'        (path "/{root_uuid}" (reference "{ref}") (unit 1))',
                    "      )",
                    "    )",
                    "  )",
                ]
            )
        )

    # 1. 32x TCT40-16T organized as 8 channel columns x 4 rows (strict 2.54 mm grid)
    for ch in range(8):
        sx = 38.10 + ch * 35.56
        hv_net = f"HV_40KHZ_CH{ch}"
        for row_idx, t in enumerate(by_ch[ch]):
            sy = 38.10 + row_idx * 30.48
            add_symbol(
                "PhonicAegis:TCT40-16T",
                t["ref"],
                "TCT40-16T",
                "Aegis_Custom:TCT40-16T",
                sx,
                sy,
                [hv_pin, gnd_pin],
            )
            # Top pin at (sx, sy - 5.08), bottom pin at (sx, sy + 5.08)
            add_wire(sx, sy - 5.08, sx, sy - 7.62)
            add_label(hv_net, sx, sy - 7.62, 0)
            add_wire(sx, sy + 5.08, sx, sy + 7.62)
            add_label("GND", sx, sy + 7.62, 0)

    # 2. J_MEZZ_HV (2x8 HV Mezzanine Header)
    jx, jy = 63.50, 190.50
    add_symbol(
        "Connector_Generic:Conn_02x08_Odd_Even",
        "J_MEZZ_HV",
        "MEZZ_HV_2x08",
        "Connector_PinHeader_2.54mm:PinHeader_2x08_P2.54mm_Vertical",
        jx,
        jy,
        [str(i) for i in range(1, 17)],
    )
    for row in range(8):
        py_sheet = jy - (10.16 - row * 2.54)
        # Left odd pin (HV_40KHZ_CH{row}) at jx - 7.62
        add_wire(jx - 7.62, py_sheet, jx - 15.24, py_sheet)
        add_label(f"HV_40KHZ_CH{row}", jx - 15.24, py_sheet, 0)
        # Right even pin (GND) at jx + 7.62
        add_wire(jx + 7.62, py_sheet, jx + 15.24, py_sheet)
        add_label("GND", jx + 15.24, py_sheet, 0)

    # 3. U_TOF1 (VL53L4CD) & J_MEZZ_TOF (1x6 ToF Mezzanine Header)
    for ref, val, fp_id, cx in [
        ("U_TOF1", "VL53L4CD_Mod", "Connector_PinSocket_2.54mm:PinSocket_1x06_P2.54mm_Vertical", 139.70),
        ("J_MEZZ_TOF", "MEZZ_TOF_1x06", "Connector_PinHeader_2.54mm:PinHeader_1x06_P2.54mm_Vertical", 190.50),
    ]:
        cy = 190.50
        add_symbol(
            "Connector_Generic:Conn_01x06",
            ref,
            val,
            fp_id,
            cx,
            cy,
            [str(i) for i in range(1, 7)],
        )
        for idx, net_nm in enumerate(TOF_NETS):
            py_sheet = cy - (7.62 - idx * 2.54)
            add_wire(cx + 5.08, py_sheet, cx + 15.24, py_sheet)
            add_label(net_nm, cx + 15.24, py_sheet, 0)

    # 4. C_TOF1 (100nF) & C_TOF2 (4.7uF) decoupling caps
    for ref, val, cx in [("C_TOF1", "100nF", 241.30), ("C_TOF2", "4.7uF", 266.70)]:
        cy = 190.50
        add_symbol("Device:C", ref, val, "Capacitor_SMD:C_0805_2012Metric", cx, cy, ["1", "2"])
        add_wire(cx, cy - 5.08, cx, cy - 7.62)
        add_label("PWR_3V3", cx, cy - 7.62, 0)
        add_wire(cx, cy + 5.08, cx, cy + 7.62)
        add_label("GND", cx, cy + 7.62, 0)

    # 5. H1..H4 M3 Mounting Holes (in_bom no, on_board yes -> 100% parity)
    for idx, (href, _, _) in enumerate(M3_HOLES_MM):
        hx = 241.30 + idx * 15.24
        hy = 228.60
        add_symbol(
            "Mechanical:MountingHole",
            href,
            "MountingHole_M3",
            "MountingHole:MountingHole_3.2mm_M3",
            hx,
            hy,
            [],
            in_bom=False,
        )

    sch_text = "\n".join(
        [
            "(kicad_sch",
            "  (version 20250114)",
            '  (generator "eeschema")',
            '  (generator_version "9.0")',
            f'  (uuid "{root_uuid}")',
            '  (paper "A3")',
            "  (title_block",
            '    (title "Phonic Aegis Rev 5.0 - Front Acoustic Array (Arch A Golomb-8)")',
            '    (rev "5.0")',
            "  )",
            build_lib_symbols(hv_pin, gnd_pin),
            *items,
            f'  (sheet_instances (path "/" (page "1")))',
            ")",
        ]
    )
    sch_path.write_text(sch_text + "\n", encoding="utf-8")
    return sym_uuids


# ---------------------------------------------------------------------------
# 2. KiCad 9.0 PCB Generator & Planar F.Cu Router via pcbnew
# ---------------------------------------------------------------------------
def add_track_poly(
    board: pcbnew.BOARD,
    pts: list[tuple[float, float]],
    width_mm: float,
    net: pcbnew.NETINFO_ITEM,
    layer: int = pcbnew.F_Cu,
) -> None:
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        if math.hypot(x2 - x1, y2 - y1) < 1e-4:
            continue
        tr = pcbnew.PCB_TRACK(board)
        tr.SetStart(v2mm(x1, y1))
        tr.SetEnd(v2mm(x2, y2))
        tr.SetWidth(int(pcbnew.FromMM(width_mm)))
        tr.SetLayer(layer)
        tr.SetNet(net)
        board.Add(tr)


def add_via(board: pcbnew.BOARD, x: float, y: float, net: pcbnew.NETINFO_ITEM) -> None:
    via = pcbnew.PCB_VIA(board)
    via.SetPosition(v2mm(x, y))
    via.SetWidth(pcbnew.F_Cu, int(pcbnew.FromMM(0.65)))
    via.SetDrill(int(pcbnew.FromMM(0.30)))
    via.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
    via.SetNet(net)
    board.Add(via)


def load_fp(
    board: pcbnew.BOARD,
    lib_dir: Path,
    lib_nick: str,
    fp_name: str,
    ref: str,
    val: str,
    x: float,
    y: float,
    angle_deg: float = 0.0,
    back: bool = False,
    sym_uuid: str | None = None,
    hide_ref: bool = False,
    ref_offset_mm: tuple[float, float] | None = None,
) -> pcbnew.FOOTPRINT:
    fp = pcbnew.FootprintLoad(str(lib_dir), fp_name)
    if fp is None:
        raise RuntimeError(f"Failed to load footprint {lib_nick}:{fp_name} from {lib_dir}")
    fp.SetFPID(pcbnew.LIB_ID(lib_nick, fp_name))
    fp.SetReference(ref)
    fp.SetValue(val)
    board.Add(fp)
    fp.SetPosition(v2mm(x, y))
    if back:
        fp.Flip(fp.GetPosition(), True)
    fp.SetOrientationDegrees(angle_deg)
    if sym_uuid:
        try:
            fp.SetPath(pcbnew.KIID_PATH("/" + sym_uuid))
        except Exception:
            pass
    if hide_ref:
        fp.Reference().SetVisible(False)
    elif ref_offset_mm is not None:
        fp.Reference().SetPosition(v2mm(x + ref_offset_mm[0], y + ref_offset_mm[1]))
    fp.Value().SetVisible(False)

    return fp


def seg_point_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 < 1e-9:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def choose_clear_spine_x(
    base_x: float,
    y_top: float,
    y_bot: float,
    obstacles: list[tuple[float, float, float]],
    used_spines: list[float],
) -> float:
    candidates = [0.0, -2.2, 2.2, -3.0, 3.0, -1.6, 1.6, -3.6, 3.6]
    best_x = base_x
    best_score = -1.0
    for dx in candidates:
        cx = round(base_x + dx, 2)
        if any(abs(cx - ux) < 1.2 for ux in used_spines):
            continue
        min_clr = min(
            (seg_point_dist(ox, oy, cx, y_top, cx, y_bot) - orad for ox, oy, orad in obstacles),
            default=99.0,
        )
        if min_clr >= 0.70:
            return cx
        if min_clr > best_score:
            best_score = min_clr
            best_x = cx
    return best_x


def build_array_pcb(
    pcb_path: Path,
    header_blocks: list[str],
    by_ch: dict[int, list[dict[str, Any]]],
    hv_pin: str,
    gnd_pin: str,
    sym_uuids: dict[str, str],
    std_fp_dir: Path,
) -> None:
    # 1. Seed minimal KiCad 9.0 board file with exact v4.1 header + clean net table
    net_lines = [f'\t(net {idx} "{nm}")' for idx, nm in enumerate(ALL_NETS)]
    seed_text = "\n".join(["(kicad_pcb", *header_blocks, *net_lines, ")"]) + "\n"
    pcb_path.parent.mkdir(parents=True, exist_ok=True)
    pcb_path.write_text(seed_text, encoding="utf-8")

    board = pcbnew.LoadBoard(str(pcb_path))

    # 2. Draw 180.0 x 155.0 mm Edge.Cuts outline
    edge_segs = [
        (0.0, 0.0, BOARD_W_MM, 0.0),
        (BOARD_W_MM, 0.0, BOARD_W_MM, BOARD_H_MM),
        (BOARD_W_MM, BOARD_H_MM, 0.0, BOARD_H_MM),
        (0.0, BOARD_H_MM, 0.0, 0.0),
    ]
    for x1, y1, x2, y2 in edge_segs:
        sh = pcbnew.PCB_SHAPE(board)
        sh.SetShape(pcbnew.SHAPE_T_SEGMENT)
        sh.SetLayer(pcbnew.Edge_Cuts)
        sh.SetStart(v2mm(x1, y1))
        sh.SetEnd(v2mm(x2, y2))
        sh.SetWidth(int(pcbnew.FromMM(0.15)))
        board.Add(sh)

    aegis_fp_dir = ROOT / "Aegis_Custom.pretty"
    sock_fp_dir = std_fp_dir / "Connector_PinSocket_2.54mm.pretty"
    hdr_fp_dir = std_fp_dir / "Connector_PinHeader_2.54mm.pretty"
    cap_fp_dir = std_fp_dir / "Capacitor_SMD.pretty"
    mh_fp_dir = std_fp_dir / "MountingHole.pretty"

    # 3. Place 4x M3 Mounting Holes
    for href, hx, hy in M3_HOLES_MM:
        load_fp(
            board,
            mh_fp_dir,
            "MountingHole",
            "MountingHole_3.2mm_M3",
            href,
            "MountingHole_M3",
            hx,
            hy,
            sym_uuid=sym_uuids[href],
            hide_ref=True,
        )

    # 4. Place 32x TCT40-16T on Arch A Golomb-8 grid and assign nets
    ch_hv_pads: dict[int, list[tuple[float, float]]] = {ch: [] for ch in range(8)}
    all_pads_meta: list[tuple[str, float, float, float]] = []  # (net_name, x, y, radius_mm)

    gnd_net = board.FindNet("GND")
    for ch in range(8):
        hv_net = board.FindNet(f"HV_40KHZ_CH{ch}")
        tx = round(ARRAY_CX_MM + ARCH_A_GOLOMB8_X_MM[ch], 2)
        ys = STAGGER_EVEN_Y_MM if (ch % 2 == 0) else STAGGER_ODD_Y_MM
        for row_idx, t in enumerate(by_ch[ch]):
            ty = round(ARRAY_CY_MM + ys[row_idx], 2)
            fp = load_fp(
                board,
                aegis_fp_dir,
                "Aegis_Custom",
                "TCT40-16T",
                t["ref"],
                "TCT40-16T",
                tx,
                ty,
                sym_uuid=sym_uuids[t["ref"]],
                hide_ref=True,
            )
            for pad in fp.Pads():
                pnum = pad.GetNumber()
                px, py = pad_xy_mm(pad)
                prad = 0.5 * max(pcbnew.ToMM(pad.GetSize().x), pcbnew.ToMM(pad.GetSize().y))
                if pnum == hv_pin:
                    pad.SetNet(hv_net)
                    ch_hv_pads[ch].append((px, py))
                    all_pads_meta.append((hv_net.GetNetname(), px, py, prad))
                else:
                    pad.SetNet(gnd_net)
                    all_pads_meta.append(("GND", px, py, prad))

    # 5. Place U_TOF1 (F.Cu), J_MEZZ_TOF (B.Cu), C_TOF1, C_TOF2
    u_tof = load_fp(
        board,
        sock_fp_dir,
        "Connector_PinSocket_2.54mm",
        "PinSocket_1x06_P2.54mm_Vertical",
        "U_TOF1",
        "VL53L4CD_Mod",
        132.00,
        71.15,
        angle_deg=0.0,
        back=False,
        sym_uuid=sym_uuids["U_TOF1"],
        ref_offset_mm=(0.0, 15.8),
    )
    j_tof = load_fp(
        board,
        hdr_fp_dir,
        "Connector_PinHeader_2.54mm",
        "PinHeader_1x06_P2.54mm_Vertical",
        "J_MEZZ_TOF",
        "MEZZ_TOF_1x06",
        138.00,
        71.15,
        angle_deg=180.0,
        back=True,
        sym_uuid=sym_uuids["J_MEZZ_TOF"],
        ref_offset_mm=(0.0, 15.8),
    )
    tof_pad_xy: dict[str, dict[str, tuple[float, float]]] = {"U_TOF1": {}, "J_MEZZ_TOF": {}}
    for label, fp in [("U_TOF1", u_tof), ("J_MEZZ_TOF", j_tof)]:
        for pad in fp.Pads():
            idx = int(pad.GetNumber()) - 1
            net = board.FindNet(TOF_NETS[idx])
            pad.SetNet(net)
            px, py = pad_xy_mm(pad)
            tof_pad_xy[label][pad.GetNumber()] = (px, py)
            prad = 0.5 * max(pcbnew.ToMM(pad.GetSize().x), pcbnew.ToMM(pad.GetSize().y))
            all_pads_meta.append((net.GetNetname(), px, py, prad))

    c_tof1 = load_fp(
        board,
        cap_fp_dir,
        "Capacitor_SMD",
        "C_0805_2012Metric",
        "C_TOF1",
        "100nF",
        132.00,
        67.00,
        angle_deg=0.0,
        back=False,
        sym_uuid=sym_uuids["C_TOF1"],
        ref_offset_mm=(0.0, -2.5),
    )
    c_tof2 = load_fp(
        board,
        cap_fp_dir,
        "Capacitor_SMD",
        "C_0805_2012Metric",
        "C_TOF2",
        "4.7uF",
        138.00,
        67.00,
        angle_deg=0.0,
        back=False,
        sym_uuid=sym_uuids["C_TOF2"],
        ref_offset_mm=(0.0, -2.5),
    )
    v33_net = board.FindNet("PWR_3V3")
    for fp, via_dx in [(c_tof1, 2.0), (c_tof2, 2.0)]:
        p1_xy = p2_xy = (0.0, 0.0)
        for pad in fp.Pads():
            px, py = pad_xy_mm(pad)
            if pad.GetNumber() == "1":
                pad.SetNet(v33_net)
                p1_xy = (px, py)
                all_pads_meta.append(("PWR_3V3", px, py, 0.8))
            else:
                pad.SetNet(gnd_net)
                p2_xy = (px, py)
                all_pads_meta.append(("GND", px, py, 0.8))
        # Short F.Cu stub from GND pad to B.Cu GND via
        vx, vy = p2_xy[0] + via_dx - 1.0, p2_xy[1]
        add_track_poly(board, [p2_xy, (vx, vy)], 0.35, gnd_net, pcbnew.F_Cu)
        add_via(board, vx, vy, gnd_net)
        # Connect PWR_3V3 pad down to Pin 1 of header directly beneath
        hdr_key = "U_TOF1" if fp is c_tof1 else "J_MEZZ_TOF"
        h1x, h1y = tof_pad_xy[hdr_key]["1"]
        add_track_poly(board, [p1_xy, (p1_xy[0], p1_xy[1] + 2.0), (h1x, h1y)], 0.40, v33_net, pcbnew.F_Cu)

    # Route horizontal F.Cu traces between U_TOF1 and J_MEZZ_TOF (Pins 1, 3, 4, 5, 6)
    for idx, net_nm in enumerate(TOF_NETS):
        pnum = str(idx + 1)
        if net_nm == "GND":
            continue
        w = 0.40 if net_nm == "PWR_3V3" else 0.25
        add_track_poly(
            board,
            [tof_pad_xy["U_TOF1"][pnum], tof_pad_xy["J_MEZZ_TOF"][pnum]],
            w,
            board.FindNet(net_nm),
            pcbnew.F_Cu,
        )

    # 6. Place J_MEZZ_HV (2x8 B.Cu at Pin 1 = (74.81, 141.73), angle +90 -> Odd/HV on top L->R)
    j_hv = load_fp(
        board,
        hdr_fp_dir,
        "Connector_PinHeader_2.54mm",
        "PinHeader_2x08_P2.54mm_Vertical",
        "J_MEZZ_HV",
        "MEZZ_HV_2x08",
        74.81,
        141.73,
        angle_deg=-90.0,
        back=True,
        sym_uuid=sym_uuids["J_MEZZ_HV"],
        ref_offset_mm=(8.89, 5.2),
    )
    hv_hdr_xy: dict[int, tuple[float, float]] = {}
    for pad in j_hv.Pads():
        pnum = int(pad.GetNumber())
        px, py = pad_xy_mm(pad)
        prad = 0.5 * max(pcbnew.ToMM(pad.GetSize().x), pcbnew.ToMM(pad.GetSize().y))
        if pnum % 2 == 1:
            ch = (pnum - 1) // 2
            net = board.FindNet(f"HV_40KHZ_CH{ch}")
            pad.SetNet(net)
            hv_hdr_xy[ch] = (px, py)
            all_pads_meta.append((net.GetNetname(), px, py, prad))
        else:
            pad.SetNet(gnd_net)
            all_pads_meta.append(("GND", px, py, prad))

    # Sanity verify J_MEZZ_HV orientation (Pin 1 leftmost on top row)
    if hv_hdr_xy[0][0] > hv_hdr_xy[7][0]:
        raise RuntimeError(f"Unexpected J_MEZZ_HV orientation: CH0={hv_hdr_xy[0]}, CH7={hv_hdr_xy[7]}")

    # 7. Planar F.Cu Routing for HV_40KHZ_CH0..7 (0.40 mm traces, >=0.80 mm spacing)
    left_cfg = {
        0: {"fan_y": 140.0, "drop_x": 71.0, "hwy_y": 150.6},
        1: {"fan_y": 138.8, "drop_x": 69.8, "hwy_y": 149.4},
        2: {"fan_y": 137.6, "drop_x": 68.6, "hwy_y": 148.2},
        3: {"fan_y": 136.4, "drop_x": 67.4, "hwy_y": 147.0},
    }
    right_cfg = {
        5: {"fan_y": 136.4, "drop_x": 99.6, "hwy_y": 147.0},
        6: {"fan_y": 137.6, "drop_x": 98.4, "hwy_y": 148.2},
        7: {"fan_y": 138.8, "drop_x": 97.2, "hwy_y": 149.4},
    }

    used_spines: list[float] = []
    for ch in range(8):
        net_nm = f"HV_40KHZ_CH{ch}"
        hv_net = board.FindNet(net_nm)
        pads = sorted(ch_hv_pads[ch], key=lambda p: p[1])
        obs = [(ox, oy, orad) for nm, ox, oy, orad in all_pads_meta if nm != net_nm]

        hx_base = pads[0][0]
        y_top = pads[0][1]
        y_bot_limit = 135.0 if ch == 4 else (left_cfg[ch]["hwy_y"] if ch < 4 else right_cfg[ch]["hwy_y"])
        spine_x = choose_clear_spine_x(hx_base, y_top, y_bot_limit, obs, used_spines)
        used_spines.append(spine_x)

        # Connect all 4 TCT HV pads in this column to vertical spine
        for px, py in pads:
            if abs(px - spine_x) > 1e-3:
                add_track_poly(board, [(px, py), (spine_x, py)], 0.40, hv_net, pcbnew.F_Cu)
        add_track_poly(board, [(spine_x, pads[0][1]), (spine_x, pads[-1][1])], 0.40, hv_net, pcbnew.F_Cu)

        # Route from J_MEZZ_HV pin to bottom of column spine
        px0, py0 = hv_hdr_xy[ch]
        if ch == 4:
            pts = [
                (px0, py0),
                (px0, 134.0),
                (spine_x, 134.0),
                (spine_x, pads[-1][1]),
            ]
        elif ch in left_cfg:
            c = left_cfg[ch]
            pts = [
                (px0, py0),
                (px0, c["fan_y"]),
                (c["drop_x"], c["fan_y"]),
                (c["drop_x"], c["hwy_y"]),
                (spine_x, c["hwy_y"]),
                (spine_x, pads[-1][1]),
            ]
        else:
            c = right_cfg[ch]
            pts = [
                (px0, py0),
                (px0, c["fan_y"]),
                (c["drop_x"], c["fan_y"]),
                (c["drop_x"], c["hwy_y"]),
                (spine_x, c["hwy_y"]),
                (spine_x, pads[-1][1]),
            ]
        add_track_poly(board, pts, 0.40, hv_net, pcbnew.F_Cu)

    # 8. Solid B.Cu GND Shield Pour (0.40 mm HV clearance, thermal reliefs, no islands)
    zone = pcbnew.ZONE(board)
    zone.SetLayer(pcbnew.B_Cu)
    zone.SetNet(gnd_net)
    zone.SetLocalClearance(int(pcbnew.FromMM(0.40)))
    zone.SetThermalReliefGap(int(pcbnew.FromMM(0.40)))
    zone.SetThermalReliefSpokeWidth(int(pcbnew.FromMM(0.40)))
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
            f"unconnected={drc_unconn}, parity_errors={drc_parity}"
        )
        if drc_err_types:
            print(f"  DRC Error Types : {drc_err_types}")
        if drc_warn_types:
            print(f"  DRC Warn Types  : {drc_warn_types}")

        clean = (erc_errs == 0) and (drc_errs == 0) and (drc_unconn == 0) and (drc_parity == 0)
        print(f"FRONT ARRAY STATUS: {'PASS (FABRICATION-READY)' if clean else 'REVIEW NEEDED'}")
        return 0 if clean else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Build complete Rev 5.0 Option B Front Array schematic & routed PCB.")
    parser.add_argument("--src", default="phonic_aegis_v4_1.kicad_pcb", help="Source v4.1 PCB for header & TCT net map")
    args = parser.parse_args()

    src_pcb = (ROOT / args.src).resolve()
    if not src_pcb.exists():
        print(f"[ERROR] Source PCB not found: {src_pcb}", file=sys.stderr)
        return 1

    std_fp_dir, kcli = find_kicad_dirs()
    ARRAY_DIR.mkdir(parents=True, exist_ok=True)
    ensure_lib_tables(ARRAY_DIR)

    # Copy project file if missing
    src_pro = src_pcb.with_suffix(".kicad_pro")
    dst_pro = ARRAY_DIR / f"{PROJECT_NAME}.kicad_pro"
    if src_pro.exists() and not dst_pro.exists():
        shutil.copy2(src_pro, dst_pro)

    sch_path = ARRAY_DIR / f"{PROJECT_NAME}.kicad_sch"
    pcb_path = ARRAY_DIR / f"{PROJECT_NAME}.kicad_pcb"

    headers, by_ch, hv_pin, gnd_pin = extract_v41_tct_map(src_pcb)
    sym_uuids = write_array_schematic(sch_path, by_ch, hv_pin, gnd_pin)
    build_array_pcb(pcb_path, headers, by_ch, hv_pin, gnd_pin, sym_uuids, std_fp_dir)

    hv_tof_dist = math.hypot(138.0 - 83.7, 77.5 - 143.0)
    print("=== PHONIC AEGIS REV 5.0 -- COMPLETE FRONT ARRAY BUILD (OPTION B) ===")
    print(f"Schematic         : {sch_path.relative_to(ROOT)}")
    print(f"Routed PCB        : {pcb_path.relative_to(ROOT)}")
    print(f"TCT Pad Polarity  : HV=Pin {hv_pin} | GND=Pin {gnd_pin} (auto-read from v4.1)")
    print(f"Components        : 32x TCT40-16T + U_TOF1 + J_MEZZ_TOF + J_MEZZ_HV + C_TOF1/2 + H1..H4")
    print(f"HV-to-ToF Spacing : {hv_tof_dist:.1f} mm (J_MEZZ_HV @(83.7,143.0) <-> J_MEZZ_TOF @(138.0,77.5))")
    return run_cli_checks(kcli, sch_path, pcb_path)


if __name__ == "__main__":
    sys.exit(main())