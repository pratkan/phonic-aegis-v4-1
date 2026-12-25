#!/usr/bin/env python3
"""
Clone phonic_aegis_v4_1.kicad_pcb -> phonic_aegis_v5_0.kicad_pcb and reposition
TCT1..TCT32 onto the exact Rev 5.0 Arch A Golomb-8 staggered coordinates.

Compatible with KiCad 9.0 bundled Python 3.11 (stdlib only).
"""
from __future__ import annotations

import argparse
import math
import re
import shutil
import sys
from pathlib import Path
from typing import Any

# Rev 5.0 Gate G2 / G4 locked Arch A Golomb-8 column offsets (mm, centered)
ARCH_A_GOLOMB8_X_MM = [-71.40, -67.20, -54.60, -33.60, -8.40, 21.00, 63.00, 71.40]

# 2-phase vertical stagger (34.0 mm intra-column pitch, 17.0 mm even/odd offset)
# Gives 158.8 x 135.0 mm outer capsule envelope & 16.80 mm min center-to-center pitch
STAGGER_EVEN_Y_MM = [-59.50, -25.50, 8.50, 42.50]   # CH0, CH2, CH4, CH6
STAGGER_ODD_Y_MM = [-42.50, -8.50, 25.50, 59.50]    # CH1, CH3, CH5, CH7
CAPSULE_OD_MM = 16.0


def iter_board_blocks(pcb_text: str, keyword: str) -> list[tuple[int, int, str]]:
    """Yield (start, end, block_text) for board-level (depth==1) S-expression blocks."""
    results: list[tuple[int, int, str]] = []
    n = len(pcb_text)
    depth = 0
    in_str = False
    esc = False
    i = 0
    prefix = "(" + keyword
    plen = len(prefix)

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
            if depth == 1 and pcb_text[i : i + plen] == prefix and (i + plen < n and pcb_text[i + plen] in " \t\r\n"):
                start = i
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
                                results.append((start, j + 1, pcb_text[start : j + 1]))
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

    return results


def find_direct_child_at(block: str) -> tuple[int, int] | None:
    """Return (start, end) span of the direct-child (at ...) inside a footprint block."""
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


def parse_edge_cuts_bbox(pcb_text: str) -> tuple[float, float, float, float] | None:
    """Extract (min_x, max_x, min_y, max_y) from Edge.Cuts graphic lines/rects."""
    xs: list[float] = []
    ys: list[float] = []
    for kw in ("gr_line", "gr_rect", "gr_poly"):
        for _, _, blk in iter_board_blocks(pcb_text, kw):
            if '"Edge.Cuts"' not in blk:
                continue
            for m in re.finditer(r"\((?:start|end|xy)\s+([-\d.]+)\s+([-\d.]+)\)", blk):
                xs.append(float(m.group(1)))
                ys.append(float(m.group(2)))
    if not xs:
        return None
    return (min(xs), max(xs), min(ys), max(ys))


def parse_tct_footprints(pcb_text: str) -> list[dict[str, Any]]:
    tcts: list[dict[str, Any]] = []
    for start, end, blk in iter_board_blocks(pcb_text, "footprint"):
        m_ref = re.search(r'\(property\s+"Reference"\s+"(TCT(\d+))"', blk) or re.search(
            r'\(fp_text\s+reference\s+"(TCT(\d+))"', blk
        )
        if not m_ref:
            continue
        at_span = find_direct_child_at(blk)
        if not at_span:
            raise RuntimeError(f"Could not find direct-child (at ...) for {m_ref.group(1)}")
        at_str = blk[at_span[0] : at_span[1]]
        m_xy = re.match(r"\(at\s+([-\d.]+)\s+([-\d.]+)(?:\s+([-\d.]+))?\)", at_str)
        if not m_xy:
            raise RuntimeError(f"Unrecognized (at ...) syntax for {m_ref.group(1)}: {at_str}")

        m_ch = re.search(r'\(net\s+\d+\s+"HV_40KHZ_CH([0-7])"\)', blk)
        tcts.append(
            {
                "ref": m_ref.group(1),
                "ref_num": int(m_ref.group(2)),
                "ch": int(m_ch.group(1)) if m_ch else None,
                "orig_x": float(m_xy.group(1)),
                "orig_y": float(m_xy.group(2)),
                "orig_angle": float(m_xy.group(3)) if m_xy.group(3) else 0.0,
                "abs_at_start": start + at_span[0],
                "abs_at_end": start + at_span[1],
            }
        )
    return tcts


