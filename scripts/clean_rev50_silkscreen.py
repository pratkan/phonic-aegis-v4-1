#!/usr/bin/env python3
"""
PHONIC AEGIS REV 5.0 -- SILKSCREEN CLEANUP (OPTION B DUAL-BOARD)
Iteratively resolves silk_overlap (and any resulting silk_over_copper,
silk_edge_clearance, or silk_clearance) warnings on:
  - hardware/rev50_array/phonic_aegis_v5_0_array.kicad_pcb
  - hardware/rev50_main/phonic_aegis_v5_0_main.kicad_pcb

Guarantees:
  - Copper, vias, zones, footprints, and schematic parity stay untouched.
  - Only DRC-flagged movable silkscreen text items (Ref / Val / PCB_TEXT) are
    relocated, staying clear of pads, M3 holes (H1..H4), board edges, and all
    other silkscreen objects.
  - Automatically restores original PCB bytes if DRC errors, unconnected items,
    or parity errors regress above 0.
  - Finishes by running verification/rev50_g5_hardware_release_audit.py.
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

import pcbnew

ROOT = Path(__file__).resolve().parent.parent
G5_SCRIPT = ROOT / "verification" / "rev50_g5_hardware_release_audit.py"

PCBS = [
    ("Board A (rev50_array)", ROOT / "hardware" / "rev50_array" / "phonic_aegis_v5_0_array.kicad_pcb"),
    ("Board B (rev50_main)", ROOT / "hardware" / "rev50_main" / "phonic_aegis_v5_0_main.kicad_pcb"),
]

SILK_WARN_TYPES = {"silk_overlap", "silk_over_copper", "silk_edge_clearance", "silk_clearance"}
MOUNTING_HOLES = {"H1", "H2", "H3", "H4"}
EDGE_INSET_MM = 0.55
PAD_CLR_MM = 0.28
HOLE_KEEPOUT_R_MM = 3.30
MAX_PASSES = 8


def find_kicad_cli() -> str:
    found = shutil.which("kicad-cli")
    for cand in (
        Path(found) if found else None,
        Path(r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe"),
        Path(r"C:\Program Files\KiCad\8.0\bin\kicad-cli.exe"),
    ):
        if cand and cand.exists():
            return str(cand)
    raise RuntimeError("kicad-cli not found. Install KiCad 9.0 or add it to PATH.")


def v2mm(x: float, y: float) -> pcbnew.VECTOR2I:
    return pcbnew.VECTOR2I(int(pcbnew.FromMM(x)), int(pcbnew.FromMM(y)))


def get_pos_mm(item: Any) -> tuple[float, float]:
    pos = item.GetPosition()
    return float(pcbnew.ToMM(pos.x)), float(pcbnew.ToMM(pos.y))


def set_pos_mm(item: Any, x: float, y: float) -> None:
    item.SetPosition(v2mm(x, y))


def get_angle_deg(txt: Any) -> float:
    if hasattr(txt, "GetTextAngleDegrees"):
        return float(txt.GetTextAngleDegrees())
    ang = txt.GetTextAngle()
    return float(ang.AsDegrees()) if hasattr(ang, "AsDegrees") else float(ang) / 10.0


def set_angle_deg(txt: Any, deg: float) -> None:
    if hasattr(txt, "SetTextAngleDegrees"):
        txt.SetTextAngleDegrees(deg)
    elif hasattr(pcbnew, "EDA_ANGLE"):
        txt.SetTextAngle(pcbnew.EDA_ANGLE(deg, pcbnew.DEGREES_T))
    else:
        txt.SetTextAngle(int(round(deg * 10.0)))


def get_text_size_mm(txt: Any) -> tuple[float, float, float]:
    sz = txt.GetTextSize()
    th = txt.GetTextThickness()
    return float(pcbnew.ToMM(sz.x)), float(pcbnew.ToMM(sz.y)), float(pcbnew.ToMM(th))


def set_text_size_mm(txt: Any, w_mm: float, h_mm: float, th_mm: float) -> None:
    txt.SetTextSize(v2mm(w_mm, h_mm))
    txt.SetTextThickness(int(pcbnew.FromMM(th_mm)))


def get_bbox_mm(item: Any) -> tuple[float, float, float, float]:
    bb = item.GetBoundingBox()
    x0 = float(pcbnew.ToMM(bb.GetX()))
    y0 = float(pcbnew.ToMM(bb.GetY()))
    return (
        x0,
        y0,
        x0 + float(pcbnew.ToMM(bb.GetWidth())),
        y0 + float(pcbnew.ToMM(bb.GetHeight())),
    )


def get_uuid(item: Any) -> str:
    u = getattr(item, "m_Uuid", None)
    if u is not None and hasattr(u, "AsString"):
        return str(u.AsString()).lower()
    return ""


def is_visible(item: Any) -> bool:
    return bool(item.IsVisible()) if hasattr(item, "IsVisible") else True


def get_silk_layer_ids(board: pcbnew.BOARD) -> tuple[int, int]:
    f_silk = board.GetLayerID("F.Silkscreen")
    if f_silk < 0:
        f_silk = pcbnew.F_SilkS
    b_silk = board.GetLayerID("B.Silkscreen")
    if b_silk < 0:
        b_silk = pcbnew.B_SilkS
    return int(f_silk), int(b_silk)


def get_edge_bbox_mm(board: pcbnew.BOARD) -> tuple[float, float, float, float]:
    xs: list[float] = []
    ys: list[float] = []
    for d in board.GetDrawings():
        if d.GetLayer() == pcbnew.Edge_Cuts:
            s, e = d.GetStart(), d.GetEnd()
            xs.extend([float(pcbnew.ToMM(s.x)), float(pcbnew.ToMM(e.x))])
            ys.extend([float(pcbnew.ToMM(s.y)), float(pcbnew.ToMM(e.y))])
    if xs and ys:
        return min(xs), min(ys), max(xs), max(ys)
    bb = board.GetBoardEdgesBoundingBox()
    x0 = float(pcbnew.ToMM(bb.GetX())) + 0.075
    y0 = float(pcbnew.ToMM(bb.GetY())) + 0.075
    return (
        x0,
        y0,
        x0 + float(pcbnew.ToMM(bb.GetWidth())) - 0.15,
        y0 + float(pcbnew.ToMM(bb.GetHeight())) - 0.15,
    )


def boxes_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    pad: float = 0.0,
) -> bool:
    return not (
        a[2] + pad <= b[0]
        or b[2] + pad <= a[0]
        or a[3] + pad <= b[1]
        or b[3] + pad <= a[1]
    )


def box_dist_to_point(b: tuple[float, float, float, float], px: float, py: float) -> float:
    dx = max(b[0] - px, 0.0, px - b[2])
    dy = max(b[1] - py, 0.0, py - b[3])
    return math.hypot(dx, dy)


def run_drc(kcli: str, pcb_path: Path, parity: bool = True) -> dict[str, Any]:
    cmd = [kcli, "pcb", "drc"]
    if parity:
        cmd.append("--schematic-parity")
    with tempfile.TemporaryDirectory() as td:
        out_json = Path(td) / "drc.json"
        cmd.extend(["--format", "json", "--severity-all", "-o", str(out_json), str(pcb_path)])
        subprocess.run(cmd, capture_output=True, text=True)
        if not out_json.exists():
            raise RuntimeError(f"kicad-cli failed to produce DRC JSON for {pcb_path}")
        data = json.loads(out_json.read_text(encoding="utf-8"))
    vlist = data.get("violations", [])
    errs = [v for v in vlist if str(v.get("severity", "")).lower() == "error"]
    warns = [v for v in vlist if str(v.get("severity", "")).lower() == "warning"]
    unconn = data.get("unconnected_items", [])
    par_errs = [
        p
        for p in data.get("schematic_parity", [])
        if str(p.get("severity", "error")).lower() == "error"
    ]
    return {
        "errors": errs,
        "warnings": warns,
        "unconnected": unconn,
        "parity_errors": par_errs,
        "warn_counts": dict(Counter(v.get("type", "unknown") for v in warns)),
    }


def index_board_silk(board: pcbnew.BOARD) -> dict[str, Any]:
    f_silk, b_silk = get_silk_layer_ids(board)
    silk_side = {f_silk: "F", b_silk: "B"}

    all_silk: list[dict[str, Any]] = []
    by_uuid: dict[str, dict[str, Any]] = {}
    ref_map: dict[str, dict[str, Any]] = {}
    val_map: dict[str, dict[str, Any]] = {}
    pad_boxes: dict[str, list[tuple[float, float, float, float]]] = {"F": [], "B": []}
    via_boxes: list[tuple[float, float, float, float]] = []
    hole_keepouts: list[tuple[float, float, float]] = []

    def add_silk(rec: dict[str, Any]) -> None:
        idx = len(all_silk)
        rec["idx"] = idx
        all_silk.append(rec)
        if rec["uuid"]:
            by_uuid[rec["uuid"]] = rec

    for fp in board.GetFootprints():
        ref = fp.GetReference()
        fpos = get_pos_mm(fp)
        if ref in MOUNTING_HOLES:
            hole_keepouts.append((fpos[0], fpos[1], HOLE_KEEPOUT_R_MM))
            continue

        for pad in fp.Pads():
            bb = get_bbox_mm(pad)
            if pad.IsOnLayer(pcbnew.F_Cu) or pad.IsOnLayer(pcbnew.F_Mask):
                pad_boxes["F"].append(bb)
            if pad.IsOnLayer(pcbnew.B_Cu) or pad.IsOnLayer(pcbnew.B_Mask):
                pad_boxes["B"].append(bb)

        # Footprint fields (Reference, Value, etc.)
        seen_field_uuids: set[str] = set()
        field_candidates: list[tuple[str, Any]] = [("ref", fp.Reference()), ("val", fp.Value())]
        if hasattr(fp, "GetFields"):
            try:
                for fld in fp.GetFields():
                    field_candidates.append(("field", fld))
            except Exception:
                pass

        for kind, fld in field_candidates:
            u = get_uuid(fld)
            if u and u in seen_field_uuids:
                continue
            if u:
                seen_field_uuids.add(u)
            lyr = int(fld.GetLayer())
            if lyr not in silk_side or not is_visible(fld):
                continue
            txt_val = fld.GetText() if hasattr(fld, "GetText") else ""
            if not str(txt_val).strip():
                continue
            rec = {
                "obj": fld,
                "uuid": u,
                "side": silk_side[lyr],
                "movable": True,
                "kind": kind,
                "owner": ref,
                "label": f"{ref}.{kind}('{txt_val}')",
                "bbox": get_bbox_mm(fld),
                "pos": get_pos_mm(fld),
                "angle": get_angle_deg(fld),
                "size": get_text_size_mm(fld),
            }
            add_silk(rec)
            if kind == "ref":
                ref_map[ref] = rec
            elif kind == "val":
                val_map[ref] = rec

        # Footprint graphics
        for g in fp.GraphicalItems():
            lyr = int(g.GetLayer())
            if lyr not in silk_side or not is_visible(g):
                continue
            cls = g.GetClass()
            u = get_uuid(g)
            if u and u in by_uuid:
                continue
            if cls in ("PCB_TEXT", "PCB_TEXTBOX"):
                txt_val = g.GetText() if hasattr(g, "GetText") else ""
                if not str(txt_val).strip():
                    continue
                add_silk(
                    {
                        "obj": g,
                        "uuid": u,
                        "side": silk_side[lyr],
                        "movable": True,
                        "kind": "fp_text",
                        "owner": ref,
                        "label": f"{ref}.text('{txt_val}')",
                        "bbox": get_bbox_mm(g),
                        "pos": get_pos_mm(g),
                        "angle": get_angle_deg(g),
                        "size": get_text_size_mm(g),
                    }
                )
            else:
                add_silk(
                    {
                        "obj": g,
                        "uuid": u,
                        "side": silk_side[lyr],
                        "movable": False,
                        "kind": "fp_gfx",
                        "owner": ref,
                        "label": f"{ref}.{cls}",
                        "bbox": get_bbox_mm(g),
                    }
                )

    # Board-level silkscreen drawings / text
    for d in board.GetDrawings():
        lyr = int(d.GetLayer())
        if lyr not in silk_side or not is_visible(d):
            continue
        cls = d.GetClass()
        u = get_uuid(d)
        if u and u in by_uuid:
            continue
        if cls in ("PCB_TEXT", "PCB_TEXTBOX"):
            txt_val = d.GetText() if hasattr(d, "GetText") else ""
            if not str(txt_val).strip():
                continue
            add_silk(
                {
                    "obj": d,
                    "uuid": u,
                    "side": silk_side[lyr],
                    "movable": True,
                    "kind": "board_text",
                    "owner": "BOARD",
                    "label": f"BOARD.text('{txt_val}')",
                    "bbox": get_bbox_mm(d),
                    "pos": get_pos_mm(d),
                    "angle": get_angle_deg(d),
                    "size": get_text_size_mm(d),
                }
            )
        else:
            add_silk(
                {
                    "obj": d,
                    "uuid": u,
                    "side": silk_side[lyr],
                    "movable": False,
                    "kind": "board_gfx",
                    "owner": "BOARD",
                    "label": f"BOARD.{cls}",
                    "bbox": get_bbox_mm(d),
                }
            )

    for trk in board.GetTracks():
        if trk.GetClass() == "PCB_VIA":
            vx, vy = get_pos_mm(trk)
            vr = float(pcbnew.ToMM(trk.GetWidth(pcbnew.F_Cu))) * 0.5
            via_boxes.append((vx - vr, vy - vr, vx + vr, vy + vr))

    return {
        "all_silk": all_silk,
        "by_uuid": by_uuid,
        "ref_map": ref_map,
        "val_map": val_map,
        "pad_boxes": pad_boxes,
        "via_boxes": via_boxes,
        "hole_keepouts": hole_keepouts,
        "edge": get_edge_bbox_mm(board),
    }


def resolve_drc_item(item_dict: dict[str, Any], idx_data: dict[str, Any]) -> dict[str, Any] | None:
    u = str(item_dict.get("uuid") or "").lower()
    if u and u in idx_data["by_uuid"]:
        return idx_data["by_uuid"][u]

    desc = str(item_dict.get("description") or "")
    m_ref = re.search(r"Reference field of\s+([^\s,]+)", desc)
    if m_ref and m_ref.group(1) in idx_data["ref_map"]:
        return idx_data["ref_map"][m_ref.group(1)]

    m_val = re.search(r"Value field of\s+([^\s,]+)", desc)
    if m_val and m_val.group(1) in idx_data["val_map"]:
        return idx_data["val_map"][m_val.group(1)]

    pos = item_dict.get("pos") or {}
    if "x" in pos and "y" in pos:
        px, py = float(pos["x"]), float(pos["y"])
        best: dict[str, Any] | None = None
        best_d = 2.0
        for rec in idx_data["all_silk"]:
            d = box_dist_to_point(rec["bbox"], px, py)
            if d < best_d:
                best_d = d
                best = rec
        return best
    return None


def pick_move_target(recs: list[dict[str, Any]], already_moved: set[int]) -> dict[str, Any] | None:
    movable = [r for r in recs if r and r["movable"]]
    if not movable:
        return None
    # Prefer moving Value -> fp_text -> Reference -> board_text; avoid moving same item twice if avoidable
    prio = {"val": 0, "fp_text": 1, "ref": 2, "board_text": 3, "field": 1}
    movable.sort(key=lambda r: (1 if r["idx"] in already_moved else 0, prio.get(r["kind"], 5), r["idx"]))
    return movable[0]


def find_clean_placement(
    rec: dict[str, Any],
    anchor: tuple[float, float],
    orig_angle: float,
    orig_size: tuple[float, float, float],
    idx_data: dict[str, Any],
    silk_pad_mm: float,
    allow_rotate: bool,
    allow_shrink: bool,
    max_radius_mm: float,
) -> tuple[float, float, float, tuple[float, float, float]] | None:
    obj = rec["obj"]
    side = rec["side"]
    ex0, ey0, ex1, ey1 = idx_data["edge"]
    min_x, min_y = ex0 + EDGE_INSET_MM, ey0 + EDGE_INSET_MM
    max_x, max_y = ex1 - EDGE_INSET_MM, ey1 - EDGE_INSET_MM

    other_silk = [r["bbox"] for r in idx_data["all_silk"] if r["idx"] != rec["idx"] and r["side"] == side]
    pads = idx_data["pad_boxes"][side]
    vias = idx_data["via_boxes"]
    holes = idx_data["hole_keepouts"]

    orig_w, orig_h, orig_th = orig_size
    size_modes: list[tuple[float, float, float]] = [(orig_w, orig_h, orig_th)]
    if allow_shrink and (orig_h > 0.86 or orig_w > 0.86):
        size_modes.append((min(orig_w, 0.85), min(orig_h, 0.85), min(orig_th, 0.15)))

    angles = [orig_angle]
    if allow_rotate:
        alt_ang = (orig_angle + 90.0) % 180.0
        if abs(alt_ang - (orig_angle % 180.0)) > 1.0:
            angles.append(alt_ang)

    # Pre-generate outward offset points sorted by Euclidean distance
    step = 0.25 if max_radius_mm <= 9.0 else 0.50
    limit = int(math.ceil(max_radius_mm / step))
    offsets: list[tuple[float, float, float]] = []
    for iy in range(-limit, limit + 1):
        dy = iy * step
        for ix in range(-limit, limit + 1):
            dx = ix * step
            d = math.hypot(dx, dy)
            if 0.24 <= d <= max_radius_mm:
                offsets.append((d, dx, dy))
    offsets.sort(key=lambda t: t[0])

    saved_pos = get_pos_mm(obj)
    saved_ang = get_angle_deg(obj)
    saved_sz = get_text_size_mm(obj)
    ax, ay = anchor

    def restore() -> None:
        set_pos_mm(obj, saved_pos[0], saved_pos[1])
        set_angle_deg(obj, saved_ang)
        set_text_size_mm(obj, saved_sz[0], saved_sz[1], saved_sz[2])

    best_hit: tuple[float, float, float, float, tuple[float, float, float]] | None = None

    for sz in size_modes:
        set_text_size_mm(obj, sz[0], sz[1], sz[2])
        for ang in angles:
            set_angle_deg(obj, ang)
            set_pos_mm(obj, ax, ay)
            base_bb = get_bbox_mm(obj)

            for d, dx, dy in offsets:
                cand_bb = (base_bb[0] + dx, base_bb[1] + dy, base_bb[2] + dx, base_bb[3] + dy)
                if cand_bb[0] < min_x or cand_bb[1] < min_y or cand_bb[2] > max_x or cand_bb[3] > max_y:
                    continue

                bad = False
                for hx, hy, hr in holes:
                    if box_dist_to_point(cand_bb, hx, hy) < hr:
                        bad = True
                        break
                if bad:
                    continue
                for pb in pads:
                    if boxes_overlap(cand_bb, pb, PAD_CLR_MM):
                        bad = True
                        break
                if bad:
                    continue
                for sb in other_silk:
                    if boxes_overlap(cand_bb, sb, silk_pad_mm):
                        bad = True
                        break
                if bad:
                    continue

                # Prefer avoiding vias (soft penalty of +2.5 mm effective distance)
                via_pen = 0.0
                for vb in vias:
                    if boxes_overlap(cand_bb, vb, 0.15):
                        via_pen = 2.5
                        break
                score = d + via_pen
                if best_hit is None or score < best_hit[0]:
                    best_hit = (score, ax + dx, ay + dy, ang, sz)
                if via_pen == 0.0:
                    restore()
                    return (ax + dx, ay + dy, ang, sz)
                if best_hit is not None and d > best_hit[0]:
                    break

            if best_hit is not None:
                restore()
                return (best_hit[1], best_hit[2], best_hit[3], best_hit[4])

    restore()
    return None


def clean_board(kcli: str, label: str, pcb_path: Path) -> bool:
    if not pcb_path.exists():
        raise FileNotFoundError(f"Missing PCB file: {pcb_path}")

    orig_bytes = pcb_path.read_bytes()
    drc_init = run_drc(kcli, pcb_path, parity=True)
    init_warns = drc_init["warn_counts"]
    print("=" * 78)
    print(f"CLEANING {label}: {pcb_path.relative_to(ROOT)}")
    print(f"  Initial DRC : errors={len(drc_init['errors'])}, unconnected={len(drc_init['unconnected'])}, "
          f"parity={len(drc_init['parity_errors'])}, warnings={len(drc_init['warnings'])} {init_warns}")

    if not drc_init["warnings"]:
        print("  Already at 0 warnings -- nothing to change.")
        return True

    # Log initial silkscreen warnings
    for w in drc_init["warnings"]:
        if w.get("type") in SILK_WARN_TYPES:
            items_txt = [it.get("description", "") for it in w.get("items", [])]
            print(f"    - [{w.get('type')}] {w.get('description')} | {items_txt}")

    orig_anchors: dict[str, tuple[tuple[float, float], float, tuple[float, float, float]]] = {}
    total_moves = 0
    unfixable_msgs: list[str] = []

    cur_drc = drc_init
    for it_num in range(1, MAX_PASSES + 1):
        silk_warns = [w for w in cur_drc["warnings"] if w.get("type") in SILK_WARN_TYPES]
        if not silk_warns:
            break

        board = pcbnew.LoadBoard(str(pcb_path))
        idx_data = index_board_silk(board)

        # Save true initial anchors on pass 1 so iterative nudges stay near home
        if it_num == 1:
            for rec in idx_data["all_silk"]:
                if rec["movable"] and rec["uuid"]:
                    orig_anchors[rec["uuid"]] = (rec["pos"], rec["angle"], rec["size"])

        silk_pad = 0.25 + (it_num - 1) * 0.15
        allow_rot = it_num >= 2
        allow_shrink = it_num >= 3
        max_rad = 6.0 if it_num <= 2 else (10.0 if it_num <= 4 else 16.0)

        moved_this_pass: set[int] = set()
        unfixable_msgs = []
        pass_moves = 0

        for w in silk_warns:
            resolved = [resolve_drc_item(it, idx_data) for it in w.get("items", [])]
            target = pick_move_target([r for r in resolved if r is not None], moved_this_pass)
            if target is None:
                descs = [it.get("description", "") for it in w.get("items", [])]
                unfixable_msgs.append(f"[{w.get('type')}] non-text overlap: {descs}")
                continue
            if target["idx"] in moved_this_pass:
                continue

            anchor, orig_ang, orig_sz = orig_anchors.get(
                target["uuid"], (target["pos"], target["angle"], target["size"])
            )
            placed = find_clean_placement(
                target,
                anchor=anchor,
                orig_angle=orig_ang,
                orig_size=orig_sz,
                idx_data=idx_data,
                silk_pad_mm=silk_pad,
                allow_rotate=allow_rot,
                allow_shrink=allow_shrink,
                max_radius_mm=max_rad,
            )
            if placed is None:
                unfixable_msgs.append(f"[{w.get('type')}] no clean slot <= {max_rad:.1f}mm for {target['label']}")
                continue

            nx, ny, nang, nsz = placed
            obj = target["obj"]
            set_pos_mm(obj, nx, ny)
            set_angle_deg(obj, nang)
            set_text_size_mm(obj, nsz[0], nsz[1], nsz[2])
            target["bbox"] = get_bbox_mm(obj)
            target["pos"] = (nx, ny)
            moved_this_pass.add(target["idx"])
            pass_moves += 1
            total_moves += 1
            print(
                f"  [Pass {it_num}] Moved {target['label']} -> ({nx:.2f}, {ny:.2f}) mm, "
                f"rot={nang:.0f} deg, h={nsz[1]:.2f} mm"
            )

        if pass_moves == 0:
            if it_num >= 5:
                break
            continue

        pcbnew.SaveBoard(str(pcb_path), board)
        cur_drc = run_drc(kcli, pcb_path, parity=False)
        print(
            f"  [Pass {it_num}] Result: warnings={len(cur_drc['warnings'])} "
            f"{cur_drc['warn_counts']}, errors={len(cur_drc['errors'])}"
        )

    # Full final verification with schematic parity
    final_drc = run_drc(kcli, pcb_path, parity=True)
    if (
        len(final_drc["errors"]) > 0
        or len(final_drc["unconnected"]) > 0
        or len(final_drc["parity_errors"]) > 0
    ):
        pcb_path.write_bytes(orig_bytes)
        print("  ROLLBACK: Non-silkscreen DRC/parity regression detected; restored original PCB.")
        return False

    print(
        f"  Final DRC   : errors={len(final_drc['errors'])}, unconnected={len(final_drc['unconnected'])}, "
        f"parity={len(final_drc['parity_errors'])}, warnings={len(final_drc['warnings'])} "
        f"{final_drc['warn_counts']} (total moves={total_moves})"
    )
    if unfixable_msgs:
        for msg in unfixable_msgs:
            print(f"    ! {msg}")
    return len(final_drc["errors"]) == 0 and len(final_drc["warnings"]) == 0


def main() -> int:
    kcli = find_kicad_cli()
    all_zero = True
    for label, pcb_path in PCBS:
        ok = clean_board(kcli, label, pcb_path)
        all_zero = all_zero and ok

    print("=" * 78)
    print("RUNNING UPDATED GATE G5 DUAL-BOARD AUDIT...")
    print("=" * 78)
    if G5_SCRIPT.exists():
        proc = subprocess.run([sys.executable, "-u", str(G5_SCRIPT)])
        return proc.returncode if all_zero else 1
    return 0 if all_zero else 1


if __name__ == "__main__":
    sys.exit(main())