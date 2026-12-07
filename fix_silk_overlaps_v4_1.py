#!/usr/bin/env python3
"""
fix_silk_overlaps_v4_1.py

Automatically repositions Reference silkscreen labels that overlap silkscreen
graphics on phonic_aegis_v4_1.kicad_pcb (U_DRV1..U_DRV4, J_PWR1, U_AFE1).

Works both:
  1. Inside KiCad PCB Editor -> Scripting Console:
       exec(open(r"fix_silk_overlaps_v4_1.py").read())
  2. Standalone from KiCad Command Prompt / terminal:
       python fix_silk_overlaps_v4_1.py path/to/phonic_aegis_v4_1.kicad_pcb
"""

import argparse
import os
import shutil
import sys
import pcbnew

DEFAULT_PCB = "phonic_aegis_v4_1.kicad_pcb"
TARGET_REFS = ["U_DRV1", "U_DRV2", "U_DRV3", "U_DRV4", "J_PWR1", "U_AFE1"]

CLEARANCE_MM = 0.35
EDGE_MARGIN_MM = 0.60
MIN_STEP_MM = 0.25
MAX_OFFSET_MM = 8.0


def mm(val):
    return pcbnew.FromMM(val)


def to_mm(val):
    return pcbnew.ToMM(val)


def make_pt(x, y):
    if hasattr(pcbnew, "VECTOR2I"):
        return pcbnew.VECTOR2I(int(x), int(y))
    return pcbnew.wxPoint(int(x), int(y))


def set_text_angle_deg(field, deg):
    if hasattr(pcbnew, "EDA_ANGLE"):
        field.SetTextAngle(pcbnew.EDA_ANGLE(deg, pcbnew.DEGREES_T))
    else:
        field.SetTextAngle(int(deg * 10))


def box_to_rect(box):
    """Convert KiCad BOX2I / EDA_RECT to (x0, y0, x1, y1) in internal units."""
    x0 = box.GetLeft()
    y0 = box.GetTop()
    x1 = box.GetRight()
    y1 = box.GetBottom()
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def inflate(rect, pad):
    return (rect[0] - pad, rect[1] - pad, rect[2] + pad, rect[3] + pad)


def intersects(a, b):
    return not (a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3])


def inside(inner, outer):
    return (
        inner[0] >= outer[0]
        and inner[1] >= outer[1]
        and inner[2] <= outer[2]
        and inner[3] <= outer[3]
    )


def get_board_edge_rect(board):
    """Return board outline (x0, y0, x1, y1) in internal units, or None."""
    if hasattr(board, "GetBoardEdgesBoundingBox"):
        edge_box = board.GetBoardEdgesBoundingBox()
        if edge_box.GetWidth() > 0 and edge_box.GetHeight() > 0:
            return box_to_rect(edge_box)

    # Fallback: compute union bbox of Edge.Cuts drawings
    rects = []
    for item in board.GetDrawings():
        if item.GetLayer() == pcbnew.Edge_Cuts:
            r = box_to_rect(item.GetBoundingBox())
            if r[2] > r[0] or r[3] > r[1]:
                rects.append(r)
    if not rects:
        return None
    return (
        min(r[0] for r in rects),
        min(r[1] for r in rects),
        max(r[2] for r in rects),
        max(r[3] for r in rects),
    )


def get_fp_body_rect(fp):
    """Return footprint body bounding box excluding text where supported."""
    try:
        return box_to_rect(fp.GetBoundingBox(False, False))
    except TypeError:
        return box_to_rect(fp.GetBoundingBox())