def strip_hv_tracks(pcb_text: str) -> tuple[str, int]:
    """Remove top-level (segment ...) blocks belonging to HV_40KHZ_CH0..7 nets."""
    hv_net_ids = {
        int(m.group(1))
        for m in re.finditer(r'\(net\s+(\d+)\s+"HV_40KHZ_CH[0-7]"\)', pcb_text)
    }
    if not hv_net_ids:
        return pcb_text, 0

    remove_spans: list[tuple[int, int]] = []
    for start, end, blk in iter_board_blocks(pcb_text, "segment"):
        m_net = re.search(r"\(net\s+(\d+)\)", blk)
        if m_net and int(m_net.group(1)) in hv_net_ids:
            # Also consume trailing newline/indent if present
            ext_end = end
            while ext_end < len(pcb_text) and pcb_text[ext_end] in " \t":
                ext_end += 1
            if ext_end < len(pcb_text) and pcb_text[ext_end] == "\r":
                ext_end += 1
            if ext_end < len(pcb_text) and pcb_text[ext_end] == "\n":
                ext_end += 1
            remove_spans.append((start, ext_end))

    out = pcb_text
    for s, e in reversed(remove_spans):
        out = out[:s] + out[e:]
    return out, len(remove_spans)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Clone phonic_aegis_v4_1.kicad_pcb -> phonic_aegis_v5_0.kicad_pcb with Arch A Golomb-8 placement."
    )
    parser.add_argument("--src", default="phonic_aegis_v4_1.kicad_pcb", help="Source v4.1 PCB file")
    parser.add_argument("--dst", default="phonic_aegis_v5_0.kicad_pcb", help="Destination v5.0 PCB file")
    parser.add_argument("--cx", type=float, default=90.0, help="Array center X in mm (default: 90.0)")
    parser.add_argument("--cy", type=float, default=80.0, help="Array center Y in mm (default: 80.0)")
    parser.add_argument("--angle", type=float, default=0.0, help="Uniform TCT footprint rotation in deg (default: 0.0)")
    parser.add_argument(
        "--strip-hv-tracks",
        action="store_true",
        help="Delete old copper segments on HV_40KHZ_CH0..7 nets for clean re-routing",
    )
    parser.add_argument(
        "--no-clone-project",
        action="store_true",
        help="Only write the .kicad_pcb file (skip cloning .kicad_pro and .kicad_sch)",
    )
    parser.add_argument(
        "--overwrite-sch",
        action="store_true",
        help="Allow overwriting an existing phonic_aegis_v5_0.kicad_sch when cloning",
    )
    args = parser.parse_args()

    src_pcb = Path(args.src).resolve()
    dst_pcb = Path(args.dst).resolve()
    if not src_pcb.exists():
        print(f"[ERROR] Source PCB not found: {src_pcb}", file=sys.stderr)
        return 1

    pcb_text = src_pcb.read_text(encoding="utf-8")
    tcts = parse_tct_footprints(pcb_text)
    if len(tcts) != 32:
        print(f"[ERROR] Expected 32 TCT footprints, found {len(tcts)}.", file=sys.stderr)
        return 1

    # Group strictly by wired HV_40KHZ_CH0..7 net if all 8 channels have 4 capsules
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

    # Compute exact Arch A Golomb-8 staggered targets
    edits: list[tuple[int, int, str]] = []
    placed: list[tuple[str, int, float, float]] = []
    for ch in range(8):
        target_x = round(args.cx + ARCH_A_GOLOMB8_X_MM[ch], 2)
        y_offsets = STAGGER_EVEN_Y_MM if (ch % 2 == 0) else STAGGER_ODD_Y_MM
        for row_idx, t in enumerate(by_ch[ch]):
            target_y = round(args.cy + y_offsets[row_idx], 2)
            if abs(args.angle) < 1e-6:
                new_at = f"(at {target_x:.2f} {target_y:.2f})"
            else:
                new_at = f"(at {target_x:.2f} {target_y:.2f} {args.angle:g})"
            edits.append((t["abs_at_start"], t["abs_at_end"], new_at))
            placed.append((t["ref"], ch, target_x, target_y))

    # Collision / minimum pitch audit across all 496 pairs
    min_dist = float("inf")
    min_pair = ("", "")
    for idx_a in range(len(placed)):
        ra, _, xa, ya = placed[idx_a]
        for idx_b in range(idx_a + 1, len(placed)):
            rb, _, xb, yb = placed[idx_b]
            d = math.hypot(xa - xb, ya - yb)
            if d < min_dist:
                min_dist = d
                min_pair = (ra, rb)

    if min_dist < CAPSULE_OD_MM + 0.5:
        print(
            f"[ERROR] Capsule collision detected: {min_pair[0]} <-> {min_pair[1]} = {min_dist:.2f} mm (< 16.5 mm)",
            file=sys.stderr,
        )
        return 1

    # Apply edits in reverse offset order to preserve every character offset
    edits.sort(key=lambda e: e[0], reverse=True)
    new_pcb_text = pcb_text
    for s, e, repl in edits:
        new_pcb_text = new_pcb_text[:s] + repl + new_pcb_text[e:]

    stripped_segs = 0
    if args.strip_hv_tracks:
        new_pcb_text, stripped_segs = strip_hv_tracks(new_pcb_text)

    dst_pcb.write_text(new_pcb_text, encoding="utf-8")

    # Optionally clone .kicad_pro and .kicad_sch alongside .kicad_pcb
    cloned_extras: list[str] = []
    if not args.no_clone_project:
        for ext in (".kicad_pro", ".kicad_sch"):
            s_extra = src_pcb.with_suffix(ext)
            d_extra = dst_pcb.with_suffix(ext)
            if s_extra.exists() and (not d_extra.exists() or (ext == ".kicad_sch" and args.overwrite_sch)):
                shutil.copy2(s_extra, d_extra)
                cloned_extras.append(d_extra.name)

    # Report summary & Edge.Cuts envelope check
    xs = sorted({p[2] for p in placed})
    ys = sorted({p[3] for p in placed})
    req_x0, req_x1 = min(xs) - CAPSULE_OD_MM / 2.0, max(xs) + CAPSULE_OD_MM / 2.0
    req_y0, req_y1 = min(ys) - CAPSULE_OD_MM / 2.0, max(ys) + CAPSULE_OD_MM / 2.0
    bbox = parse_edge_cuts_bbox(new_pcb_text)

    print("=== PHONIC AEGIS REV 5.0 -- ARCH A GOLOMB-8 PCB PLACEMENT ===")
    print(f"Source PCB        : {src_pcb.name}")
    print(f"Output PCB        : {dst_pcb.name}")
    if cloned_extras:
        print(f"Also Cloned       : {', '.join(cloned_extras)}")
    print(f"Channel Mapping   : {mode_str}")
    print(f"Array Center      : ({args.cx:.2f}, {args.cy:.2f}) mm | Rotation: {args.angle:g} deg")
    print(f"Center Span       : {max(xs)-min(xs):.2f} x {max(ys)-min(ys):.2f} mm (8 cols, 32x TCT40-16T)")
    print(f"Outer Body Env.   : X=[{req_x0:.2f}, {req_x1:.2f}] ({req_x1-req_x0:.1f}mm) | Y=[{req_y0:.2f}, {req_y1:.2f}] ({req_y1-req_y0:.1f}mm)")
    print(f"Min Center Pitch  : {min_dist:.2f} mm ({min_pair[0]} <-> {min_pair[1]}, body gap = {min_dist - CAPSULE_OD_MM:.2f} mm)")
    if args.strip_hv_tracks:
        print(f"Stripped Tracks   : {stripped_segs} segments removed on HV_40KHZ_CH0..7")
    print("Channel Columns   :")
    for ch in range(8):
        col_items = [p for p in placed if p[1] == ch]
        refs_str = ", ".join(p[0] for p in col_items)
        ys_str = ", ".join(f"{p[3]:.2f}" for p in col_items)
        print(f"  CH{ch} (X={col_items[0][2]:6.2f}mm): [{refs_str}] @ Y=[{ys_str}]")

    if bbox:
        bx0, bx1, by0, by1 = bbox
        fits = (bx0 <= req_x0 - 2.0) and (bx1 >= req_x1 + 2.0) and (by0 <= req_y0 - 2.0) and (by1 >= req_y1 + 2.0)
        print(f"Current Edge.Cuts : X=[{bx0:.2f}, {bx1:.2f}] ({bx1-bx0:.1f}mm) | Y=[{by0:.2f}, {by1:.2f}] ({by1-by0:.1f}mm) -> {'FITS' if fits else 'EXPAND NEEDED'}")
        if not fits:
            print(f"  -> Resize Edge.Cuts in KiCad to at least X=[{req_x0-5.0:.1f}, {req_x1+5.0:.1f}], Y=[{req_y0-5.0:.1f}, {req_y1+5.0:.1f}] (e.g., 180x160 mm)")
    return 0


if __name__ == "__main__":
    sys.exit(main())