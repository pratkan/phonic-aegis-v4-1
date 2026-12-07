import os
import sys
import math
import heapq
import pcbnew

# =============================================================================
# PHONIC AEGIS v4.5 FINAL — Placement, DRC Cleanup, GND Fanout, Multi-Grid
# 2-Layer Rip-up/Reroute Autorouter, Copper Pour, Silkscreen Resolver, and
# Pre-Save DRC & Connectivity Invariant Audit (KiCad 7 / 8 / 9 compatible)
# =============================================================================

ORIGIN_X, ORIGIN_Y = 59.01, 33.63
EDGE_MARGIN, ZONE_INSET = 4.0, 0.50
TCT_GAP, COMP_GAP, BLOCK_GAP = 0.80, 2.60, 6.00

# Standard 44-pin DevKit row pitch (25.40 mm = 1.00 inch) perpendicular to pins.
# Set to None to preserve existing perpendicular separation.
MCU_ROW_PITCH_MM = 25.40

# Routing & Via parameters (KiCad Default clearance = 0.20 mm, hole-to-hole = 0.2495 mm)
RIPUP_EXISTING_ROUTES = True
RUN_AUTOROUTER = True
ROUTE_GRID_MM = 0.50
FINE_ROUTE_GRID_MM = 0.25       # Automatic fallback grid for tight pin escapes
MAX_RIPUP_ROUNDS = 3            # Targeted signal rip-up-and-reroute rounds
BASE_CLEARANCE_MM = 0.24        # > 0.20 mm DRC clearance rule
EDGE_COPPER_CLR_MM = 0.55       # Keeps wide 1.85 mm traces safely inside Edge.Cuts
HOLE_TO_HOLE_CLR_MM = 0.32      # > 0.2495 mm board setup hole-to-hole constraint

VIA_DIA_MM, VIA_DRILL_MM = 0.60, 0.30
PWR_12V_VIA_DIA_MM, PWR_12V_VIA_DRILL_MM = 0.80, 0.40
PWR_12V_PREF_WIDTH_MM = 1.85    # Strictly > 1.8000 mm PWR_12V_CURRENT rule
PWR_12V_MIN_WIDTH_MM = 1.805    # Hard floor — never drops below 1.8000 mm
GND_STUB_W_MM = 0.30

# Silkscreen styling
SILK_SIZE_MM, SILK_THICK_MM = 0.80, 0.15
SILK_SMALL_SIZE_MM, SILK_SMALL_THICK_MM = 0.65, 0.13
SILK_PAD_CLR_MM = 0.25
SILK_GFX_CLR_MM = 0.22


# =============================================================================
# GEOMETRY & KICAD API UTILITIES
# =============================================================================

def pt_mm(x, y):
    return pcbnew.VECTOR2I(pcbnew.FromMM(float(x)), pcbnew.FromMM(float(y)))


def box_to_mm(bb):
    return (
        pcbnew.ToMM(bb.GetLeft()),
        pcbnew.ToMM(bb.GetTop()),
        pcbnew.ToMM(bb.GetRight()),
        pcbnew.ToMM(bb.GetBottom()),
    )


def union_boxes(boxes):
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def get_pad_bbox_mm(pad):
    return box_to_mm(pad.GetBoundingBox())


def get_pad_drill_mm(pad):
    ds = pad.GetDrillSize()
    return max(pcbnew.ToMM(ds.x), pcbnew.ToMM(ds.y))


def get_via_dia_mm(via):
    if hasattr(via, "GetWidth"):
        return pcbnew.ToMM(via.GetWidth())
    if hasattr(via, "GetDiameter"):
        return pcbnew.ToMM(via.GetDiameter())
    return VIA_DIA_MM


def get_via_drill_mm(via):
    if hasattr(via, "GetDrill"):
        return pcbnew.ToMM(via.GetDrill())
    return VIA_DRILL_MM


def get_bbox_mm(fp):
    xs, ys = [], []
    for item in fp.GraphicalItems():
        if item.GetLayer() in (pcbnew.F_CrtYd, pcbnew.B_CrtYd):
            x0, y0, x1, y1 = box_to_mm(item.GetBoundingBox())
            xs += [x0, x1]
            ys += [y0, y1]
    for pad in fp.Pads():
        x0, y0, x1, y1 = get_pad_bbox_mm(pad)
        xs += [x0 - 0.35, x1 + 0.35]
        ys += [y0 - 0.35, y1 + 0.35]
    if not xs:
        x0, y0, x1, y1 = box_to_mm(fp.GetBoundingBox(False, False))
        xs, ys = [x0, x1], [y0, y1]
    return (min(xs), min(ys), max(xs), max(ys))


def boxes_overlap(a, b, margin=0.0):
    return (
        (a[0] - margin) < b[2]
        and (a[2] + margin) > b[0]
        and (a[1] - margin) < b[3]
        and (a[3] + margin) > b[1]
    )


def box_inside(inner, outer, margin=0.0):
    return (
        inner[0] >= outer[0] + margin
        and inner[1] >= outer[1] + margin
        and inner[2] <= outer[2] - margin
        and inner[3] <= outer[3] - margin
    )