def collect_obstacles(board, silk_layer, exclude_ref_item):
    """Collect silkscreen graphics, silkscreen text, and solder-mask pad openings."""
    obstacles = []
    mask_layer = pcbnew.F_Mask if silk_layer == pcbnew.F_SilkS else pcbnew.B_Mask

    for item in board.GetDrawings():
        if item.GetLayer() == silk_layer:
            r = box_to_rect(item.GetBoundingBox())
            if r[2] > r[0] and r[3] > r[1]:
                obstacles.append(r)

    for fp in board.GetFootprints():
        for g in fp.GraphicalItems():
            if g.GetLayer() == silk_layer:
                r = box_to_rect(g.GetBoundingBox())
                if r[2] > r[0] and r[3] > r[1]:
                    obstacles.append(r)

        for field_getter in (fp.Reference, fp.Value):
            try:
                fld = field_getter()
            except Exception:
                continue
            if fld is None or fld == exclude_ref_item:
                continue
            if fld.IsVisible() and fld.GetLayer() == silk_layer:
                r = box_to_rect(fld.GetBoundingBox())
                if r[2] > r[0] and r[3] > r[1]:
                    obstacles.append(r)

        for pad in fp.Pads():
            if pad.IsOnLayer(mask_layer):
                r = box_to_rect(pad.GetBoundingBox())
                if r[2] > r[0] and r[3] > r[1]:
                    obstacles.append(r)

    return obstacles


def candidate_positions(fp, ref_field):
    """Generate candidate (x, y, angle_deg, label) positions around the footprint."""
    body = get_fp_body_rect(fp)
    bx0, by0, bx1, by1 = body
    bcx = (bx0 + bx1) // 2
    bcy = (by0 + by1) // 2

    ref_rect = box_to_rect(ref_field.GetBoundingBox())
    rw = max(ref_rect[2] - ref_rect[0], mm(1.5))
    rh = max(ref_rect[3] - ref_rect[1], mm(1.0))

    half_h_horiz = rh // 2
    half_w_horiz = rw // 2
    half_w_vert = rh // 2
    half_h_vert = rw // 2

    step = mm(MIN_STEP_MM)
    max_off = mm(MAX_OFFSET_MM)
    gap0 = mm(0.6)

    offsets = list(range(gap0, max_off + 1, step))
    lateral_shifts = [0, mm(-1.5), mm(1.5), mm(-3.0), mm(3.0), mm(-5.0), mm(5.0)]

    for off in offsets:
        for lat in lateral_shifts:
            yield (bcx + lat, by0 - off - half_h_horiz, 0.0, f"top +{to_mm(off):.2f}mm")
            yield (bcx + lat, by1 + off + half_h_horiz, 0.0, f"bottom +{to_mm(off):.2f}mm")
            yield (bx0 - off - half_w_horiz, bcy + lat, 0.0, f"left +{to_mm(off):.2f}mm")
            yield (bx1 + off + half_w_horiz, bcy + lat, 0.0, f"right +{to_mm(off):.2f}mm")

    for off in offsets:
        for lat in lateral_shifts:
            yield (bx0 - off - half_w_vert, bcy + lat, 90.0, f"left-90 +{to_mm(off):.2f}mm")
            yield (bx1 + off + half_w_vert, bcy + lat, 90.0, f"right-90 +{to_mm(off):.2f}mm")
            yield (bcx + lat, by0 - off - half_h_vert, 90.0, f"top-90 +{to_mm(off):.2f}mm")
            yield (bcx + lat, by1 + off + half_h_vert, 90.0, f"bottom-90 +{to_mm(off):.2f}mm")


