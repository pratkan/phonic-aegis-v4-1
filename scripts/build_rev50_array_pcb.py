#!/usr/bin/env python3
"""
Generate a clean Option B Front Acoustic Array PCB:
  hardware/rev50_array/phonic_aegis_v5_0_array.kicad_pcb

Extracts only the KiCad 9.0 board header and the 32x TCT40-16T footprints from
phonic_aegis_v4_1.kicad_pcb, strips all legacy electronics/tracks/vias/zones,
places TCT1..32 on exact Arch A Golomb-8 coordinates centered at (90.0, 77.5) mm,
adds a 180.0 x 155.0 mm Edge.Cuts outline and 4x M3 NPTH mounting holes, and
runs an optional kicad-cli DRC verification pass.

Compatible with KiCad 9.0 bundled Python 3.11 (stdlib only).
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

# Board & mechanical constants (mm)
BOARD_W_MM = 180.0
BOARD_H_MM = 155.0
ARRAY_CX_MM = 90.0
ARRAY_CY_MM = 77.5
CAPSULE_OD_MM = 16.0
M3_DRILL_MM = 3.2
M3_STANDOFF_OD_MM = 6.0

# 4x M3 corner mounting holes (symmetric, 5.0 mm inset from edges)
M3_HOLES_MM = [
    ("H1", 5.0, 5.0),
    ("H2", BOARD_W_MM - 5.0, 5.0),
    ("H3", 5.0, BOARD_H_MM - 5.0),
    ("H4", BOARD_W_MM - 5.0, BOARD_H_MM - 5.0),
]

# Rev 5.0 Gate G2 / G4 locked Arch A Golomb-8 column offsets (mm, centered)
ARCH_A_GOLOMB8_X_MM = [-71.40, -67.20, -54.60, -33.60, -8.40, 21.00, 63.00, 71.40]

# 2-phase vertical stagger (34.0 mm intra-column pitch, 17.0 mm even/odd offset)
STAGGER_EVEN_Y_MM = [-59.50, -25.50, 8.50, 42.50]   # CH0, CH2, CH4, CH6
STAGGER_ODD_Y_MM = [-42.50, -8.50, 25.50, 59.50]    # CH1, CH3, CH5, CH7

KEEP_HEADER_KEYWORDS = {
    "version",
    "generator",
    "generator_version",
    "general",
    "paper",
    "layers",
    "setup",
}


def iter_top_level_blocks(pcb_text: str) -> list[tuple[str, int, int, str]]:
    """Return (keyword, start, end, block_text) for all depth==1 S-expressions."""
    blocks: list[tuple[str, int, int, str]] = []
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
                sub_depth = 0
                sub_str = False
                sub_esc = False
                j = i
                while j < n:
                    c2 = pcb_text[j]
                    if sub_str:
                        if sub_esc:
                            sub_esc = False
                        elif c2 == "\\":
                            sub_esc = True
                        elif c2 == '"':
                            sub_str = False
                    else:
                        if c2 == '"':
                            sub_str = True
                        elif c2 == "(":
                            sub_depth += 1
                        elif c2 == ")":
                            sub_depth -= 1
                            if sub_depth == 0:
                                blocks.append((kw, start, j + 1, pcb_text[start : j + 1]))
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


def find_direct_child_at(block: str) -> tuple[int, int] | None:
    """Return (start, end) span of the direct-child (at ...) inside a footprint."""
    n = len(block)
    depth = 0
    in_str = False
    esc = False
    i = 0

    while i < n:
        ch = block[i]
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
            if depth == 1 and block[i : i + 3] == "(at" and (i + 3 < n and block[i + 3] in " \t\r\n"):
                start = i
                sub_depth = 0
                j = i
                while j < n:
                    if block[j] == "(":
                        sub_depth += 1
                    elif block[j] == ")":
                        sub_depth -= 1
                        if sub_depth == 0:
                            return (start, j + 1)
                    j += 1
                return None
            depth += 1
        elif ch == ")":
            depth -= 1
        i += 1

    return None


def make_edge_cuts_lines(w_mm: float, h_mm: float) -> list[str]:
    corners = [
        (0.0, 0.0, w_mm, 0.0),
        (w_mm, 0.0, w_mm, h_mm),
        (w_mm, h_mm, 0.0, h_mm),
        (0.0, h_mm, 0.0, 0.0),
    ]
    out: list[str] = []
    for x1, y1, x2, y2 in corners:
        u = str(uuid.uuid4())
        out.append(
            f"\t(gr_line\n"
            f"\t\t(start {x1:.2f} {y1:.2f})\n"
            f"\t\t(end {x2:.2f} {y2:.2f})\n"
            f"\t\t(stroke (width 0.15) (type solid))\n"
            f'\t\t(layer "Edge.Cuts")\n'
            f'\t\t(uuid "{u}")\n'
            f"\t)"
        )
    return out


def make_m3_mounting_hole(ref: str, x_mm: float, y_mm: float) -> str:
    r_crtyd = M3_STANDOFF_OD_MM / 2.0
    r_silk = r_crtyd - 0.10
    return "\n".join(
        [
            '\t(footprint "MountingHole:MountingHole_3.2mm_M3"',
            '\t\t(layer "F.Cu")',
            f'\t\t(uuid "{uuid.uuid4()}")',
            f"\t\t(at {x_mm:.2f} {y_mm:.2f})",
            '\t\t(descr "Mounting Hole 3.2mm, no annular, M3")',
            '\t\t(tags "mounting hole 3.2mm no annular m3")',
            f'\t\t(property "Reference" "{ref}"',
            "\t\t\t(at 0 -4.2 0)",
            '\t\t\t(layer "F.SilkS")',
            "\t\t\t(hide yes)",
            f'\t\t\t(uuid "{uuid.uuid4()}")',
            "\t\t\t(effects (font (size 1 1) (thickness 0.15)))",
            "\t\t)",
            '\t\t(property "Value" "MountingHole_M3"',
            "\t\t\t(at 0 4.2 0)",
            '\t\t\t(layer "F.Fab")',
            "\t\t\t(hide yes)",
            f'\t\t\t(uuid "{uuid.uuid4()}")',
            "\t\t\t(effects (font (size 1 1) (thickness 0.15)))",
            "\t\t)",
            '\t\t(property "Footprint" "MountingHole:MountingHole_3.2mm_M3"',
            "\t\t\t(at 0 0 0)",
            '\t\t\t(layer "F.Fab")',
            "\t\t\t(hide yes)",
            f'\t\t\t(uuid "{uuid.uuid4()}")',
            "\t\t\t(effects (font (size 1 1) (thickness 0.15)))",
            "\t\t)",
            '\t\t(property "Datasheet" ""',
            "\t\t\t(at 0 0 0)",
            '\t\t\t(layer "F.Fab")',
            "\t\t\t(hide yes)",
            f'\t\t\t(uuid "{uuid.uuid4()}")',
            "\t\t\t(effects (font (size 1 1) (thickness 0.15)))",
            "\t\t)",
            "\t\t(attr exclude_from_pos_files exclude_from_bom)",
            f'\t\t(fp_circle (center 0 0) (end {r_crtyd:.2f} 0) (stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd") (uuid "{uuid.uuid4()}"))',
            f'\t\t(fp_circle (center 0 0) (end {r_crtyd:.2f} 0) (stroke (width 0.05) (type solid)) (fill none) (layer "B.CrtYd") (uuid "{uuid.uuid4()}"))',
            f'\t\t(fp_circle (center 0 0) (end {r_silk:.2f} 0) (stroke (width 0.12) (type solid)) (fill none) (layer "F.SilkS") (uuid "{uuid.uuid4()}"))',
            f'\t\t(pad "" np_thru_hole circle (at 0 0) (size {M3_DRILL_MM:.2f} {M3_DRILL_MM:.2f}) (drill {M3_DRILL_MM:.2f}) (layers "*.Cu" "*.Mask") (uuid "{uuid.uuid4()}"))',
            "\t)",
        ]
    )


def find_kicad_cli() -> str | None:
    found = shutil.which("kicad-cli")
    candidates = [
        Path(found) if found else None,
        Path(r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe"),
        Path(r"C:\Program Files\KiCad\8.0\bin\kicad-cli.exe"),
    ]
    for cand in candidates:
        if cand and cand.exists():
            return str(cand)
    return None


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build clean 180x155mm Rev 5.0 Option B Front Array PCB with Arch A Golomb-8 TCT1..32 and 4x M3 holes."
    )
    parser.add_argument("--src", default="phonic_aegis_v4_1.kicad_pcb", help="Source v4.1 PCB path")
    parser.add_argument(
        "--dst",
        default=str(Path("hardware") / "rev50_array" / "phonic_aegis_v5_0_array.kicad_pcb"),
        help="Destination Rev 5.0 array PCB path",
    )
    parser.add_argument("--cx", type=float, default=ARRAY_CX_MM, help="Array center X in mm (default: 90.0)")
    parser.add_argument("--cy", type=float, default=ARRAY_CY_MM, help="Array center Y in mm (default: 77.5)")
    parser.add_argument("--no-drc", action="store_true", help="Skip post-generation kicad-cli DRC check")
    args = parser.parse_args()

    src_pcb = Path(args.src).resolve()
    dst_pcb = Path(args.dst).resolve()
    if not src_pcb.exists():
        print(f"[ERROR] Source PCB not found: {src_pcb}", file=sys.stderr)
        return 1

    pcb_text = src_pcb.read_text(encoding="utf-8")
    top_blocks = iter_top_level_blocks(pcb_text)

    header_blocks: list[str] = []
    tcts: list[dict[str, Any]] = []

    for kw, _, _, blk in top_blocks:
        if kw in KEEP_HEADER_KEYWORDS:
            header_blocks.append("\t" + blk.strip())
        elif kw == "footprint":
            m_ref = re.search(r'\(property\s+"Reference"\s+"(TCT(\d+))"', blk) or re.search(
                r'\(fp_text\s+reference\s+"(TCT(\d+))"', blk
            )
            if not m_ref:
                continue
            at_span = find_direct_child_at(blk)
            if not at_span:
                raise RuntimeError(f"Missing direct-child (at ...) in {m_ref.group(1)}")
            at_str = blk[at_span[0] : at_span[1]]
            m_xy = re.match(r"\(at\s+([-\d.]+)\s+([-\d.]+)(?:\s+([-\d.]+))?\)", at_str)
            if not m_xy:
                raise RuntimeError(f"Unrecognized (at ...) in {m_ref.group(1)}: {at_str}")
            m_ch = re.search(r'\(net\s+\d+\s+"HV_40KHZ_CH([0-7])"\)', blk)
            tcts.append(
                {
                    "ref": m_ref.group(1),
                    "ref_num": int(m_ref.group(2)),
                    "ch": int(m_ch.group(1)) if m_ch else None,
                    "orig_x": float(m_xy.group(1)),
                    "orig_y": float(m_xy.group(2)),
                    "at_span": at_span,
                    "block": blk,
                }
            )

    if len(tcts) != 32:
        print(f"[ERROR] Expected 32 TCT footprints in {src_pcb.name}, found {len(tcts)}.", file=sys.stderr)
        return 1

    # Build clean net table strictly for GND + HV_40KHZ_CH0..7 (+ any extra net referenced on TCT pads)
    net_name_to_id: dict[str, int] = {"": 0, "GND": 1}
    for ch in range(8):
        net_name_to_id[f"HV_40KHZ_CH{ch}"] = 2 + ch
    for t in tcts:
        for m_net in re.finditer(r'\(net\s+\d+\s+"([^"]*)"\)', t["block"]):
            nm = m_net.group(1)
            if nm not in net_name_to_id:
                net_name_to_id[nm] = len(net_name_to_id)

    # Map channels strictly by wired HV_40KHZ_CH0..7 pad net
    by_ch: dict[int, list[dict[str, Any]]] = {ch: [] for ch in range(8)}
    net_mapped = all(t["ch"] is not None for t in tcts)
    if net_mapped:
        for t in tcts:
            by_ch[t["ch"]].append(t)
        net_mapped = all(len(by_ch[ch]) == 4 for ch in range(8))

    if net_mapped:
        mode_str = "NET-LOCKED (HV_40KHZ_CH0..7)"
        for ch in range(8):
            by_ch[ch].sort(key=lambda t: (t["orig_y"], t["ref_num"]))
    else:
        mode_str = "GEOMETRY-FALLBACK (sorted by original X, Y)"
        ordered = sorted(tcts, key=lambda t: (round(t["orig_x"], 1), t["orig_y"], t["ref_num"]))
        for ch in range(8):
            by_ch[ch] = ordered[ch * 4 : (ch + 1) * 4]

    # Reposition and remap pad nets for all 32 TCT footprints
    placed: list[tuple[str, int, float, float]] = []
    tct_blocks_out: list[str] = []

    def remap_pad_net(match: re.Match[str]) -> str:
        nm = match.group(1)
        return f'(net {net_name_to_id[nm]} "{nm}")'

    for ch in range(8):
        tx = round(args.cx + ARCH_A_GOLOMB8_X_MM[ch], 2)
        y_offsets = STAGGER_EVEN_Y_MM if (ch % 2 == 0) else STAGGER_ODD_Y_MM
        for row_idx, t in enumerate(by_ch[ch]):
            ty = round(args.cy + y_offsets[row_idx], 2)
            s, e = t["at_span"]
            blk = t["block"][:s] + f"(at {tx:.2f} {ty:.2f})" + t["block"][e:]
            blk = re.sub(r'\(net\s+\d+\s+"([^"]*)"\)', remap_pad_net, blk)
            tct_blocks_out.append("\t" + blk.strip())
            placed.append((t["ref"], ch, tx, ty))

    # Mechanical clearance checks: TCT-to-TCT, TCT-to-M3, TCT-to-Edge
    min_tct_dist = float("inf")
    min_tct_pair = ("", "")
    for i in range(len(placed)):
        ra, _, xa, ya = placed[i]
        for j in range(i + 1, len(placed)):
            rb, _, xb, yb = placed[j]
            d = math.hypot(xa - xb, ya - yb)
            if d < min_tct_dist:
                min_tct_dist = d
                min_tct_pair = (ra, rb)

    min_m3_dist = float("inf")
    min_m3_pair = ("", "")
    for href, hx, hy in M3_HOLES_MM:
        for ref, _, tx, ty in placed:
            d = math.hypot(tx - hx, ty - hy)
            if d < min_m3_dist:
                min_m3_dist = d
                min_m3_pair = (href, ref)

    xs = sorted({p[2] for p in placed})
    ys = sorted({p[3] for p in placed})
    env_x0, env_x1 = min(xs) - CAPSULE_OD_MM / 2.0, max(xs) + CAPSULE_OD_MM / 2.0
    env_y0, env_y1 = min(ys) - CAPSULE_OD_MM / 2.0, max(ys) + CAPSULE_OD_MM / 2.0
    min_edge_margin = min(env_x0, BOARD_W_MM - env_x1, env_y0, BOARD_H_MM - env_y1)

    if min_tct_dist < CAPSULE_OD_MM + 0.5:
        print(f"[ERROR] Capsule overlap: {min_tct_pair} = {min_tct_dist:.2f} mm", file=sys.stderr)
        return 1
    if min_m3_dist < (CAPSULE_OD_MM + M3_STANDOFF_OD_MM) / 2.0 + 1.0:
        print(f"[ERROR] M3 standoff overlap: {min_m3_pair} = {min_m3_dist:.2f} mm", file=sys.stderr)
        return 1
    if min_edge_margin < 2.0:
        print(f"[ERROR] Array clips board edge: margin = {min_edge_margin:.2f} mm", file=sys.stderr)
        return 1

    # Assemble clean KiCad 9.0 PCB file
    net_lines = [f'\t(net {nid} "{nm}")' for nm, nid in sorted(net_name_to_id.items(), key=lambda kv: kv[1])]
    edge_lines = make_edge_cuts_lines(BOARD_W_MM, BOARD_H_MM)
    hole_blocks = [make_m3_mounting_hole(href, hx, hy) for href, hx, hy in M3_HOLES_MM]

    sections = [
        "(kicad_pcb",
        *header_blocks,
        *net_lines,
        *edge_lines,
        *hole_blocks,
        *tct_blocks_out,
        ")",
    ]
    dst_pcb.parent.mkdir(parents=True, exist_ok=True)
    dst_pcb.write_text("\n".join(sections) + "\n", encoding="utf-8")

    # Clone .kicad_pro if absent so KiCad 9.0 opens the array as a standalone project
    src_pro = src_pcb.with_suffix(".kicad_pro")
    dst_pro = dst_pcb.with_suffix(".kicad_pro")
    pro_cloned = False
    if src_pro.exists() and not dst_pro.exists():
        shutil.copy2(src_pro, dst_pro)
        pro_cloned = True

    print("=== PHONIC AEGIS REV 5.0 -- FRONT ARRAY PCB GENERATOR (OPTION B) ===")
    print(f"Source PCB        : {src_pcb.name}")
    print(f"Generated PCB     : {dst_pcb}")
    if pro_cloned:
        print(f"Project Cloned    : {dst_pro.name}")
    print(f"Board Outline     : {BOARD_W_MM:.1f} x {BOARD_H_MM:.1f} mm (Edge.Cuts)")
    print(f"Channel Mapping   : {mode_str} ({len(net_name_to_id)} clean nets)")
    print(f"Array Center      : ({args.cx:.2f}, {args.cy:.2f}) mm | 32x TCT40-16T @ 0 deg")
    print(f"Outer Body Env.   : X=[{env_x0:.2f}, {env_x1:.2f}] ({env_x1 - env_x0:.1f}mm) | Y=[{env_y0:.2f}, {env_y1:.2f}] ({env_y1 - env_y0:.1f}mm)")
    print(f"Edge Margin (min) : {min_edge_margin:.2f} mm (L={env_x0:.2f}, R={BOARD_W_MM - env_x1:.2f}, T={env_y0:.2f}, B={BOARD_H_MM - env_y1:.2f})")
    print(f"Min TCT Pitch     : {min_tct_dist:.2f} mm ({min_tct_pair[0]} <-> {min_tct_pair[1]}, body gap = {min_tct_dist - CAPSULE_OD_MM:.2f} mm)")
    print(
        f"Min M3 Clearance  : {min_m3_dist:.2f} mm ({min_m3_pair[0]} <-> {min_m3_pair[1]}, "
        f"standoff gap = {min_m3_dist - (CAPSULE_OD_MM + M3_STANDOFF_OD_MM) / 2.0:.2f} mm)"
    )
    print("4x M3 Holes       : " + ", ".join(f"{r}@({x:.0f},{y:.0f})" for r, x, y in M3_HOLES_MM))
    print("Channel Columns   :")
    for ch in range(8):
        col = [p for p in placed if p[1] == ch]
        refs_s = ", ".join(p[0] for p in col)
        ys_s = ", ".join(f"{p[3]:.2f}" for p in col)
        print(f"  CH{ch} (X={col[0][2]:6.2f}mm): [{refs_s}] @ Y=[{ys_s}]")

    # Optional KiCad 9.0 DRC check
    if not args.no_drc:
        kcli = find_kicad_cli()
        if kcli:
            with tempfile.TemporaryDirectory() as td:
                drc_json = Path(td) / "array_drc.json"
                proc = subprocess.run(
                    [kcli, "pcb", "drc", "--format", "json", "--severity-all", "-o", str(drc_json), str(dst_pcb)],
                    capture_output=True,
                    text=True,
                )
                if drc_json.exists():
                    data = json.loads(drc_json.read_text(encoding="utf-8"))
                    errs = [v for v in data.get("violations", []) if v.get("severity") == "error"]
                    warns = [v for v in data.get("violations", []) if v.get("severity") == "warning"]
                    unconn = len(data.get("unconnected_items", []))
                    print(f"KiCad 9.0 DRC     : errors={len(errs)}, warnings={len(warns)}, unconnected={unconn} (unrouted expected)")
                    if errs:
                        print(f"  Error types     : {dict(Counter(v.get('type') for v in errs))}")
                    if warns:
                        print(f"  Warning types   : {dict(Counter(v.get('type') for v in warns))}")
                else:
                    print(f"KiCad 9.0 DRC     : TOOL_ERROR (rc={proc.returncode}): {(proc.stderr or proc.stdout).strip()[-200:]}")
        else:
            print("KiCad 9.0 DRC     : skipped (kicad-cli not found)")

    return 0


if __name__ == "__main__":
    sys.exit(main())