def point_to_seg_dist(px, py, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 < 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _orient(ax, ay, bx, by, cx, cy):
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _on_seg(ax, ay, bx, by, px, py):
    return (
        min(ax, bx) - 1e-9 <= px <= max(ax, bx) + 1e-9
        and min(ay, by) - 1e-9 <= py <= max(ay, by) + 1e-9
    )


def segs_intersect(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
    o1 = _orient(ax1, ay1, ax2, ay2, bx1, by1)
    o2 = _orient(ax1, ay1, ax2, ay2, bx2, by2)
    o3 = _orient(bx1, by1, bx2, by2, ax1, ay1)
    o4 = _orient(bx1, by1, bx2, by2, ax2, ay2)
    if (o1 > 0) != (o2 > 0) and (o3 > 0) != (o4 > 0):
        return True
    if abs(o1) < 1e-9 and _on_seg(ax1, ay1, ax2, ay2, bx1, by1):
        return True
    if abs(o2) < 1e-9 and _on_seg(ax1, ay1, ax2, ay2, bx2, by2):
        return True
    if abs(o3) < 1e-9 and _on_seg(bx1, by1, bx2, by2, ax1, ay1):
        return True
    if abs(o4) < 1e-9 and _on_seg(bx1, by1, bx2, by2, ax2, ay2):
        return True
    return False


def seg_to_seg_dist(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
    if segs_intersect(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
        return 0.0
    return min(
        point_to_seg_dist(ax1, ay1, bx1, by1, bx2, by2),
        point_to_seg_dist(ax2, ay2, bx1, by1, bx2, by2),
        point_to_seg_dist(bx1, by1, ax1, ay1, ax2, ay2),
        point_to_seg_dist(bx2, by2, ax1, ay1, ax2, ay2),
    )


def seg_intersects_box(x1, y1, x2, y2, box, inflate=0.0):
    xmin, ymin = box[0] - inflate, box[1] - inflate
    xmax, ymax = box[2] + inflate, box[3] + inflate
    dx, dy = x2 - x1, y2 - y1
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x1 - xmin), (dx, xmax - x1), (-dy, y1 - ymin), (dy, ymax - y1)):
        if abs(p) < 1e-12:
            if q < 0.0:
                return False
        else:
            r = q / p
            if p < 0.0:
                if r > t1:
                    return False
                t0 = max(t0, r)
            else:
                if r < t0:
                    return False
                t1 = min(t1, r)
    return t0 <= t1


def seg_to_box_dist(x1, y1, x2, y2, box):
    if seg_intersects_box(x1, y1, x2, y2, box, 0.0):
        return 0.0
    x0, y0, bx1, by1 = box
    return min(
        seg_to_seg_dist(x1, y1, x2, y2, x0, y0, bx1, y0),
        seg_to_seg_dist(x1, y1, x2, y2, bx1, y0, bx1, by1),
        seg_to_seg_dist(x1, y1, x2, y2, bx1, by1, x0, by1),
        seg_to_seg_dist(x1, y1, x2, y2, x0, by1, x0, y0),
    )


def box_intersects_hollow_circle(box, cx, cy, r, sw, margin=0.0):
    """Exact check: returns True only if box intersects the circle's stroke ring."""
    x0, y0, x1, y1 = box
    near_x = max(x0, min(cx, x1))
    near_y = max(y0, min(cy, y1))
    min_d = math.hypot(cx - near_x, cy - near_y)
    max_d = max(
        math.hypot(cx - x0, cy - y0),
        math.hypot(cx - x1, cy - y0),
        math.hypot(cx - x0, cy - y1),
        math.hypot(cx - x1, cy - y1),
    )
    half = (sw / 2.0) + margin
    outer_r = r + half
    inner_r = max(0.0, r - half)
    return (min_d <= outer_r) and (max_d >= inner_r)


# =============================================================================
# PLACEMENT HELPERS
# =============================================================================

def move_by_mm(fp, dx, dy):
    p = fp.GetPosition()
    fp.SetPosition(pcbnew.VECTOR2I(p.x + pcbnew.FromMM(float(dx)), p.y + pcbnew.FromMM(float(dy))))


def place_tl(fp, tx, ty):
    x0, y0, _, _ = get_bbox_mm(fp)
    move_by_mm(fp, tx - x0, ty - y0)
    return get_bbox_mm(fp)


def place_row(fps, refs, sx, sy, gap=COMP_GAP):
    cx, my = sx, sy
    for r in refs:
        if r in fps:
            _, _, x1, y1 = place_tl(fps[r], cx, sy)
            cx, my = x1 + gap, max(my, y1)
    return (cx - gap if cx > sx else sx), my


def place_col(fps, refs, sx, sy, gap=COMP_GAP):
    mx, cy = sx, sy
    for r in refs:
        if r in fps:
            _, _, x1, y1 = place_tl(fps[r], sx, cy)
            mx, cy = max(mx, x1), y1 + gap
    return mx, (cy - gap if cy > sy else sy)


def _pad_span_mm(fp):
    pts = [(pcbnew.ToMM(p.GetPosition().x), pcbnew.ToMM(p.GetPosition().y)) for p in fp.Pads()]
    if not pts:
        return 0.0, 0.0
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (max(xs) - min(xs)), (max(ys) - min(ys))


def _first_pad_pos_mm(fp):
    pads = list(fp.Pads())
    pad1 = next((p for p in pads if p.GetNumber() == "1"), pads[0] if pads else None)
    if pad1 is None:
        p = fp.GetPosition()
        return pcbnew.ToMM(p.x), pcbnew.ToMM(p.y)
    p = pad1.GetPosition()
    return pcbnew.ToMM(p.x), pcbnew.ToMM(p.y)


def place_mcu_pair(fps, sx, sy, pitch_mm=MCU_ROW_PITCH_MM):
    """
    Places J_MCU_L and J_MCU_R with guaranteed perpendicular row separation.
    Automatically detects horizontal vs. vertical header orientation so the two
    22-pin headers can NEVER overlap along their pin axis.
    """
    has_l = "J_MCU_L" in fps
    has_r = "J_MCU_R" in fps
    if not has_l and not has_r:
        return (sx, sy, sx, sy)
    if has_l and not has_r:
        return place_tl(fps["J_MCU_L"], sx, sy)
    if has_r and not has_l:
        return place_tl(fps["J_MCU_R"], sx, sy)

    fp_l, fp_r = fps["J_MCU_L"], fps["J_MCU_R"]

    lx0, ly0 = _first_pad_pos_mm(fp_l)
    rx0, ry0 = _first_pad_pos_mm(fp_r)
    dx_span, dy_span = _pad_span_mm(fp_l)
    is_horizontal = dx_span >= dy_span

    place_tl(fp_l, sx, sy)
    lx1, ly1 = _first_pad_pos_mm(fp_l)
    rx1, ry1 = _first_pad_pos_mm(fp_r)

    if is_horizontal:
        sep = float(pitch_mm) if pitch_mm is not None else max(4.60, abs(ry0 - ly0))
        target_rx, target_ry = lx1, ly1 + sep
        axis_label = "Y (horizontal headers)"
    else:
        sep = float(pitch_mm) if pitch_mm is not None else max(4.60, abs(rx0 - lx0))
        target_rx, target_ry = lx1 + sep, ly1
        axis_label = "X (vertical headers)"

    move_by_mm(fp_r, target_rx - rx1, target_ry - ry1)

    bb_l = get_bbox_mm(fp_l)
    bb_r = get_bbox_mm(fp_r)
    if boxes_overlap(bb_l, bb_r, margin=0.5):
        raise RuntimeError(f"J_MCU_L and J_MCU_R still overlap after perpendicular placement: {bb_l} vs {bb_r}")

    print(f"[MCU] Placed J_MCU_L and J_MCU_R separated by {sep:.2f} mm along {axis_label}.")
    return union_boxes([bb_l, bb_r])


def layout_all_footprints(fps):
    """Places all 99 Phonic Aegis footprints in clean functional blocks with zero overlaps."""
    placed = set()
    sx = ORIGIN_X + EDGE_MARGIN
    sy = ORIGIN_Y + EDGE_MARGIN

    # -------------------------------------------------------------------------
    # 1. Ultrasonic 4x8 Phased Array (TCT1..TCT32) — preserves tight 40 kHz pitch
    # -------------------------------------------------------------------------
    tct_y = sy
    tct_x1 = sx
    for row in range(4):
        row_refs = [f"TCT{row * 8 + col + 1}" for col in range(8)]
        rx1, ry1 = place_row(fps, row_refs, sx, tct_y, gap=TCT_GAP)
        tct_x1 = max(tct_x1, rx1)
        tct_y = ry1 + TCT_GAP
        placed.update(r for r in row_refs if r in fps)
    tct_y1 = tct_y - TCT_GAP

    # -------------------------------------------------------------------------
    # 2. Damping Resistors (R_DMP0..7), Blocking Caps (C_BLK0..7),
    #    4x Gate Drivers (U_DRV1..4 + CB_DRV1..4 + CH_DRV1..4 + R_PWM0..7)
    # -------------------------------------------------------------------------
    stage_y = tct_y1 + BLOCK_GAP
    col_x = sx
    drv_max_y = stage_y
    drv_col_gap = 6.5

    for idx in range(1, 5):
        ch_a = (idx - 1) * 2
        ch_b = ch_a + 1
        col_start_x = col_x

        # Top sub-row: R_DMP pair
        dmp_refs = [f"R_DMP{ch_a}", f"R_DMP{ch_b}"]
        rx_dmp, y_dmp = place_row(fps, dmp_refs, col_start_x + 4.0, stage_y, gap=5.5)
        placed.update(r for r in dmp_refs if r in fps)

        # Second sub-row: C_BLK pair directly under R_DMP
        blk_y = y_dmp + COMP_GAP + 1.0
        blk_refs = [f"C_BLK{ch_a}", f"C_BLK{ch_b}"]
        rx_blk, y_blk = place_row(fps, blk_refs, col_start_x + 1.5, blk_y, gap=3.5)
        placed.update(r for r in blk_refs if r in fps)

        # Third sub-row: CB_DRV / CH_DRV stack on left + U_DRV on right
        # Extra +2.0 mm clearance below C_BLK gives clean corridor for 1.85 mm PWR_12V bus
        drv_y = y_blk + COMP_GAP + 2.0
        cap_refs = [f"CB_DRV{idx}", f"CH_DRV{idx}"]
        cap_x1, cap_y1 = place_col(fps, cap_refs, col_start_x, drv_y, gap=2.4)
        placed.update(r for r in cap_refs if r in fps)

        u_ref = f"U_DRV{idx}"
        u_x1, u_y1 = cap_x1, cap_y1
        if u_ref in fps:
            _, _, u_x1, u_y1 = place_tl(fps[u_ref], cap_x1 + COMP_GAP + 1.0, drv_y)
            placed.add(u_ref)

        # Fourth sub-row: R_PWM pair directly beneath U_DRV
        pwm_y = max(cap_y1, u_y1) + COMP_GAP + 1.5
        pwm_refs = [f"R_PWM{ch_a}", f"R_PWM{ch_b}"]
        rx_pwm, y_pwm = place_row(fps, pwm_refs, col_start_x + 2.5, pwm_y, gap=4.0)
        placed.update(r for r in pwm_refs if r in fps)

        col_right = max(rx_dmp, rx_blk, cap_x1, u_x1, rx_pwm)
        drv_max_y = max(drv_max_y, y_pwm)
        col_x = col_right + drv_col_gap

    # -------------------------------------------------------------------------
    # 3. Mid/Lower Board: Power (Left) | MCU + Audio (Center) | Sensor + AFE (Right)
    # -------------------------------------------------------------------------
    mid_y = drv_max_y + BLOCK_GAP + 2.0

    # --- 3A. Power Supply Block (Left) ---
    pwr_x = sx
    jpwr_x1, jpwr_y1 = place_col(fps, ["J_PWR", "CB_PWR12", "CH_PWR12"], pwr_x, mid_y, gap=COMP_GAP + 0.8)
    placed.update(r for r in ("J_PWR", "CB_PWR12", "CH_PWR12") if r in fps)

    buck_x = jpwr_x1 + COMP_GAP + 1.5
    buck_x1, buck_y1 = place_col(fps, ["U_BUCK", "CB_PWR5", "CH_PWR5"], buck_x, mid_y, gap=COMP_GAP + 0.8)
    placed.update(r for r in ("U_BUCK", "CB_PWR5", "CH_PWR5") if r in fps)

    pwr_right = max(jpwr_x1, buck_x1)

    # --- 3B. MCU Block (Center) + I2S Termination + Audio Codec/Amp ---
    mcu_x = pwr_right + BLOCK_GAP + 1.5
    mcu_bb = place_mcu_pair(fps, mcu_x, mid_y, pitch_mm=MCU_ROW_PITCH_MM)
    placed.update(r for r in ("J_MCU_L", "J_MCU_R") if r in fps)

    mcu_sub_y = mcu_bb[3] + COMP_GAP + 2.0
    mcu_passives = ["CB_MCU33", "CH_MCU33", "R_MCLK", "R_BCLK", "R_LRCK"]
    mp_x1, mp_y1 = place_row(fps, mcu_passives, mcu_x, mcu_sub_y, gap=COMP_GAP + 1.8)
    placed.update(r for r in mcu_passives if r in fps)

    audio_y = mp_y1 + BLOCK_GAP
    aud_x1, aud_y1 = place_row(fps, ["U_PCM1808", "U_MAX98357A"], mcu_x, audio_y, gap=BLOCK_GAP + 2.0)
    placed.update(r for r in ("U_PCM1808", "U_MAX98357A") if r in fps)

    center_right = max(mcu_bb[2], mp_x1, aud_x1)

    # --- 3C. Environmental Sensor + Isolated Analog Front-End (Right) ---
    afe_x = center_right + BLOCK_GAP + 3.0

    afe_r1 = ["U_BME680", "R_PU1", "R_PU2", "J_PIEZO"]
    r1_x1, r1_y1 = place_row(fps, afe_r1, afe_x, mid_y, gap=COMP_GAP + 1.5)
    placed.update(r for r in afe_r1 if r in fps)

    afe_r2_y = r1_y1 + COMP_GAP + 2.5
    afe_r2 = ["CB_AFE", "CH_AFE", "R_B1", "R_B2", "C_HP1", "C_HP2"]
    r2_x1, r2_y1 = place_row(fps, afe_r2, afe_x, afe_r2_y, gap=COMP_GAP + 1.2)
    placed.update(r for r in afe_r2 if r in fps)

    afe_r3_y = r2_y1 + COMP_GAP + 2.5
    afe_r3 = ["R_FB1", "R_FB2", "U_AFE", "R_IN1", "R_IN2", "J_AMB_MIC"]
    r3_x1, r3_y1 = place_row(fps, afe_r3, afe_x, afe_r3_y, gap=COMP_GAP + 1.5)
    placed.update(r for r in afe_r3 if r in fps)

    # --- Fallback for any unexpected extra footprints ---
    remaining = sorted(r for r in fps.keys() if r not in placed)
    if remaining:
        all_curr = [get_bbox_mm(fps[r]) for r in placed]
        fb_y = (max(b[3] for b in all_curr) + BLOCK_GAP) if all_curr else sy
        place_row(fps, remaining, sx, fb_y, gap=COMP_GAP + 1.0)
        print(f"[Layout] Placed {len(remaining)} additional footprint(s): {', '.join(remaining)}")

    all_boxes = [get_bbox_mm(fp) for fp in fps.values()]
    u = union_boxes(all_boxes)
    board_box = (
        min(ORIGIN_X, u[0] - EDGE_MARGIN),
        min(ORIGIN_Y, u[1] - EDGE_MARGIN),
        u[2] + EDGE_MARGIN,
        u[3] + EDGE_MARGIN,
    )
    print(
        f"[Layout] Placed {len(fps)} footprints. Board size: "
        f"{board_box[2] - board_box[0]:.2f} x {board_box[3] - board_box[1]:.2f} mm"
    )
    return board_box


def audit_placement_overlaps(fps, board_box):
    refs = sorted(fps.keys())
    bboxes = {r: get_bbox_mm(fps[r]) for r in refs}
    overlaps = []
    for i in range(len(refs)):
        for j in range(i + 1, len(refs)):
            ra, rb = refs[i], refs[j]
            if boxes_overlap(bboxes[ra], bboxes[rb], margin=0.0):
                overlaps.append((ra, rb))
    outside = [r for r in refs if not box_inside(bboxes[r], board_box, margin=1.0)]
    print(f"[Placement Audit] Courtyard overlaps: {len(overlaps)}, Outside board margin: {len(outside)}")
    for ra, rb in overlaps:
        print(f"  [OVERLAP ERROR] {ra} <-> {rb}")
    for r in outside:
        print(f"  [EDGE WARNING] {r} near/outside Edge.Cuts")
    return len(overlaps)


# =============================================================================
# NET AUDIT, STALE ROUTE CLEANUP, EDGE.CUTS & GND COPPER POUR
# =============================================================================

def ripup_existing_routes(board):
    tracks = list(board.GetTracks())
    for t in tracks:
        board.Remove(t)
    print(f"[Ripup] Removed {len(tracks)} stale track(s)/via(s).")


def audit_and_fix_dmp_nets(board, fps):
    """
    Verifies R_DMP0..7 Pad 2 net assignments.
    Accepts both LC_DMP_0..7 (series LC damping node) and HV_40KHZ_CH0..7;
    only repairs pads that are genuinely unassigned (NetCode == 0).
    """
    fixed = 0
    warnings = 0
    for ch in range(8):
        ref_name = f"R_DMP{ch}"
        if ref_name not in fps:
            continue
        valid_names = {f"LC_DMP_{ch}", f"HV_40KHZ_CH{ch}"}
        fallback_net = board.FindNet(f"LC_DMP_{ch}") or board.FindNet(f"HV_40KHZ_CH{ch}")
        pad2 = next((p for p in fps[ref_name].Pads() if p.GetNumber() == "2"), None)
        if pad2 is None:
            continue
        if pad2.GetNetCode() == 0 and fallback_net is not None:
            pad2.SetNet(fallback_net)
            fixed += 1
            print(f"[NetFix] Assigned {ref_name} Pad 2 -> {fallback_net.GetNetname()}")
        elif pad2.GetNetname() not in valid_names:
            warnings += 1
            print(
                f"[NetAudit WARNING] {ref_name} Pad 2 is '{pad2.GetNetname()}' "
                f"(expected one of {sorted(valid_names)})"
            )
    if fixed == 0 and warnings == 0:
        print("[NetAudit] Verified R_DMP0..7 Pad 2 assignments (LC_DMP_0..7 / HV_40KHZ_CH0..7).")


def rebuild_edge_cuts(board, board_box):
    bx0, by0, bx1, by1 = board_box
    removed = 0
    for d in list(board.GetDrawings()):
        if d.GetLayer() == pcbnew.Edge_Cuts:
            board.Remove(d)
            removed += 1

    corners = ((bx0, by0), (bx1, by0), (bx1, by1), (bx0, by1))
    for i in range(4):
        x1, y1 = corners[i]
        x2, y2 = corners[(i + 1) % 4]
        seg = pcbnew.PCB_SHAPE(board)
        seg.SetShape(pcbnew.SHAPE_T_SEGMENT)
        seg.SetLayer(pcbnew.Edge_Cuts)
        seg.SetStart(pt_mm(x1, y1))
        seg.SetEnd(pt_mm(x2, y2))
        seg.SetWidth(pcbnew.FromMM(0.15))
        board.Add(seg)

    print(
        f"[Edge.Cuts] Rebuilt board outline ({removed} old items removed): "
        f"({bx0:.2f}, {by0:.2f}) -> ({bx1:.2f}, {by1:.2f})"
    )


def ensure_gnd_zone(board, board_box, fill=True):
    gnd_net = board.FindNet("GND")
    if gnd_net is None:
        print("[Zone WARNING] Net 'GND' not found; skipping GND pour.")
        return

    zx0 = board_box[0] + ZONE_INSET
    zy0 = board_box[1] + ZONE_INSET
    zx1 = board_box[2] - ZONE_INSET
    zy1 = board_box[3] - ZONE_INSET

    bcu_zones = [z for z in board.Zones() if z.GetLayer() == pcbnew.B_Cu and z.GetNetname() in ("GND", "")]
    if not bcu_zones:
        z = pcbnew.ZONE(board)
        z.SetLayer(pcbnew.B_Cu)
        z.SetNet(gnd_net)
        board.Add(z)
        bcu_zones = [z]
        print("[Zone] Created B.Cu GND copper pour.")

    for z in bcu_zones:
        z.SetNet(gnd_net)
        z.SetMinThickness(pcbnew.FromMM(0.25))
        if hasattr(z, "SetLocalClearance"):
            z.SetLocalClearance(pcbnew.FromMM(0.25))
        if hasattr(z, "SetPadConnection") and hasattr(pcbnew, "ZONE_CONNECTION_THERMAL"):
            z.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
        if hasattr(z, "SetThermalReliefGap"):
            z.SetThermalReliefGap(pcbnew.FromMM(0.30))
        if hasattr(z, "SetThermalReliefSpokeWidth"):
            z.SetThermalReliefSpokeWidth(pcbnew.FromMM(0.40))
        ol = z.Outline()
        ol.RemoveAllContours()
        ol.NewOutline()
        for cx_z, cy_z in ((zx0, zy0), (zx1, zy0), (zx1, zy1), (zx0, zy1)):
            ol.Append(pcbnew.FromMM(cx_z), pcbnew.FromMM(cy_z))

    if fill:
        pcbnew.ZONE_FILLER(board).Fill(board.Zones())
        print(f"[Zone] Filled {len(bcu_zones)} B.Cu GND zone(s).")


# =============================================================================
# SMD GND FANOUT VIAS (HOLE-TO-HOLE SAFE & ALWAYS WIRED)
# =============================================================================

def _add_track(board, x1, y1, x2, y2, width_mm, layer, net):
    if math.hypot(x2 - x1, y2 - y1) < 1e-4:
        return None
    trk = pcbnew.PCB_TRACK(board)
    trk.SetStart(pt_mm(x1, y1))
    trk.SetEnd(pt_mm(x2, y2))
    trk.SetWidth(pcbnew.FromMM(float(width_mm)))
    trk.SetLayer(layer)
    trk.SetNet(net)
    board.Add(trk)
    return trk


def _add_via(board, vx, vy, net, dia_mm=VIA_DIA_MM, drill_mm=VIA_DRILL_MM):
    via = pcbnew.PCB_VIA(board)
    via.SetPosition(pt_mm(vx, vy))
    if hasattr(via, "SetWidth"):
        via.SetWidth(pcbnew.FromMM(float(dia_mm)))
    elif hasattr(via, "SetDiameter"):
        via.SetDiameter(pcbnew.FromMM(float(dia_mm)))
    via.SetDrill(pcbnew.FromMM(float(drill_mm)))
    if hasattr(via, "SetViaType") and hasattr(pcbnew, "VIATYPE_THROUGH"):
        via.SetViaType(pcbnew.VIATYPE_THROUGH)
    via.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
    via.SetNet(net)
    board.Add(via)
    return via


def add_smd_gnd_fanout_vias(board, fps, board_box):
    """
    Connects every F.Cu-only SMD GND pad to the B.Cu GND plane.
    Enforces strict hole-to-hole clearance against all vias & through-hole pads,
    preserves escape clearance around PWR_12V pads, and always wires reused vias.
    """
    gnd_net = board.FindNet("GND")
    if gnd_net is None:
        return

    all_pads, smd_gnd_pads = [], []
    for fp in fps.values():
        for pad in fp.Pads():
            pbox = get_pad_bbox_mm(pad)
            pp = pad.GetPosition()
            px, py = pcbnew.ToMM(pp.x), pcbnew.ToMM(pp.y)
            drill = get_pad_drill_mm(pad)
            all_pads.append((pad, pbox, px, py, drill))
            if pad.GetNetname() == "GND" and pad.IsOnLayer(pcbnew.F_Cu) and not pad.IsOnLayer(pcbnew.B_Cu):
                smd_gnd_pads.append((fp.GetReference(), pad, pbox))

    existing_vias = [
        (
            pcbnew.ToMM(t.GetPosition().x),
            pcbnew.ToMM(t.GetPosition().y),
            t.GetNetname(),
            get_via_drill_mm(t),
        )
        for t in board.GetTracks()
        if isinstance(t, pcbnew.PCB_VIA)
    ]

    via_r = VIA_DIA_MM / 2.0
    trk_clr = (GND_STUB_W_MM / 2.0) + BASE_CLEARANCE_MM
    dirs = (
        (0.0, 1.0), (0.0, -1.0), (1.0, 0.0), (-1.0, 0.0),
        (0.7071, 0.7071), (-0.7071, 0.7071), (0.7071, -0.7071), (-0.7071, -0.7071),
    )

    placed_count, reused_wired, failed = 0, 0, []

    for ref_name, pad, pbox in smd_gnd_pads:
        pp = pad.GetPosition()
        px, py = pcbnew.ToMM(pp.x), pcbnew.ToMM(pp.y)

        # 1. Try reusing an existing nearby GND via ONLY IF direct F.Cu stub is clear
        reused = False
        nearby_gnd = sorted(
            [
                (math.hypot(vx - px, vy - py), vx, vy)
                for vx, vy, vn, _ in existing_vias
                if vn == "GND" and math.hypot(vx - px, vy - py) <= 2.8
            ],
            key=lambda item: item[0],
        )
        for _, vx, vy in nearby_gnd:
            blocked = False
            for other_pad, obox, _, _, _ in all_pads:
                if other_pad is pad or other_pad.GetNetname() == "GND":
                    continue
                if other_pad.IsOnLayer(pcbnew.F_Cu) and seg_to_box_dist(px, py, vx, vy, obox) < trk_clr:
                    blocked = True
                    break
            if not blocked:
                _add_track(board, px, py, vx, vy, GND_STUB_W_MM, pcbnew.F_Cu, gnd_net)
                reused_wired += 1
                reused = True
                break
        if reused:
            continue

        # 2. Place a new dedicated GND via + F.Cu stub track
        base_r = max((pbox[2] - pbox[0]) / 2.0, (pbox[3] - pbox[1]) / 2.0)
        chosen = None
        for extra in (0.75, 1.05, 1.40, 1.85, 2.35):
            dist = base_r + via_r + extra
            for ux, uy in dirs:
                vx, vy = px + ux * dist, py + uy * dist
                vbox = (vx - via_r, vy - via_r, vx + via_r, vy + via_r)
                if not box_inside(vbox, board_box, margin=1.2):
                    continue

                # Enforce copper & hole-to-hole spacing against ALL existing vias
                via_clash = False
                for evx, evy, _, edrill in existing_vias:
                    min_d = max(
                        VIA_DIA_MM + 0.35,
                        (VIA_DRILL_MM / 2.0) + (edrill / 2.0) + HOLE_TO_HOLE_CLR_MM + 0.05,
                    )
                    if math.hypot(vx - evx, vy - evy) < min_d:
                        via_clash = True
                        break
                if via_clash:
                    continue

                hit = False
                for other_pad, obox, opx, opy, odrill in all_pads:
                    # Keep via off ALL pads (avoid via-in-pad & pad clearance issues)
                    pad_margin = 0.55 if other_pad.GetNetname() == "PWR_12V" else 0.32
                    if boxes_overlap(vbox, obox, margin=pad_margin):
                        hit = True
                        break
                    if odrill > 0.0:
                        min_hole_d = (VIA_DRILL_MM / 2.0) + (odrill / 2.0) + HOLE_TO_HOLE_CLR_MM + 0.05
                        if math.hypot(vx - opx, vy - opy) < min_hole_d:
                            hit = True
                            break
                    if other_pad is not pad and other_pad.GetNetname() != "GND":
                        if other_pad.IsOnLayer(pcbnew.F_Cu) and seg_to_box_dist(px, py, vx, vy, obox) < trk_clr:
                            hit = True
                            break
                if not hit:
                    chosen = (vx, vy)
                    break
            if chosen is not None:
                break

        if chosen is None:
            failed.append(f"{ref_name}.Pad{pad.GetNumber()}")
            continue

        vx, vy = chosen
        _add_track(board, px, py, vx, vy, GND_STUB_W_MM, pcbnew.F_Cu, gnd_net)
        _add_via(board, vx, vy, gnd_net, dia_mm=VIA_DIA_MM, drill_mm=VIA_DRILL_MM)
        existing_vias.append((vx, vy, "GND", VIA_DRILL_MM))
        placed_count += 1

    print(
        f"[GND Fanout] New vias: {placed_count}, Reused & wired: {reused_wired}, Failed: {len(failed)}"
    )
    for item in failed:
        print(f"  [GND Fanout WARNING] Could not auto-place via for {item}")


# =============================================================================
# BUILT-IN DRC-SAFE 2-LAYER MULTI-GRID A* AUTOROUTER + RIP-UP & REROUTE
# Features:
#   1. PWR_12V routed FIRST at >= 1.805 mm (strictly passes PWR_12V_CURRENT 1.80 mm)
#   2. I2S_* clock/data lines routed at high priority (Tier 1) before congestion
#   3. Automatic 0.25 mm fine-grid A* fallback with continuous DRC verification
#   4. Targeted signal rip-up-and-reroute (up to 3 rounds) for 100% completion
#   5. Strict hole-to-hole clearance enforced on ALL vias (including same-net!)
# =============================================================================

def _net_width_passes(net_name):
    """
    Returns ordered (track_width_mm, clearance_mm) passes for each net.
    PWR_12V NEVER falls below PWR_12V_MIN_WIDTH_MM (1.805 mm > 1.8000 mm rule).
    """
    if net_name == "PWR_12V":
        return (
            (PWR_12V_PREF_WIDTH_MM, BASE_CLEARANCE_MM),
            (PWR_12V_MIN_WIDTH_MM, 0.215),
        )
    if net_name == "PWR_5V":
        return (
            (0.60, BASE_CLEARANCE_MM),
            (0.40, 0.215),
            (0.25, 0.210),
        )
    if net_name.startswith("HV_40KHZ_"):
        return (
            (0.40, BASE_CLEARANCE_MM),
            (0.30, 0.215),
            (0.25, 0.210),
        )
    if net_name == "PWR_3V3":
        return (
            (0.35, BASE_CLEARANCE_MM),
            (0.25, 0.215),
            (0.22, 0.210),
        )
    return (
        (0.25, BASE_CLEARANCE_MM),
        (0.22, 0.212),
        (0.20, 0.208),
    )


def _net_via_spec(net_name):
    if net_name == "PWR_12V":
        return PWR_12V_VIA_DIA_MM, PWR_12V_VIA_DRILL_MM
    return VIA_DIA_MM, VIA_DRILL_MM


def _collect_existing_copper(board):
    segs = [[], []]  # layer 0 = F.Cu, layer 1 = B.Cu
    vias = []        # (nc, vx, vy, dia, drill)
    for t in board.GetTracks():
        nc = t.GetNetCode()
        if isinstance(t, pcbnew.PCB_VIA):
            p = t.GetPosition()
            vias.append((
                nc,
                pcbnew.ToMM(p.x),
                pcbnew.ToMM(p.y),
                get_via_dia_mm(t),
                get_via_drill_mm(t),
            ))
        else:
            l_idx = 0 if t.GetLayer() == pcbnew.F_Cu else (1 if t.GetLayer() == pcbnew.B_Cu else -1)
            if l_idx >= 0:
                s, e = t.GetStart(), t.GetEnd()
                segs[l_idx].append((
                    nc,
                    pcbnew.ToMM(s.x), pcbnew.ToMM(s.y),
                    pcbnew.ToMM(e.x), pcbnew.ToMM(e.y),
                    pcbnew.ToMM(t.GetWidth()),
                ))
    return segs, vias


def _prim_mst_edges(pts):
    """Returns list of (idx_in_tree, idx_new) forming a Minimum Spanning Tree."""
    n = len(pts)
    if n < 2:
        return []
    in_tree = [False] * n
    in_tree[0] = True
    edges = []
    for _ in range(n - 1):
        best_d = 1e18
        best_pair = None
        for i in range(n):
            if not in_tree[i]:
                continue
            xi, yi = pts[i]
            for j in range(n):
                if in_tree[j]:
                    continue
                d = math.hypot(xi - pts[j][0], yi - pts[j][1])
                if d < best_d:
                    best_d = d
                    best_pair = (i, j)
        in_tree[best_pair[1]] = True
        edges.append(best_pair)
    return edges


def route_all_nets(board, fps, board_box):
    """
    2-layer orthogonal grid A* router with exact continuous clearance validation,
    automatic 0.25 mm fine-grid fallback, and targeted rip-up-and-reroute.
    """
    full_gx0 = board_box[0] + 1.0
    full_gy0 = board_box[1] + 1.0
    full_gx1 = board_box[2] - 1.0
    full_gy1 = board_box[3] - 1.0
    layer_enum = (pcbnew.F_Cu, pcbnew.B_Cu)

    # Collect all pads (including drill size for hole-to-hole checks)
    all_pads = []
    net_pads = {}
    net_objs = {}
    net_names = {}
    for fp in fps.values():
        for pad in fp.Pads():
            nc = pad.GetNetCode()
            nn = pad.GetNetname()
            pp = pad.GetPosition()
            px, py = pcbnew.ToMM(pp.x), pcbnew.ToMM(pp.y)
            pbox = get_pad_bbox_mm(pad)
            on_f = pad.IsOnLayer(pcbnew.F_Cu)
            on_b = pad.IsOnLayer(pcbnew.B_Cu)
            drill = get_pad_drill_mm(pad)
            info = (nc, nn, px, py, pbox, on_f, on_b, fp.GetReference(), pad.GetNumber(), drill)
            all_pads.append(info)
            if nc != 0 and nn != "GND":
                net_pads.setdefault(nc, []).append(info)
                net_objs[nc] = pad.GetNet()
                net_names[nc] = nn

    routed_segs, routed_vias = _collect_existing_copper(board)

    # Routing order:
    #   Tier 0: PWR_12V (wide 1.85 mm bus gets clean unobstructed corridors first!)
    #   Tier 1: High-speed I2S clock/data nets + short 2-pin local nets (< 22 mm)
    #   Tier 2: HV_40KHZ_CH0..7 ultrasonic drive nets
    #   Tier 3: General signals
    #   Tier 4: PWR_5V and PWR_3V3 rails
    def net_sort_key(nc):
        nn = net_names[nc]
        pts = [(p[2], p[3]) for p in net_pads[nc]]
        mst_len = sum(math.hypot(pts[a][0] - pts[b][0], pts[a][1] - pts[b][1]) for a, b in _prim_mst_edges(pts))
        if nn == "PWR_12V":
            tier = 0
        elif nn.startswith("I2S_") or (len(pts) == 2 and mst_len < 22.0 and nn not in ("PWR_5V", "PWR_3V3")):
            tier = 1
        elif nn.startswith("HV_40KHZ_"):
            tier = 2
        elif nn in ("PWR_5V", "PWR_3V3"):
            tier = 4
        else:
            tier = 3
        return (tier, mst_len, nn)

    ordered_nets = [nc for nc in net_pads if len(net_pads[nc]) >= 2]
    ordered_nets.sort(key=net_sort_key)

    def continuous_seg_clear(target_nc, x1, y1, x2, y2, l_idx, trk_w, clr):
        """Exact continuous clearance verification for tracks & pad-to-grid stubs."""
        half_w = trk_w / 2.0
        seg_box = (
            min(x1, x2) - half_w,
            min(y1, y2) - half_w,
            max(x1, x2) + half_w,
            max(y1, y2) + half_w,
        )
        if not box_inside(seg_box, board_box, margin=EDGE_COPPER_CLR_MM - 0.05):
            return False
        for nc, _, _, _, pbox, on_f, on_b, _, _, _ in all_pads:
            if nc == target_nc:
                continue
            if (l_idx == 0 and on_f) or (l_idx == 1 and on_b):
                if seg_to_box_dist(x1, y1, x2, y2, pbox) < half_w + clr:
                    return False
        for nc, sx1, sy1, sx2, sy2, w in routed_segs[l_idx]:
            if nc == target_nc:
                continue
            if seg_to_seg_dist(x1, y1, x2, y2, sx1, sy1, sx2, sy2) < (w / 2.0) + half_w + clr:
                return False
        for nc, vx, vy, dia, _ in routed_vias:
            if nc == target_nc:
                continue
            if point_to_seg_dist(vx, vy, x1, y1, x2, y2) < (dia / 2.0) + half_w + clr:
                return False
        return True

    def continuous_via_clear(target_nc, vx, vy, via_dia, via_drill, clr):
        """Exact continuous clearance & hole-to-hole verification for a candidate via."""
        via_r = via_dia / 2.0
        via_hr = via_drill / 2.0
        vbox = (vx - via_r, vy - via_r, vx + via_r, vy + via_r)
        if not box_inside(vbox, board_box, margin=EDGE_COPPER_CLR_MM - 0.05):
            return False
        for _, _, px, py, pbox, _, _, _, _, pdrill in all_pads:
            if boxes_overlap(vbox, pbox, margin=clr + 0.02):
                return False
            if pdrill > 0.0:
                if math.hypot(vx - px, vy - py) < (pdrill / 2.0) + via_hr + HOLE_TO_HOLE_CLR_MM:
                    return False
        for l_idx in (0, 1):
            for nc, sx1, sy1, sx2, sy2, w in routed_segs[l_idx]:
                if nc == target_nc:
                    continue
                if point_to_seg_dist(vx, vy, sx1, sy1, sx2, sy2) < (w / 2.0) + via_r + clr:
                    return False
        for nc, evx, evy, edia, edrill in routed_vias:
            d = math.hypot(vx - evx, vy - evy)
            if nc == target_nc:
                if d < 0.05:
                    continue  # Exact reuse of existing same-net via
                min_d = max((edrill / 2.0) + via_hr + HOLE_TO_HOLE_CLR_MM, (edia / 2.0) + via_r + 0.04)
                if d < min_d:
                    return False
            else:
                min_d = max((edrill / 2.0) + via_hr + HOLE_TO_HOLE_CLR_MM, (edia / 2.0) + via_r + clr)
                if d < min_d:
                    return False
        return True

    def make_grid_window(step, pa=None, pb=None, pad_mm=None):
        """Creates grid bounds aligned to (full_gx0, full_gy0) so coarse & fine grids coincide."""
        if pa is not None and pb is not None and pad_mm is not None:
            wx0 = max(full_gx0, min(pa[2], pb[2]) - pad_mm)
            wy0 = max(full_gy0, min(pa[3], pb[3]) - pad_mm)
            wx1 = min(full_gx1, max(pa[2], pb[2]) + pad_mm)
            wy1 = min(full_gy1, max(pa[3], pb[3]) + pad_mm)
            # Snap window origin to ROUTE_GRID_MM so 0.50 mm trunk points align exactly on 0.25 mm grid
            gx0 = full_gx0 + math.floor((wx0 - full_gx0) / ROUTE_GRID_MM) * ROUTE_GRID_MM
            gy0 = full_gy0 + math.floor((wy0 - full_gy0) / ROUTE_GRID_MM) * ROUTE_GRID_MM
            gx1 = min(full_gx1, wx1)
            gy1 = min(full_gy1, wy1)
        else:
            gx0, gy0, gx1, gy1 = full_gx0, full_gy0, full_gx1, full_gy1

        nx = int(math.floor((gx1 - gx0) / step)) + 1
        ny = int(math.floor((gy1 - gy0) / step)) + 1
        return gx0, gy0, nx, ny

    def rasterize_obstacles(target_nc, trk_w, clr, via_dia, via_drill, gx0, gy0, nx, ny, step):
        """Builds per-layer track obstacle grids + via obstacle grid for target_nc."""
        n_cells = nx * ny
        blk = [bytearray(n_cells), bytearray(n_cells)]
        vblk = bytearray(n_cells)
        half_w = trk_w / 2.0
        via_r = via_dia / 2.0
        via_hr = via_drill / 2.0
        fudge = 0.04 if step >= 0.40 else 0.03
        pad_inf = half_w + clr + fudge
        v_pad_inf = via_r + clr + 0.06

        # 0. Board Edge.Cuts copper clearance border (critical for 1.85 mm PWR_12V!)
        edge_trk_min_x = board_box[0] + EDGE_COPPER_CLR_MM + half_w
        edge_trk_max_x = board_box[2] - EDGE_COPPER_CLR_MM - half_w
        edge_trk_min_y = board_box[1] + EDGE_COPPER_CLR_MM + half_w
        edge_trk_max_y = board_box[3] - EDGE_COPPER_CLR_MM - half_w
        edge_via_min_x = board_box[0] + EDGE_COPPER_CLR_MM + via_r
        edge_via_max_x = board_box[2] - EDGE_COPPER_CLR_MM - via_r
        edge_via_min_y = board_box[1] + EDGE_COPPER_CLR_MM + via_r
        edge_via_max_y = board_box[3] - EDGE_COPPER_CLR_MM - via_r

        for iy in range(ny):
            cy = gy0 + iy * step
            row_off = iy * nx
            y_trk_bad = (cy < edge_trk_min_y or cy > edge_trk_max_y)
            y_via_bad = (cy < edge_via_min_y or cy > edge_via_max_y)
            for ix in range(nx):
                cx = gx0 + ix * step
                if y_trk_bad or cx < edge_trk_min_x or cx > edge_trk_max_x:
                    blk[0][row_off + ix] = 1
                    blk[1][row_off + ix] = 1
                if y_via_bad or cx < edge_via_min_x or cx > edge_via_max_x:
                    vblk[row_off + ix] = 1

        # 1. Pads (block vias near ALL pads including same-net to prevent via-in-pad & hole-to-hole)
        for nc, _, px, py, pbox, on_f, on_b, _, _, pdrill in all_pads:
            ix0 = max(0, int(math.floor((pbox[0] - v_pad_inf - gx0) / step)))
            ix1 = min(nx - 1, int(math.ceil((pbox[2] + v_pad_inf - gx0) / step)))
            iy0 = max(0, int(math.floor((pbox[1] - v_pad_inf - gy0) / step)))
            iy1 = min(ny - 1, int(math.ceil((pbox[3] + v_pad_inf - gy0) / step)))
            if ix0 <= ix1 and iy0 <= iy1:
                for iy in range(iy0, iy1 + 1):
                    row_off = iy * nx
                    for ix in range(ix0, ix1 + 1):
                        vblk[row_off + ix] = 1

            # Explicit circular hole-to-hole check against through-hole pads
            if pdrill > 0.0:
                hr = (pdrill / 2.0) + via_hr + HOLE_TO_HOLE_CLR_MM + 0.04
                ix0 = max(0, int(math.floor((px - hr - gx0) / step)))
                ix1 = min(nx - 1, int(math.ceil((px + hr - gx0) / step)))
                iy0 = max(0, int(math.floor((py - hr - gy0) / step)))
                iy1 = min(ny - 1, int(math.ceil((py + hr - gy0) / step)))
                if ix0 <= ix1 and iy0 <= iy1:
                    for iy in range(iy0, iy1 + 1):
                        cy = gy0 + iy * step
                        row_off = iy * nx
                        for ix in range(ix0, ix1 + 1):
                            if math.hypot(gx0 + ix * step - px, cy - py) < hr:
                                vblk[row_off + ix] = 1

            if nc == target_nc:
                continue

            ix0 = max(0, int(math.floor((pbox[0] - pad_inf - gx0) / step)))
            ix1 = min(nx - 1, int(math.ceil((pbox[2] + pad_inf - gx0) / step)))
            iy0 = max(0, int(math.floor((pbox[1] - pad_inf - gy0) / step)))
            iy1 = min(ny - 1, int(math.ceil((pbox[3] + pad_inf - gy0) / step)))
            if ix0 <= ix1 and iy0 <= iy1:
                for iy in range(iy0, iy1 + 1):
                    row_off = iy * nx
                    for ix in range(ix0, ix1 + 1):
                        idx = row_off + ix
                        if on_f:
                            blk[0][idx] = 1
                        if on_b:
                            blk[1][idx] = 1

        # 2. Existing routed tracks of other nets
        for l_idx in (0, 1):
            for nc, x1, y1, x2, y2, w in routed_segs[l_idx]:
                if nc == target_nc:
                    continue
                rad = (w / 2.0) + half_w + clr + fudge
                vrad = (w / 2.0) + via_r + clr + 0.05
                max_r = max(rad, vrad)
                ix0 = max(0, int(math.floor((min(x1, x2) - max_r - gx0) / step)))
                ix1 = min(nx - 1, int(math.ceil((max(x1, x2) + max_r - gx0) / step)))
                iy0 = max(0, int(math.floor((min(y1, y2) - max_r - gy0) / step)))
                iy1 = min(ny - 1, int(math.ceil((max(y1, y2) + max_r - gy0) / step)))
                if ix0 <= ix1 and iy0 <= iy1:
                    for iy in range(iy0, iy1 + 1):
                        cy = gy0 + iy * step
                        row_off = iy * nx
                        for ix in range(ix0, ix1 + 1):
                            cx = gx0 + ix * step
                            d = point_to_seg_dist(cx, cy, x1, y1, x2, y2)
                            if d < rad:
                                blk[l_idx][row_off + ix] = 1
                            if d < vrad:
                                vblk[row_off + ix] = 1

        # 3. Existing vias of ALL nets (same-net still enforces hole-to-hole in vblk!)
        for nc, vx, vy, dia, drill in routed_vias:
            hole_vrad = (drill / 2.0) + via_hr + HOLE_TO_HOLE_CLR_MM + 0.04
            if nc == target_nc:
                same_vrad = max(hole_vrad, (dia / 2.0) + via_r + 0.05)
                ix0 = max(0, int(math.floor((vx - same_vrad - gx0) / step)))
                ix1 = min(nx - 1, int(math.ceil((vx + same_vrad - gx0) / step)))
                iy0 = max(0, int(math.floor((vy - same_vrad - gy0) / step)))
                iy1 = min(ny - 1, int(math.ceil((vy + same_vrad - gy0) / step)))
                if ix0 <= ix1 and iy0 <= iy1:
                    for iy in range(iy0, iy1 + 1):
                        cy = gy0 + iy * step
                        row_off = iy * nx
                        for ix in range(ix0, ix1 + 1):
                            if math.hypot(gx0 + ix * step - vx, cy - vy) < same_vrad:
                                vblk[row_off + ix] = 1
                continue

            rad = (dia / 2.0) + half_w + clr + fudge
            vrad = max((dia / 2.0) + via_r + clr + 0.06, hole_vrad)
            max_r = max(rad, vrad)
            ix0 = max(0, int(math.floor((vx - max_r - gx0) / step)))
            ix1 = min(nx - 1, int(math.ceil((vx + max_r - gx0) / step)))
            iy0 = max(0, int(math.floor((vy - max_r - gy0) / step)))
            iy1 = min(ny - 1, int(math.ceil((vy + max_r - gy0) / step)))
            if ix0 <= ix1 and iy0 <= iy1:
                for iy in range(iy0, iy1 + 1):
                    cy = gy0 + iy * step
                    row_off = iy * nx
                    for ix in range(ix0, ix1 + 1):
                        d = math.hypot(gx0 + ix * step - vx, cy - vy)
                        if d < rad:
                            blk[0][row_off + ix] = 1
                            blk[1][row_off + ix] = 1
                        if d < vrad:
                            vblk[row_off + ix] = 1

        return blk, vblk

    def find_escape_nodes(pad_info, target_nc, blk, trk_w, clr, gx0, gy0, nx, ny, step):
        """Returns valid (ix, iy, l_idx) escape grid nodes around a pad."""
        _, _, px, py, _, on_f, on_b, _, _, _ = pad_info
        layers = []
        if on_f:
            layers.append(0)
        if on_b:
            layers.append(1)
        cix = max(0, min(nx - 1, int(round((px - gx0) / step))))
        ciy = max(0, min(ny - 1, int(round((py - gy0) / step))))
        scale = ROUTE_GRID_MM / step
        max_r = int(round((10 if trk_w >= 1.0 else 8) * scale))
        max_out = 16 if step < 0.40 else (12 if trk_w >= 1.0 else 8)
        candidates = []
        for r in range(0, max_r):
            for dy in range(-r, r + 1):
                for dx in range(-r, r + 1):
                    if max(abs(dx), abs(dy)) != r:
                        continue
                    ix, iy = cix + dx, ciy + dy
                    if not (0 <= ix < nx and 0 <= iy < ny):
                        continue
                    gx, gy = gx0 + ix * step, gy0 + iy * step
                    dist = math.hypot(gx - px, gy - py)
                    for l_idx in layers:
                        if blk[l_idx][iy * nx + ix]:
                            continue
                        if continuous_seg_clear(target_nc, px, py, gx, gy, l_idx, trk_w, clr):
                            candidates.append((dist + (0.25 if l_idx == 1 else 0.0), ix, iy, l_idx))
            if len(candidates) >= max_out:
                break
        candidates.sort(key=lambda c: c[0])
        return [(ix, iy, l_idx) for _, ix, iy, l_idx in candidates[:max_out]]

    def astar_route(starts, targets, target_xy, blk, vblk, same_via_min_cells_sq, gx0, gy0, nx, ny, step, max_expansions=180000):
        """
        2-layer orthogonal A* (F.Cu cost = 1.0, B.Cu cost = 1.7, via cost = 14.0).
        Enforces in-path via-to-via hole clearance so back-to-back vias never violate DRC.
        """
        target_set = set(targets)
        tx_mm, ty_mm = target_xy
        g_cost = {}
        parent = {}
        pq = []
        for ix, iy, l_idx in starts:
            state = (ix, iy, l_idx)
            g_cost[state] = 0.0
            h = (abs(gx0 + ix * step - tx_mm) + abs(gy0 + iy * step - ty_mm)) / step
            heapq.heappush(pq, (h, 0.0, ix, iy, l_idx, -1))

        expansions = 0
        dirs = ((1, 0, 0), (-1, 0, 1), (0, 1, 2), (0, -1, 3))
        via_cost = 14.0 * (ROUTE_GRID_MM / step)
        via_lookback = max(5, int(round(5 * (ROUTE_GRID_MM / step))))

        def _near_recent_via(cur_state, vx_ix, vy_iy):
            cur = cur_state
            for _ in range(via_lookback):
                prev = parent.get(cur)
                if prev is None:
                    return False
                if prev[2] != cur[2]:
                    dxc = cur[0] - vx_ix
                    dyc = cur[1] - vy_iy
                    if (dxc * dxc + dyc * dyc) < same_via_min_cells_sq:
                        return True
                cur = prev
            return False

        while pq and expansions < max_expansions:
            _, cg, ix, iy, l_idx, prev_dir = heapq.heappop(pq)
            state = (ix, iy, l_idx)
            if cg > g_cost.get(state, 1e18) + 1e-9:
                continue
            if state in target_set:
                path = [state]
                cur = state
                while cur in parent:
                    cur = parent[cur]
                    path.append(cur)
                path.reverse()
                return path

            expansions += 1
            step_cost = 1.0 if l_idx == 0 else 1.7

            # Orthogonal neighbors on same layer
            for dx, dy, d_id in dirs:
                nix, niy = ix + dx, iy + dy
                if 0 <= nix < nx and 0 <= niy < ny:
                    if blk[l_idx][niy * nx + nix]:
                        continue
                    bend = 0.15 if (prev_dir != -1 and prev_dir != d_id) else 0.0
                    ng = cg + step_cost + bend
                    nstate = (nix, niy, l_idx)
                    if ng < g_cost.get(nstate, 1e18):
                        g_cost[nstate] = ng
                        parent[nstate] = state
                        h = (abs(gx0 + nix * step - tx_mm) + abs(gy0 + niy * step - ty_mm)) / step
                        heapq.heappush(pq, (ng + h * 1.15, ng, nix, niy, l_idx, d_id))

            # Layer switch via (only if via-clear, opposite layer unblocked, & clear of recent via)
            ol = 1 - l_idx
            cidx = iy * nx + ix
            if not vblk[cidx] and not blk[ol][cidx] and not _near_recent_via(state, ix, iy):
                ng = cg + via_cost
                nstate = (ix, iy, ol)
                if ng < g_cost.get(nstate, 1e18):
                    g_cost[nstate] = ng
                    parent[nstate] = state
                    h = (abs(gx0 + ix * step - tx_mm) + abs(gy0 + iy * step - ty_mm)) / step
                    heapq.heappush(pq, (ng + h * 1.15, ng, ix, iy, ol, -1))

        return None

    def extract_path_geometry(p_start, p_end, path, gx0, gy0, step):
        """Compresses a grid path into (segments, vias, trunk_points_mm)."""
        def to_xy(ix, iy):
            return gx0 + ix * step, gy0 + iy * step

        segs_out = []   # (x1, y1, x2, y2, l_idx)
        vias_out = []   # (vx, vy)
        trunk_pts = []  # (x_mm, y_mm, l_idx)

        for ix, iy, l_idx in path:
            tx, ty = to_xy(ix, iy)
            trunk_pts.append((tx, ty, l_idx))

        s_ix, s_iy, s_l = path[0]
        sx_mm, sy_mm = to_xy(s_ix, s_iy)
        if p_start is not None and math.hypot(sx_mm - p_start[2], sy_mm - p_start[3]) > 1e-4:
            segs_out.append((p_start[2], p_start[3], sx_mm, sy_mm, s_l))

        seg_start = path[0]
        cur_dir = None
        for k in range(1, len(path)):
            prev = path[k - 1]
            curr = path[k]
            if curr[2] != prev[2]:
                if prev != seg_start:
                    ax, ay = to_xy(seg_start[0], seg_start[1])
                    bx, by = to_xy(prev[0], prev[1])
                    segs_out.append((ax, ay, bx, by, seg_start[2]))
                vx, vy = to_xy(curr[0], curr[1])
                vias_out.append((vx, vy))
                seg_start = curr
                cur_dir = None
            else:
                d = (curr[0] - prev[0], curr[1] - prev[1])
                if cur_dir is None:
                    cur_dir = d
                elif d != cur_dir:
                    ax, ay = to_xy(seg_start[0], seg_start[1])
                    bx, by = to_xy(prev[0], prev[1])
                    segs_out.append((ax, ay, bx, by, seg_start[2]))
                    seg_start = prev
                    cur_dir = d

        last = path[-1]
        if last != seg_start:
            ax, ay = to_xy(seg_start[0], seg_start[1])
            bx, by = to_xy(last[0], last[1])
            segs_out.append((ax, ay, bx, by, seg_start[2]))

        if p_end is not None:
            ex_mm, ey_mm = to_xy(last[0], last[1])
            if math.hypot(p_end[2] - ex_mm, p_end[3] - ey_mm) > 1e-4:
                segs_out.append((ex_mm, ey_mm, p_end[2], p_end[3], last[2]))

        return segs_out, vias_out, trunk_pts

    def verify_and_commit_path(nc, net_obj, trk_w, clr, via_dia, via_drill, p_start, p_end, path, gx0, gy0, step, strict_verify=False):
        segs_out, vias_out, trunk_pts = extract_path_geometry(p_start, p_end, path, gx0, gy0, step)

        if strict_verify:
            for ax, ay, bx, by, l_idx in segs_out:
                if not continuous_seg_clear(nc, ax, ay, bx, by, l_idx, trk_w, clr - 0.005):
                    return None, None
            for vx, vy in vias_out:
                if not continuous_via_clear(nc, vx, vy, via_dia, via_drill, clr - 0.005):
                    return None, None

        added_vias = 0
        for ax, ay, bx, by, l_idx in segs_out:
            _add_track(board, ax, ay, bx, by, trk_w, layer_enum[l_idx], net_obj)
            routed_segs[l_idx].append((nc, ax, ay, bx, by, trk_w))

        for vx, vy in vias_out:
            if not any(vnc == nc and math.hypot(evx - vx, evy - vy) < 0.05 for vnc, evx, evy, _, _ in routed_vias):
                _add_via(board, vx, vy, net_obj, dia_mm=via_dia, drill_mm=via_drill)
                routed_vias.append((nc, vx, vy, via_dia, via_drill))
                added_vias += 1

        return added_vias, trunk_pts

    def map_trunk_to_grid(trunk_points, blk, gx0, gy0, nx, ny, step):
        nodes = set()
        for tx, ty, l_idx in trunk_points:
            fx = (tx - gx0) / step
            fy = (ty - gy0) / step
            ix, iy = int(round(fx)), int(round(fy))
            if 0 <= ix < nx and 0 <= iy < ny:
                if abs(fx - ix) < 1e-3 and abs(fy - iy) < 1e-3:
                    if not blk[l_idx][iy * nx + ix]:
                        nodes.add((ix, iy, l_idx))
        return nodes

    def try_route_single_edge(nc, pa, pb, existing_trunk_pts, allow_fine=True):
        """Routes a single MST edge pa <-> pb. Tries direct link, 0.50 mm grid, then 0.25 mm fine grid."""
        nn = net_names[nc]
        net_obj = net_objs[nc]
        width_passes = _net_width_passes(nn)
        via_dia, via_drill = _net_via_spec(nn)
        same_via_min_mm = max(via_drill + HOLE_TO_HOLE_CLR_MM + 0.04, via_dia + 0.05)

        # 1. Fast path: direct clear straight link for short adjacent pads
        dist_ab = math.hypot(pa[2] - pb[2], pa[3] - pb[3])
        pref_w, pref_clr = width_passes[0]
        if dist_ab <= 8.0:
            for l_idx in (0, 1):
                if (l_idx == 0 and pa[5] and pb[5]) or (l_idx == 1 and pa[6] and pb[6]):
                    if continuous_seg_clear(nc, pa[2], pa[3], pb[2], pb[3], l_idx, pref_w, pref_clr):
                        _add_track(board, pa[2], pa[3], pb[2], pb[3], pref_w, layer_enum[l_idx], net_obj)
                        routed_segs[l_idx].append((nc, pa[2], pa[3], pb[2], pb[3], pref_w))
                        return True, 0, []

        # 2. Grid stages: coarse full-board (0.50 mm), then local fine (0.25 mm), then full fine (0.25 mm)
        grid_stages = [(ROUTE_GRID_MM, None, 160000, False)]
        if allow_fine:
            grid_stages.append((FINE_ROUTE_GRID_MM, 30.0, 220000, True))
            grid_stages.append((FINE_ROUTE_GRID_MM, None, 260000, True))

        for step, pad_mm, max_exp, strict_v in grid_stages:
            gx0, gy0, nx, ny = make_grid_window(step, pa=pa, pb=pb, pad_mm=pad_mm)
            same_via_min_cells_sq = (same_via_min_mm / step) ** 2

            for pass_w, pass_clr in width_passes:
                blk, vblk = rasterize_obstacles(nc, pass_w, pass_clr, via_dia, via_drill, gx0, gy0, nx, ny, step)
                starts = find_escape_nodes(pb, nc, blk, pass_w, pass_clr, gx0, gy0, nx, ny, step)
                ends_pa = find_escape_nodes(pa, nc, blk, pass_w, pass_clr, gx0, gy0, nx, ny, step)
                valid_trunk = map_trunk_to_grid(existing_trunk_pts, blk, gx0, gy0, nx, ny, step)
                targets = set(ends_pa) | valid_trunk
                if not starts or not targets:
                    continue

                path = astar_route(
                    starts, targets, (pa[2], pa[3]), blk, vblk,
                    same_via_min_cells_sq, gx0, gy0, nx, ny, step, max_expansions=max_exp
                )
                if path is not None:
                    landed_on_trunk = path[-1] in valid_trunk
                    p_end = None if landed_on_trunk else pa
                    vias_added, trunk_pts = verify_and_commit_path(
                        nc, net_obj, pass_w, pass_clr, via_dia, via_drill,
                        pb, p_end, path, gx0, gy0, step, strict_verify=strict_v
                    )
                    if vias_added is not None:
                        return True, vias_added, trunk_pts

        return False, 0, []

    def route_entire_net(nc, allow_fine=True):
        """Routes all MST edges of a single net and returns (routed_count, total_count, vias, failed_edges)."""
        pads = net_pads[nc]
        pts = [(p[2], p[3]) for p in pads]
        edges = _prim_mst_edges(pts)

        comp_id = list(range(len(pads)))
        comp_pts = {i: set() for i in range(len(pads))}

        def _find_comp(i):
            while comp_id[i] != i:
                comp_id[i] = comp_id[comp_id[i]]
                i = comp_id[i]
            return i

        def _merge_comp(i, j, extra_pts=()):
            ri, rj = _find_comp(i), _find_comp(j)
            if ri != rj:
                comp_id[rj] = ri
                comp_pts[ri].update(comp_pts.pop(rj))
            comp_pts[ri].update(extra_pts)

        n_ok, n_vias = 0, 0
        failed_edges = []
        for ia, ib in edges:
            pa, pb = pads[ia], pads[ib]
            ra = _find_comp(ia)
            ok, v_add, trunk_pts = try_route_single_edge(nc, pa, pb, comp_pts[ra], allow_fine=allow_fine)
            if ok:
                _merge_comp(ia, ib, trunk_pts)
                n_ok += 1
                n_vias += v_add
            else:
                failed_edges.append((nc, ia, ib))

        return n_ok, len(edges), n_vias, failed_edges

    def ripup_net(nc):
        """Removes all tracks and vias belonging to net nc and syncs copper cache."""
        nonlocal routed_segs, routed_vias
        for t in list(board.GetTracks()):
            if t.GetNetCode() == nc:
                board.Remove(t)
        routed_segs, routed_vias = _collect_existing_copper(board)

    def find_blocking_signal_nets(target_nc, pa, pb, limit=3):
        """Finds closest non-protected signal nets obstructing pa, pb, or the corridor between them."""
        scores = {}
        ax, ay, bx, by = pa[2], pa[3], pb[2], pb[3]
        for l_idx in (0, 1):
            for nc, x1, y1, x2, y2, _ in routed_segs[l_idx]:
                if nc == target_nc:
                    continue
                nn = net_names.get(nc, "")
                if not nn or nn in ("GND", "PWR_12V"):
                    continue
                d_pa = point_to_seg_dist(ax, ay, x1, y1, x2, y2)
                d_pb = point_to_seg_dist(bx, by, x1, y1, x2, y2)
                d_line = seg_to_seg_dist(ax, ay, bx, by, x1, y1, x2, y2)
                d_min = min(d_pa, d_pb, d_line + 0.5)
                if d_min < 6.0:
                    if nc not in scores or d_min < scores[nc]:
                        scores[nc] = d_min
        ranked = sorted(scores.items(), key=lambda item: item[1])
        return [nc for nc, _ in ranked[:limit]]

    # -------------------------------------------------------------------------
    # Pass 1: Initial multi-grid routing of all nets
    # -------------------------------------------------------------------------
    total_conns = 0
    net_failed_map = {}

    for nc in ordered_nets:
        _, n_tot, _, failed_edges = route_entire_net(nc, allow_fine=True)
        total_conns += n_tot
        if failed_edges:
            net_failed_map[nc] = failed_edges

    # -------------------------------------------------------------------------
    # Pass 2: Targeted Rip-up-and-Reroute for any remaining unrouted edges
    # -------------------------------------------------------------------------
    for r_idx in range(MAX_RIPUP_ROUNDS):
        if not net_failed_map:
            break
        failed_nets = list(net_failed_map.keys())
        print(f"[Autorouter] Rip-up & reroute round {r_idx + 1}: {len(failed_nets)} net(s) pending...")

        for f_nc in failed_nets:
            if f_nc not in net_failed_map:
                continue
            f_edges = net_failed_map[f_nc]
            blockers = []
            for _, ia, ib in f_edges:
                pa, pb = net_pads[f_nc][ia], net_pads[f_nc][ib]
                for b_nc in find_blocking_signal_nets(f_nc, pa, pb, limit=2 + r_idx):
                    if b_nc not in blockers:
                        blockers.append(b_nc)

            if not blockers:
                continue

            # Rip up failed net + obstructing signal nets, then route failed net FIRST
            ripup_net(f_nc)
            for b_nc in blockers:
                ripup_net(b_nc)

            _, _, _, new_f_edges = route_entire_net(f_nc, allow_fine=True)
            if new_f_edges:
                net_failed_map[f_nc] = new_f_edges
            else:
                net_failed_map.pop(f_nc, None)

            for b_nc in blockers:
                _, _, _, b_failed = route_entire_net(b_nc, allow_fine=True)
                if b_failed:
                    net_failed_map[b_nc] = b_failed
                else:
                    net_failed_map.pop(b_nc, None)

    # Final summary
    failed_conns = []
    for nc, f_edges in net_failed_map.items():
        nn = net_names[nc]
        for _, ia, ib in f_edges:
            pa, pb = net_pads[nc][ia], net_pads[nc][ib]
            failed_conns.append(f"{nn}: {pa[7]}.{pa[8]} -> {pb[7]}.{pb[8]}")

    routed_conns = total_conns - len(failed_conns)
    signal_vias = sum(1 for t in board.GetTracks() if isinstance(t, pcbnew.PCB_VIA) and t.GetNetname() != "GND")
    print(
        f"[Autorouter] Routed {routed_conns}/{total_conns} connections "
        f"(signal/power vias: {signal_vias}, failed: {len(failed_conns)})"
    )
    for fc in failed_conns:
        print(f"  [Route WARNING] Unrouted: {fc}")
    return len(failed_conns)


# =============================================================================
# SILKSCREEN OVERLAP RESOLVER (EXACT HOLLOW-CIRCLE + GRAPHICS + PAD CHECK)
# =============================================================================

def _set_ref_style(ref, size_mm=SILK_SIZE_MM, thick_mm=SILK_THICK_MM):
    ref.SetTextSize(pcbnew.VECTOR2I(pcbnew.FromMM(size_mm), pcbnew.FromMM(size_mm)))
    ref.SetTextThickness(pcbnew.FromMM(thick_mm))
    if hasattr(ref, "SetKeepUpright"):
        ref.SetKeepUpright(True)
    if hasattr(ref, "SetTextAngleDegrees"):
        ref.SetTextAngleDegrees(0.0)
    elif hasattr(ref, "SetTextAngle"):
        try:
            ref.SetTextAngle(pcbnew.EDA_ANGLE(0.0, pcbnew.DEGREES_T))
        except Exception:
            pass
    if hasattr(ref, "SetHorizJustify") and hasattr(pcbnew, "GR_TEXT_H_ALIGN_CENTER"):
        ref.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_CENTER)
    if hasattr(ref, "SetVertJustify") and hasattr(pcbnew, "GR_TEXT_V_ALIGN_CENTER"):
        ref.SetVertJustify(pcbnew.GR_TEXT_V_ALIGN_CENTER)


def _collect_silk_obstacles(fps):
    """
    Extracts all F.Silkscreen graphic primitives across every footprint.
    Circles are kept as exact hollow rings so text can sit cleanly inside
    large circular components (TCT1..32) without false collisions.
    """
    circles = []  # (cx, cy, r, sw)
    segs = []     # (x1, y1, x2, y2, sw)
    rects = []    # fallback boxes (x0, y0, x1, y1)

    t_circle = getattr(pcbnew, "SHAPE_T_CIRCLE", None)
    t_seg = getattr(pcbnew, "SHAPE_T_SEGMENT", None)
    t_rect = getattr(pcbnew, "SHAPE_T_RECT", None)
    t_arc = getattr(pcbnew, "SHAPE_T_ARC", None)

    for fp in fps.values():
        for item in fp.GraphicalItems():
            if item.GetLayer() != pcbnew.F_SilkS:
                continue
            sw = pcbnew.ToMM(item.GetWidth()) if hasattr(item, "GetWidth") else 0.15
            sw = max(0.12, sw)
            shape = item.GetShape() if hasattr(item, "GetShape") else None

            if t_circle is not None and shape == t_circle:
                c = item.GetCenter()
                r = pcbnew.ToMM(item.GetRadius()) if hasattr(item, "GetRadius") else (
                    math.hypot(
                        pcbnew.ToMM(item.GetEnd().x - c.x),
                        pcbnew.ToMM(item.GetEnd().y - c.y),
                    )
                )
                circles.append((pcbnew.ToMM(c.x), pcbnew.ToMM(c.y), r, sw))
            elif t_seg is not None and shape == t_seg:
                s, e = item.GetStart(), item.GetEnd()
                segs.append((pcbnew.ToMM(s.x), pcbnew.ToMM(s.y), pcbnew.ToMM(e.x), pcbnew.ToMM(e.y), sw))
            elif t_rect is not None and shape == t_rect:
                x0, y0, x1, y1 = box_to_mm(item.GetBoundingBox())
                segs.append((x0, y0, x1, y0, sw))
                segs.append((x1, y0, x1, y1, sw))
                segs.append((x1, y1, x0, y1, sw))
                segs.append((x0, y1, x0, y0, sw))
            elif t_arc is not None and shape == t_arc:
                c = item.GetCenter()
                s = item.GetStart()
                r = math.hypot(pcbnew.ToMM(s.x - c.x), pcbnew.ToMM(s.y - c.y))
                circles.append((pcbnew.ToMM(c.x), pcbnew.ToMM(c.y), r, sw))
            else:
                rects.append(box_to_mm(item.GetBoundingBox()))

    return circles, segs, rects


def resolve_silkscreen_overlaps(board, fps, board_box):
    pad_boxes = [get_pad_bbox_mm(p) for fp in fps.values() for p in fp.Pads() if p.IsOnLayer(pcbnew.F_Cu)]
    silk_circles, silk_segs, silk_rects = _collect_silk_obstacles(fps)
    placed_ref_boxes = []
    prefer_bottom = {"CH_MCU33", "R_BCLK", "J_MCU_R", "CH_AFE", "R_B2", "C_HP2", "R_FB2", "R_IN2"}

    # Hide Value text on F.Silkscreen so it never causes DRC silk overlaps
    for fp in fps.values():
        val = fp.Value()
        if val and val.GetLayer() == pcbnew.F_SilkS:
            val.SetVisible(False)

    def hits_anything(rbox):
        if not box_inside(rbox, board_box, margin=0.60):
            return True
        for pbox in pad_boxes:
            if boxes_overlap(rbox, pbox, margin=SILK_PAD_CLR_MM):
                return True
        for cx, cy, r, sw in silk_circles:
            if box_intersects_hollow_circle(rbox, cx, cy, r, sw, margin=SILK_GFX_CLR_MM):
                return True
        for x1, y1, x2, y2, sw in silk_segs:
            if seg_to_box_dist(x1, y1, x2, y2, rbox) < (sw / 2.0) + SILK_GFX_CLR_MM:
                return True
        for sbox in silk_rects:
            if boxes_overlap(rbox, sbox, margin=SILK_GFX_CLR_MM):
                return True
        for obox in placed_ref_boxes:
            if boxes_overlap(rbox, obox, margin=SILK_GFX_CLR_MM):
                return True
        return False

    unresolved = []
    for ref_name in sorted(fps.keys()):
        fp = fps[ref_name]
        ref = fp.Reference()
        if ref is None:
            continue
        ref.SetLayer(pcbnew.F_SilkS)
        ref.SetVisible(True)

        x0, y0, x1, y1 = get_bbox_mm(fp)
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0

        placed = False
        for sz, th in ((SILK_SIZE_MM, SILK_THICK_MM), (SILK_SMALL_SIZE_MM, SILK_SMALL_THICK_MM)):
            _set_ref_style(ref, sz, th)
            ref.SetPosition(pt_mm(cx, cy))
            sample_box = box_to_mm(ref.GetBoundingBox())
            tw = max(0.8, sample_box[2] - sample_box[0])
            th_box = max(0.8, sample_box[3] - sample_box[1])

            candidates = []
            if ref_name.startswith("TCT"):
                for dy in (-3.2, 3.2, -4.0, 4.0, -2.5, 2.5, 0.0):
                    for dx in (0.0, -1.5, 1.5):
                        candidates.append((cx + dx, cy + dy))

            top_y = y0 - (th_box / 2.0) - 0.55
            bot_y = y1 + (th_box / 2.0) + 0.55
            left_x = x0 - (tw / 2.0) - 0.55
            right_x = x1 + (tw / 2.0) + 0.55

            if ref_name in prefer_bottom:
                primary = [(cx, bot_y), (cx, top_y), (left_x, cy), (right_x, cy)]
            else:
                primary = [(cx, top_y), (cx, bot_y), (left_x, cy), (right_x, cy)]
            candidates.extend(primary)

            for step_d in (0.9, 1.8, 2.8, 4.0, 5.5, 7.5):
                candidates.extend([
                    (cx, top_y - step_d),
                    (cx, bot_y + step_d),
                    (cx - step_d, top_y),
                    (cx + step_d, top_y),
                    (cx - step_d, bot_y),
                    (cx + step_d, bot_y),
                    (left_x - step_d, cy),
                    (right_x + step_d, cy),
                    (cx - step_d, top_y - step_d * 0.6),
                    (cx + step_d, top_y - step_d * 0.6),
                    (cx - step_d, bot_y + step_d * 0.6),
                    (cx + step_d, bot_y + step_d * 0.6),
                ])

            for tx, ty in candidates:
                ref.SetPosition(pt_mm(tx, ty))
                rbox = box_to_mm(ref.GetBoundingBox())
                if not hits_anything(rbox):
                    placed_ref_boxes.append(rbox)
                    placed = True
                    break

            if placed:
                break

        if not placed:
            ref.SetLayer(pcbnew.F_Fab)
            ref.SetPosition(pt_mm(cx, cy))
            unresolved.append(ref_name)

    print(
        f"[Silkscreen] Placed {len(placed_ref_boxes)} F.SilkS labels cleanly; "
        f"moved {len(unresolved)} crowded label(s) to F.Fab."
    )
    for r in unresolved:
        print(f"  [Silkscreen NOTE] {r} placed on F.Fab")
    return len(unresolved)


# =============================================================================
# PRE-SAVE DRC & CONNECTIVITY INVARIANT AUDIT
# =============================================================================

def audit_drc_invariants(board, fps, unrouted_from_router=0):
    # 1. Verify PWR_12V track widths >= 1.8000 mm
    pwr12_widths = []
    pwr12_bad = 0
    for t in board.GetTracks():
        if not isinstance(t, pcbnew.PCB_VIA) and t.GetNetname() == "PWR_12V":
            w = pcbnew.ToMM(t.GetWidth())
            pwr12_widths.append(w)
            if w < 1.8000 - 1e-6:
                pwr12_bad += 1

    min_12v_w = min(pwr12_widths) if pwr12_widths else 0.0
    print(
        f"[DRC Audit] PWR_12V tracks: {len(pwr12_widths)} segments, "
        f"min width = {min_12v_w:.4f} mm, violations (<1.80 mm) = {pwr12_bad}"
    )

    # 2. Verify global hole-to-hole spacing >= 0.2500 mm (board rule: 0.2495 mm)
    holes = []
    for t in board.GetTracks():
        if isinstance(t, pcbnew.PCB_VIA):
            p = t.GetPosition()
            holes.append((
                pcbnew.ToMM(p.x),
                pcbnew.ToMM(p.y),
                get_via_drill_mm(t),
                f"Via[{t.GetNetname()}]",
            ))
    for fp in fps.values():
        ref = fp.GetReference()
        for pad in fp.Pads():
            drill = get_pad_drill_mm(pad)
            if drill > 0.0:
                p = pad.GetPosition()
                holes.append((
                    pcbnew.ToMM(p.x),
                    pcbnew.ToMM(p.y),
                    drill,
                    f"{ref}.Pad{pad.GetNumber()}",
                ))

    min_h2h = 1e9
    h2h_bad = []
    n_h = len(holes)
    for i in range(n_h):
        x1, y1, d1, l1 = holes[i]
        for j in range(i + 1, n_h):
            x2, y2, d2, l2 = holes[j]
            edge_dist = math.hypot(x1 - x2, y1 - y2) - (d1 + d2) / 2.0
            if edge_dist < min_h2h:
                min_h2h = edge_dist
            if edge_dist < 0.2500:
                h2h_bad.append((edge_dist, l1, (x1, y1), l2, (x2, y2)))

    print(
        f"[DRC Audit] Drilled holes: {n_h}, "
        f"min hole-to-hole = {min_h2h:.4f} mm, violations (<0.25 mm) = {len(h2h_bad)}"
    )
    for dist, l1, p1, l2, p2 in h2h_bad[:10]:
        print(
            f"  [HOLE-TO-HOLE ERROR] {dist:.4f} mm between "
            f"{l1}@({p1[0]:.2f},{p1[1]:.2f}) and {l2}@({p2[0]:.2f},{p2[1]:.2f})"
        )

    # 3. Verify KiCad live connectivity (ratsnest / unconnected pads)
    unconnected_count = unrouted_from_router
    try:
        board.BuildConnectivity()
        conn = board.GetConnectivity()
        if conn is not None and hasattr(conn, "GetUnconnectedCount"):
            unconnected_count = conn.GetUnconnectedCount()
        print(f"[DRC Audit] KiCad connectivity unconnected pads/ratsnest = {unconnected_count}")
    except Exception:
        print(f"[DRC Audit] Router-reported unrouted connections = {unrouted_from_router}")

    return pwr12_bad + len(h2h_bad) + unconnected_count


# =============================================================================
# MAIN ENTRY POINT (SUPPORTS BOTH KICAD SCRIPTING CONSOLE & CLI)
# =============================================================================

def run_pipeline(board):
    fps = {fp.GetReference(): fp for fp in board.GetFootprints()}
    print(f"[Phonic Aegis v4.5] Loaded {len(fps)} footprints.")

    if RIPUP_EXISTING_ROUTES:
        ripup_existing_routes(board)

    board_box = layout_all_footprints(fps)
    overlap_issues = audit_placement_overlaps(fps, board_box)
    audit_and_fix_dmp_nets(board, fps)
    rebuild_edge_cuts(board, board_box)

    # Create/resize B.Cu GND zone before routing (defer final copper fill until after routing)
    ensure_gnd_zone(board, board_box, fill=False)

    # Fanout F.Cu-only SMD GND pads to B.Cu GND plane
    add_smd_gnd_fanout_vias(board, fps, board_box)

    # Route all signal & power nets (with 0.25 mm fallback + rip-up/reroute)
    unrouted = route_all_nets(board, fps, board_box) if RUN_AUTOROUTER else 0

    # Fill B.Cu GND copper pour cleanly around all final tracks and vias
    ensure_gnd_zone(board, board_box, fill=True)

    # Resolve all F.Silkscreen overlaps
    resolve_silkscreen_overlaps(board, fps, board_box)

    # Final pre-save invariant audit
    drc_issues = audit_drc_invariants(board, fps, unrouted_from_router=unrouted)
    total_issues = overlap_issues + drc_issues
    print(f"[Phonic Aegis v4.5] Pipeline complete. Audited invariant issues: {total_issues}")
    return total_issues


def main():
    board = None
    try:
        board = pcbnew.GetBoard()
    except Exception:
        board = None

    if board is not None and board.GetFileName():
        run_pipeline(board)
        try:
            pcbnew.Refresh()
        except Exception:
            pass
        print("[GUI] Board updated in KiCad PCB Editor. Press Ctrl+S to save.")
        return

    # Standalone CLI mode: python fix_phonic_aegis_v4_5.py input.kicad_pcb [output.kicad_pcb]
    if len(sys.argv) < 2:
        print("Usage: python fix_phonic_aegis_v4_5.py <input.kicad_pcb> [output.kicad_pcb]")
        sys.exit(1)

    in_path = os.path.abspath(sys.argv[1])
    out_path = os.path.abspath(sys.argv[2]) if len(sys.argv) >= 3 else in_path
    board = pcbnew.LoadBoard(in_path)
    run_pipeline(board)
    pcbnew.SaveBoard(out_path, board)
    print(f"[CLI] Saved updated PCB to: {out_path}")


if __name__ in ("__main__", "builtins"):
    main()