def fix_silk_overlaps(board, targets=TARGET_REFS, clearance_mm=CLEARANCE_MM):
    """Reposition Reference silkscreen fields for target footprints."""
    if board is None or not hasattr(board, "GetFootprints"):
        raise TypeError(
            f"Expected a KiCad BOARD object, got {type(board).__name__}. "
            "Close and reopen the PCB Editor (or run from KiCad Command Prompt) and try again."
        )

    edge_rect = get_board_edge_rect(board)
    board_inner = inflate(edge_rect, -mm(EDGE_MARGIN_MM)) if edge_rect else None

    fp_by_ref = {fp.GetReference(): fp for fp in board.GetFootprints()}
    clear_iu = mm(clearance_mm)
    moved_count = 0

    for ref_name in targets:
        fp = fp_by_ref.get(ref_name)
        if fp is None:
            print(f"[SKIP] {ref_name}: footprint not found on board.")
            continue

        ref = fp.Reference()
        silk_layer = ref.GetLayer()
        orig_pos = ref.GetPosition()
        orig_angle = ref.GetTextAngle()

        obstacles = collect_obstacles(board, silk_layer, exclude_ref_item=ref)
        inflated_obs = [inflate(o, clear_iu) for o in obstacles]

        placed = False
        for cx, cy, ang_deg, desc in candidate_positions(fp, ref):
            ref.SetPosition(make_pt(cx, cy))
            set_text_angle_deg(ref, ang_deg)
            ref.SetKeepUpright(True)

            test_rect = box_to_rect(ref.GetBoundingBox())

            if board_inner is not None and not inside(test_rect, board_inner):
                continue

            if any(intersects(test_rect, obs) for obs in inflated_obs):
                continue

            print(
                f"[MOVED] {ref_name:7s}: "
                f"({to_mm(orig_pos.x):7.3f}, {to_mm(orig_pos.y):7.3f}) -> "
                f"({to_mm(cx):7.3f}, {to_mm(cy):7.3f}) mm  "
                f"[rot={ang_deg:4.0f} deg, {desc}]"
            )
            moved_count += 1
            placed = True
            break

        if not placed:
            ref.SetPosition(orig_pos)
            ref.SetTextAngle(orig_angle)
            print(
                f"[WARN]  {ref_name:7s}: no clear slot found within {MAX_OFFSET_MM:.1f} mm; "
                "left unchanged (try shrinking ref text size or moving manually)."
            )

    return moved_count


def main():
    # 1) GUI Scripting Console mode: always use the open board directly
    gui_board = None
    try:
        candidate = pcbnew.GetBoard()
        if candidate is not None:
            if hasattr(candidate, "GetFootprints"):
                gui_board = candidate
            else:
                print(
                    f"ERROR: pcbnew.GetBoard() returned unwrapped {type(candidate).__name__}.\n"
                    "The console's SWIG session is stale (often after a prior LoadBoard() call).\n"
                    "Fix: close and reopen PCB Editor, or run this script from KiCad Command Prompt."
                )
                return
    except Exception:
        gui_board = None

    if gui_board is not None:
        print("Running inside KiCad GUI on currently open board...")
        moved = fix_silk_overlaps(gui_board)
        pcbnew.Refresh()
        print(
            f"\nDone: moved {moved}/{len(TARGET_REFS)} reference designator(s). "
            "Press Ctrl+S to save and re-run DRC."
        )
        return

    # 2) Standalone CLI mode
    parser = argparse.ArgumentParser(
        description="Fix KiCad silkscreen-over-graphics DRC warnings for target references."
    )
    parser.add_argument(
        "pcb",
        nargs="?",
        default=DEFAULT_PCB,
        help=f"Path to .kicad_pcb file (default: {DEFAULT_PCB})",
    )
    parser.add_argument(
        "--no-backup",
        action="store_true",
        help="Skip creating a .bak backup before overwriting the PCB file.",
    )
    args = parser.parse_args()

    pcb_path = os.path.abspath(args.pcb)
    if not os.path.isfile(pcb_path):
        print(f"ERROR: PCB file not found: {pcb_path}")
        sys.exit(1)

    if not args.no_backup:
        bak_path = pcb_path + ".bak"
        shutil.copy2(pcb_path, bak_path)
        print(f"Backup created: {bak_path}")

    board = pcbnew.LoadBoard(pcb_path)
    moved = fix_silk_overlaps(board)
    pcbnew.SaveBoard(pcb_path, board)
    print(f"\nSaved {pcb_path} ({moved}/{len(TARGET_REFS)} reference(s) moved).")


if __name__ == "__main__":
    main()