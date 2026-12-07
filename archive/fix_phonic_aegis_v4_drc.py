import os
import re
import sys
import math
import pcbnew

# =============================================================================
# PHONIC AEGIS v4.1 — Zero-Reroute DRC & Schematic Parity Post-Processor
# Compatible with KiCad 7 / 8 / 9 (CLI or PCB Editor Scripting Console)
# =============================================================================

# Safety margins (strictly above KiCad default silk/mask/edge DRC constraints)
SILK_EDGE_CLR_MM = 0.55      # Clearance from Edge.Cuts
SILK_MASK_CLR_MM = 0.30      # Extra margin outside pad solder mask opening
SILK_VIA_CLR_MM = 0.25       # Clearance around vias
SILK_INTER_CLR_MM = 0.20     # Clearance between silkscreen items of different footprints/text
SILK_SELF_CLR_MM = 0.14      # Clearance between non-corner-connected silk shapes in same footprint

# Reference text sizes to try in order: (height_mm, thickness_mm)
REF_TEXT_CANDIDATES = (
    (0.80, 0.15),
    (0.65, 0.13),
)

# Exact 1:1 RefDes mapping from PCB -> Schematic
# Note: If DRC reports 12V/5V net conflict on CB_PWR/CH_PWR, swap PWR1 <-> PWR2 below.
SINGLETON_REF_MAP = {
    "CB_AFE":      "CB_AFE1",
    "CH_AFE":      "CH_AFE1",
    "CB_MCU33":    "CB_MCU1",
    "CH_MCU33":    "CH_MCU1",
    "CB_PWR12":    "CB_PWR1",
    "CB_PWR5":     "CB_PWR2",
    "CH_PWR12":    "CH_PWR1",
    "CH_PWR5":     "CH_PWR2",
    "J_AMB_MIC":   "J_AMB_MIC1",
    "J_MCU_L":     "J_MCU_L1",
    "J_MCU_R":     "J_MCU_R1",
    "J_PIEZO":     "J_PIEZO1",
    "J_PWR":       "J_PWR1",
    "R_BCLK":      "R_BCLK1",
    "R_LRCK":      "R_LRCK1",
    "R_MCLK":      "R_MCLK1",
    "U_AFE":       "U_AFE1",
    "U_BME680":    "U_BME1",
    "U_BUCK":      "U_BUCK1",
    "U_MAX98357A": "U_MAX98357A1",
    "U_PCM1808":   "U_PCM1",
}

# 0-indexed PCB arrays -> 1-indexed Schematic arrays
ZERO_TO_ONE_PREFIXES = ("C_BLK", "R_DMP", "R_PWM")

# Exact schematic TCT RefDes assignment per HV_40KHZ_CHx net (4 transducers/channel)
SCHEMATIC_TCT_BY_NET = {
    "HV_40KHZ_CH0": ["TCT1",  "TCT5",  "TCT9",  "TCT13"],
    "HV_40KHZ_CH1": ["TCT17", "TCT21", "TCT25", "TCT29"],
    "HV_40KHZ_CH2": ["TCT2",  "TCT6",  "TCT10", "TCT14"],
    "HV_40KHZ_CH3": ["TCT18", "TCT22", "TCT26", "TCT30"],
    "HV_40KHZ_CH4": ["TCT3",  "TCT7",  "TCT11", "TCT15"],
    "HV_40KHZ_CH5": ["TCT19", "TCT23", "TCT27", "TCT31"],
    "HV_40KHZ_CH6": ["TCT4",  "TCT8",  "TCT12", "TCT16"],
    "HV_40KHZ_CH7": ["TCT20", "TCT24", "TCT28", "TCT32"],
}


# =============================================================================
# GEOMETRY & KICAD 7/8/9 API HELPERS
# =============================================================================

def to_mm_safe(val, default=0.0):
    """Safely converts KiCad internal units to mm, handling KiCad 9 std::optional None."""
    if val is None:
        return float(default)
    try:
        return float(pcbnew.ToMM(val))
    except TypeError:
        return float(default)


def pt_mm(x, y):
    return pcbnew.VECTOR2I(pcbnew.FromMM(float(x)), pcbnew.FromMM(float(y)))


def box_to_mm(bb):
    return (
        to_mm_safe(bb.GetLeft()),
        to_mm_safe(bb.GetTop()),
        to_mm_safe(bb.GetRight()),
        to_mm_safe(bb.GetBottom()),
    )


def get_fp_bbox_mm(fp):
    try:
        return box_to_mm(fp.GetBoundingBox(False, False))
    except TypeError:
        return box_to_mm(fp.GetBoundingBox())


def expand_box(box, margin):
    return (box[0] - margin, box[1] - margin, box[2] + margin, box[3] + margin)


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
    x0, y0, x1b, y1b = box
    return min(
        seg_to_seg_dist(x1, y1, x2, y2, x0, y0, x1b, y0),
        seg_to_seg_dist(x1, y1, x2, y2, x1b, y0, x1b, y1b),
        seg_to_seg_dist(x1, y1, x2, y2, x1b, y1b, x0, y1b),
        seg_to_seg_dist(x1, y1, x2, y2, x0, y1b, x0, y0),
    )


def box_intersects_circle_ring(box, cx, cy, r, half_stroke, filled=False):
    x0, y0, x1, y1 = box
    near_x = max(x0, min(cx, x1))
    near_y = max(y0, min(cy, y1))
    min_d = math.hypot(cx - near_x, cy - near_y)
    if filled:
        return min_d <= (r + half_stroke)
    max_d = max(
        math.hypot(cx - x0, cy - y0),
        math.hypot(cx - x1, cy - y0),
        math.hypot(cx - x0, cy - y1),
        math.hypot(cx - x1, cy - y1),
    )
    return (min_d <= r + half_stroke) and (max_d >= max(0.0, r - half_stroke))


def get_pad_drill_mm(pad):
    ds = pad.GetDrillSize()
    if ds is None:
        return 0.0
    return max(to_mm_safe(ds.x), to_mm_safe(ds.y))


def get_via_dia_mm(via):
    for getter in (
        lambda: via.GetWidth(pcbnew.F_Cu),
        lambda: via.GetWidth(),
        lambda: via.GetDiameter(),
    ):
        try:
            val = getter()
            if val is not None:
                return to_mm_safe(val, 0.60)
        except (TypeError, AttributeError):
            continue
    return 0.60


def set_text_angle_deg(txt, deg):
    if hasattr(pcbnew, "EDA_ANGLE") and hasattr(pcbnew, "DEGREES_T"):
        txt.SetTextAngle(pcbnew.EDA_ANGLE(float(deg), pcbnew.DEGREES_T))
    elif hasattr(txt, "SetTextAngleDegrees"):
        txt.SetTextAngleDegrees(float(deg))
    else:
        txt.SetTextAngle(int(deg * 10))


def set_text_style(txt, size_mm, thick_mm):
    txt.SetTextSize(pcbnew.VECTOR2I(pcbnew.FromMM(float(size_mm)), pcbnew.FromMM(float(size_mm))))
    txt.SetTextThickness(pcbnew.FromMM(float(thick_mm)))
    if hasattr(txt, "SetKeepUpright"):
        txt.SetKeepUpright(True)
    if hasattr(txt, "SetIsKnockout"):
        txt.SetIsKnockout(False)


def get_text_bbox_safe(txt, size_mm, thick_mm, angle_deg):
    """Returns conservative union of KiCad's bounding box and analytical text metrics."""
    bb = box_to_mm(txt.GetBoundingBox())
    pos = txt.GetPosition()
    cx, cy = to_mm_safe(pos.x), to_mm_safe(pos.y)
    s = txt.GetText() or ""
    est_w = max(size_mm, len(s) * size_mm * 0.88 + thick_mm * 2.0)
    est_h = size_mm * 1.25 + thick_mm * 2.0
    if int(round(angle_deg)) % 180 == 90:
        est_w, est_h = est_h, est_w
    est_bb = (cx - est_w / 2.0, cy - est_h / 2.0, cx + est_w / 2.0, cy + est_h / 2.0)
    return (
        min(bb[0], est_bb[0]),
        min(bb[1], est_bb[1]),
        max(bb[2], est_bb[2]),
        max(bb[3], est_bb[3]),
    )


def get_or_create_net(board, net_name):
    net = board.FindNet(net_name)
    if net is not None:
        return net
    net = pcbnew.NETINFO_ITEM(board, net_name)
    board.Add(net)
    created = board.FindNet(net_name)
    return created if created is not None else net


def get_board_edge_geometry(board):
    edge_segs = []
    xs, ys = [], []
    for item in board.GetDrawings():
        if item.GetLayer() != pcbnew.Edge_Cuts:
            continue
        bb = box_to_mm(item.GetBoundingBox())
        xs += [bb[0], bb[2]]
        ys += [bb[1], bb[3]]
        if hasattr(item, "GetShape") and item.GetShape() == pcbnew.SHAPE_T_SEGMENT:
            s, e = item.GetStart(), item.GetEnd()
            edge_segs.append((to_mm_safe(s.x), to_mm_safe(s.y), to_mm_safe(e.x), to_mm_safe(e.y)))
        else:
            x0, y0, x1, y1 = bb
            edge_segs += [
                (x0, y0, x1, y0),
                (x1, y0, x1, y1),
                (x1, y1, x0, y1),
                (x0, y1, x0, y0),
            ]
    if not xs:
        raise RuntimeError("No Edge.Cuts outline found on board.")
    board_box = (min(xs), min(ys), max(xs), max(ys))
    return edge_segs, board_box


# =============================================================================
# STEP 1: FIX ALL 126 FOOTPRINT / SCHEMATIC PARITY ERRORS (IDEMPOTENT)
# =============================================================================

def two_pass_rename(board, rename_pairs):
    changes = [(fp, new_ref) for fp, new_ref in rename_pairs if fp.GetReference() != new_ref]
    if not changes:
        return 0
    for idx, (fp, _) in enumerate(changes):
        fp.SetReference(f"__TMP_RN_{idx}__")
    for fp, new_ref in changes:
        fp.SetReference(new_ref)
    return len(changes)


def fix_footprint_schematic_parity(board):
    fps = {fp.GetReference(): fp for fp in board.GetFootprints()}
    rename_pairs = []

    # 1A. Singleton & module RefDes alignment (21 footprints)
    singleton_count = 0
    for old_ref, new_ref in SINGLETON_REF_MAP.items():
        if old_ref in fps and new_ref not in fps:
            rename_pairs.append((fps[old_ref], new_ref))
            singleton_count += 1

    # 1B. 0-indexed -> 1-indexed channel arrays (C_BLK0..7, R_DMP0..7, R_PWM0..7)
    array_shift_count = 0
    for prefix in ZERO_TO_ONE_PREFIXES:
        if f"{prefix}0" in fps and f"{prefix}8" not in fps:
            for ch in range(8):
                old_ref = f"{prefix}{ch}"
                new_ref = f"{prefix}{ch + 1}"
                if old_ref in fps:
                    rename_pairs.append((fps[old_ref], new_ref))
                    array_shift_count += 1

    # 1C. TCT1..TCT32 RefDes sync based on actual routed Pad 1 HV_40KHZ_CHx net
    tct_by_net = {net: [] for net in SCHEMATIC_TCT_BY_NET}
    for ref, fp in fps.items():
        m = re.match(r"^TCT(\d+)$", ref)
        if not m:
            continue
        hv_net = None
        for pad in fp.Pads():
            nn = pad.GetNetname()
            if nn in SCHEMATIC_TCT_BY_NET:
                hv_net = nn
                break
        if hv_net is not None:
            tct_by_net[hv_net].append((int(m.group(1)), fp))

    tct_rename_count = 0
    for hv_net, target_refs in SCHEMATIC_TCT_BY_NET.items():
        group = [fp for _, fp in sorted(tct_by_net[hv_net], key=lambda item: item[0])]
        if len(group) != len(target_refs):
            print(
                f"[Parity WARNING] Net {hv_net}: found {len(group)} TCT footprints, "
                f"expected {len(target_refs)}; skipping this channel."
            )
            continue
        target_set = set(target_refs)
        used = set()
        unmatched_fps = []
        for fp in group:
            if fp.GetReference() in target_set and fp.GetReference() not in used:
                used.add(fp.GetReference())
            else:
                unmatched_fps.append(fp)
        remaining_targets = [r for r in target_refs if r not in used]
        for fp, new_ref in zip(unmatched_fps, remaining_targets):
            rename_pairs.append((fp, new_ref))
            tct_rename_count += 1

    total_renamed = two_pass_rename(board, rename_pairs)
    print(
        f"[Parity] Renamed {total_renamed} footprint(s) "
        f"(singletons: {singleton_count}, 0->1 arrays: {array_shift_count}, TCT sync: {tct_rename_count})."
    )

    # 1D. Assign schematic NC single-pad nets to U_DRV1..4 Pad 1 and Pad 8
    fps_after = {fp.GetReference(): fp for fp in board.GetFootprints()}
    nc_fixed = 0
    for drv_idx in range(1, 5):
        ref = f"U_DRV{drv_idx}"
        if ref not in fps_after:
            continue
        fp = fps_after[ref]
        for pin_num in ("1", "8"):
            pad = next((p for p in fp.Pads() if p.GetNumber() == pin_num), None)
            if pad is None:
                continue
            target_net_name = f"unconnected-({ref}-NC_{pin_num}-Pad{pin_num})"
            if pad.GetNetname() != target_net_name:
                net = get_or_create_net(board, target_net_name)
                pad.SetNet(net)
                nc_fixed += 1

    print(f"[Parity] Assigned {nc_fixed} U_DRV NC pad net(s).")


# =============================================================================
# STEP 2: SILKSCREEN PRIMITIVE EXTRACTION & COLLISION PREDICATES
# =============================================================================

def collect_solder_mask_keepouts(board):
    ds = board.GetDesignSettings()
    global_mask = to_mm_safe(getattr(ds, "m_SolderMaskMargin", None), 0.05)
    global_silk_clr = to_mm_safe(getattr(ds, "m_SilkClearance", None), 0.15)
    eff_mask_clr = max(SILK_MASK_CLR_MM, global_silk_clr + 0.12)

    keepouts = {pcbnew.F_SilkS: [], pcbnew.B_SilkS: []}

    for fp in board.GetFootprints():
        for pad in fp.Pads():
            pbox = box_to_mm(pad.GetBoundingBox())
            local_mask = 0.0
            if hasattr(pad, "GetLocalSolderMaskMargin"):
                local_mask = to_mm_safe(pad.GetLocalSolderMaskMargin(), 0.0)
            mask_exp = max(0.0, global_mask, local_mask)
            pad_drill = get_pad_drill_mm(pad)
            if pad_drill > 0.0:
                pp = pad.GetPosition()
                px, py = to_mm_safe(pp.x), to_mm_safe(pp.y)
                hr = pad_drill / 2.0
                pbox = (
                    min(pbox[0], px - hr),
                    min(pbox[1], py - hr),
                    max(pbox[2], px + hr),
                    max(pbox[3], py + hr),
                )
            inflated = expand_box(pbox, mask_exp + eff_mask_clr)
            if pad.IsOnLayer(pcbnew.F_Mask) or pad.IsOnLayer(pcbnew.F_Cu) or pad_drill > 0.0:
                keepouts[pcbnew.F_SilkS].append(inflated)
            if pad.IsOnLayer(pcbnew.B_Mask) or pad.IsOnLayer(pcbnew.B_Cu) or pad_drill > 0.0:
                keepouts[pcbnew.B_SilkS].append(inflated)

    for trk in board.GetTracks():
        if isinstance(trk, pcbnew.PCB_VIA):
            p = trk.GetPosition()
            vx, vy = to_mm_safe(p.x), to_mm_safe(p.y)
            r = (get_via_dia_mm(trk) / 2.0) + SILK_VIA_CLR_MM
            vbox = (vx - r, vy - r, vx + r, vy + r)
            keepouts[pcbnew.F_SilkS].append(vbox)
            keepouts[pcbnew.B_SilkS].append(vbox)

    return keepouts


def shape_to_primitives(item):
    sw = 0.12
    if hasattr(item, "GetWidth"):
        try:
            sw = max(0.10, to_mm_safe(item.GetWidth(), 0.12))
        except TypeError:
            sw = 0.12
    bb = box_to_mm(item.GetBoundingBox())
    stype = item.GetShape() if hasattr(item, "GetShape") else None
    filled = bool(item.IsFilled()) if hasattr(item, "IsFilled") else False

    if stype == pcbnew.SHAPE_T_SEGMENT:
        s, e = item.GetStart(), item.GetEnd()
        return [("seg", to_mm_safe(s.x), to_mm_safe(s.y), to_mm_safe(e.x), to_mm_safe(e.y), sw)]

    if stype == pcbnew.SHAPE_T_RECT:
        if filled:
            return [("box", bb[0], bb[1], bb[2], bb[3], sw)]
        inset = sw / 2.0
        x0, y0, x1, y1 = bb[0] + inset, bb[1] + inset, bb[2] - inset, bb[3] - inset
        if x1 <= x0 or y1 <= y0:
            return [("box", bb[0], bb[1], bb[2], bb[3], sw)]
        return [
            ("seg", x0, y0, x1, y0, sw),
            ("seg", x1, y0, x1, y1, sw),
            ("seg", x1, y1, x0, y1, sw),
            ("seg", x0, y1, x0, y0, sw),
        ]

    if stype == pcbnew.SHAPE_T_CIRCLE:
        c = item.GetCenter()
        cx, cy = to_mm_safe(c.x), to_mm_safe(c.y)
        fallback_r = max((bb[2] - bb[0]), (bb[3] - bb[1])) / 2.0
        r = to_mm_safe(item.GetRadius(), fallback_r) if hasattr(item, "GetRadius") else fallback_r
        return [("circle", cx, cy, r, sw, filled)]

    return [("box", bb[0], bb[1], bb[2], bb[3], sw)]


def prim_hits_box(prim, box, extra_clr=0.0):
    kind = prim[0]
    if kind == "seg":
        _, x1, y1, x2, y2, sw = prim
        return seg_to_box_dist(x1, y1, x2, y2, box) < (sw / 2.0 + extra_clr)
    if kind == "circle":
        _, cx, cy, r, sw, filled = prim
        return box_intersects_circle_ring(box, cx, cy, r, (sw / 2.0) + extra_clr, filled=filled)
    _, x0, y0, x1, y1, _ = prim
    return boxes_overlap((x0, y0, x1, y1), box, margin=extra_clr)


def prim_hits_edges(prim, edge_segs, board_box, edge_clr):
    kind = prim[0]
    if kind == "seg":
        _, x1, y1, x2, y2, sw = prim
        req = (sw / 2.0) + edge_clr
        pbox = (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
        if not box_inside(pbox, board_box, margin=req):
            return True
        for ex1, ey1, ex2, ey2 in edge_segs:
            if seg_to_seg_dist(x1, y1, x2, y2, ex1, ey1, ex2, ey2) < req:
                return True
        return False

    if kind == "circle":
        _, cx, cy, r, sw, _ = prim
        req = (sw / 2.0) + edge_clr
        cbox = (cx - r, cy - r, cx + r, cy + r)
        if not box_inside(cbox, board_box, margin=req):
            return True
        for ex1, ey1, ex2, ey2 in edge_segs:
            if point_to_seg_dist(cx, cy, ex1, ey1, ex2, ey2) < (r + req):
                return True
        return False

    _, x0, y0, x1, y1, _ = prim
    if not box_inside((x0, y0, x1, y1), board_box, margin=edge_clr):
        return True
    for ex1, ey1, ex2, ey2 in edge_segs:
        if seg_to_box_dist(ex1, ey1, ex2, ey2, (x0, y0, x1, y1)) < edge_clr:
            return True
    return False


def _segs_valid_corner(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
    tol = 0.02
    shared = None
    for (pa, oa), (pb, ob) in (
        (((ax1, ay1), (ax2, ay2)), ((bx1, by1), (bx2, by2))),
        (((ax1, ay1), (ax2, ay2)), ((bx2, by2), (bx1, by1))),
        (((ax2, ay2), (ax1, ay1)), ((bx1, by1), (bx2, by2))),
        (((ax2, ay2), (ax1, ay1)), ((bx2, by2), (bx1, by1))),
    ):
        if math.hypot(pa[0] - pb[0], pa[1] - pb[1]) <= tol:
            shared = (pa, oa, ob)
            break
    if shared is None:
        return False
    p, oa, ob = shared
    va = (oa[0] - p[0], oa[1] - p[1])
    vb = (ob[0] - p[0], ob[1] - p[1])
    la, lb = math.hypot(*va), math.hypot(*vb)
    if la < 1e-6 or lb < 1e-6:
        return False
    cos_ang = (va[0] * vb[0] + va[1] * vb[1]) / (la * lb)
    return cos_ang < 0.90


def prims_conflict(p1, p2, same_fp=False):
    clr = SILK_SELF_CLR_MM if same_fp else SILK_INTER_CLR_MM
    k1, k2 = p1[0], p2[0]

    if k1 == "seg" and k2 == "seg":
        _, ax1, ay1, ax2, ay2, sw1 = p1
        _, bx1, by1, bx2, by2, sw2 = p2
        if same_fp and _segs_valid_corner(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
            return False
        return seg_to_seg_dist(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2) < ((sw1 + sw2) / 2.0 + clr)

    def _bbox(p):
        if p[0] == "seg":
            _, x1, y1, x2, y2, sw = p
            return (min(x1, x2) - sw / 2.0, min(y1, y2) - sw / 2.0, max(x1, x2) + sw / 2.0, max(y1, y2) + sw / 2.0)
        if p[0] == "circle":
            _, cx, cy, r, sw, _ = p
            rr = r + sw / 2.0
            return (cx - rr, cy - rr, cx + rr, cy + rr)
        return (p[1], p[2], p[3], p[4])

    if not boxes_overlap(_bbox(p1), _bbox(p2), margin=clr):
        return False
    if k1 == "seg":
        return prim_hits_box(p1, _bbox(p2), extra_clr=clr)
    if k2 == "seg":
        return prim_hits_box(p2, _bbox(p1), extra_clr=clr)
    return True


def _fab_layer_for_silk(silk_layer):
    return pcbnew.F_Fab if silk_layer == pcbnew.F_SilkS else pcbnew.B_Fab


def _is_text_item(item):
    text_types = [pcbnew.PCB_TEXT]
    for attr in ("FP_TEXT", "PCB_TEXTBOX", "PCB_FIELD"):
        t = getattr(pcbnew, attr, None)
        if t is not None:
            text_types.append(t)
    return isinstance(item, tuple(text_types))


# =============================================================================
# STEP 3: SANITIZE BOARD-LEVEL & FOOTPRINT SILKSCREEN GRAPHICS
# =============================================================================

def sanitize_silkscreen_graphics(board, edge_segs, board_box, mask_keepouts):
    kept_prims = {pcbnew.F_SilkS: [], pcbnew.B_SilkS: []}
    moved_fp_shapes = 0
    moved_board_items = 0
    hidden_extra_fields = 0

    # 3A. Hide / move non-Reference footprint fields off silkscreen
    for fp in board.GetFootprints():
        ref_item = fp.Reference()
        val_item = fp.Value()
        if val_item.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS):
            val_item.SetLayer(_fab_layer_for_silk(val_item.GetLayer()))
        val_item.SetVisible(False)

        if hasattr(fp, "GetFields"):
            for fld in fp.GetFields():
                if fld is ref_item:
                    continue
                if fld.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS):
                    fld.SetLayer(_fab_layer_for_silk(fld.GetLayer()))
                    fld.SetVisible(False)
                    hidden_extra_fields += 1

        for item in list(fp.GraphicalItems()):
            if item is ref_item:
                continue
            layer = item.GetLayer()
            if layer not in (pcbnew.F_SilkS, pcbnew.B_SilkS):
                continue
            if _is_text_item(item):
                item.SetLayer(_fab_layer_for_silk(layer))
                item.SetVisible(False)
                hidden_extra_fields += 1

    # 3B. Sanitize footprint graphical silkscreen shapes
    for fp in board.GetFootprints():
        owner = fp.GetReference()
        ref_item = fp.Reference()
        for item in list(fp.GraphicalItems()):
            if item is ref_item or _is_text_item(item):
                continue
            layer = item.GetLayer()
            if layer not in (pcbnew.F_SilkS, pcbnew.B_SilkS):
                continue
            prims = shape_to_primitives(item)
            bad = False

            for p in prims:
                if prim_hits_edges(p, edge_segs, board_box, SILK_EDGE_CLR_MM):
                    bad = True
                    break

            if not bad:
                for p in prims:
                    for mbox in mask_keepouts[layer]:
                        if prim_hits_box(p, mbox, extra_clr=0.0):
                            bad = True
                            break
                    if bad:
                        break

            if not bad:
                for other_owner, other_prims in kept_prims[layer]:
                    same_fp = (other_owner == owner)
                    for p1 in prims:
                        for p2 in other_prims:
                            if prims_conflict(p1, p2, same_fp=same_fp):
                                bad = True
                                break
                        if bad:
                            break
                    if bad:
                        break

            if bad:
                item.SetLayer(_fab_layer_for_silk(layer))
                moved_fp_shapes += 1
            else:
                kept_prims[layer].append((owner, prims))

    # 3C. Sanitize board-level silkscreen drawings / text
    for item in list(board.GetDrawings()):
        layer = item.GetLayer()
        if layer not in (pcbnew.F_SilkS, pcbnew.B_SilkS):
            continue

        if _is_text_item(item):
            bb = box_to_mm(item.GetBoundingBox())
            bad = (
                not box_inside(bb, board_box, margin=SILK_EDGE_CLR_MM)
                or any(seg_to_box_dist(ex1, ey1, ex2, ey2, bb) < SILK_EDGE_CLR_MM for ex1, ey1, ex2, ey2 in edge_segs)
                or any(boxes_overlap(bb, mbox) for mbox in mask_keepouts[layer])
                or any(prim_hits_box(p, bb, SILK_INTER_CLR_MM) for _, pl in kept_prims[layer] for p in pl)
            )
            if bad:
                pos = item.GetPosition()
                px, py = to_mm_safe(pos.x), to_mm_safe(pos.y)
                dx = max(0.0, (board_box[0] + SILK_EDGE_CLR_MM + 0.5) - bb[0]) - max(0.0, bb[2] - (board_box[2] - SILK_EDGE_CLR_MM - 0.5))
                dy = max(0.0, (board_box[1] + SILK_EDGE_CLR_MM + 0.5) - bb[1]) - max(0.0, bb[3] - (board_box[3] - SILK_EDGE_CLR_MM - 0.5))
                nudged_ok = False
                if abs(dx) > 1e-3 or abs(dy) > 1e-3:
                    item.SetPosition(pt_mm(px + dx, py + dy))
                    nbb = box_to_mm(item.GetBoundingBox())
                    nudged_ok = (
                        box_inside(nbb, board_box, margin=SILK_EDGE_CLR_MM)
                        and not any(boxes_overlap(nbb, mbox) for mbox in mask_keepouts[layer])
                        and not any(prim_hits_box(p, nbb, SILK_INTER_CLR_MM) for _, pl in kept_prims[layer] for p in pl)
                    )
                if not nudged_ok:
                    item.SetPosition(pt_mm(px, py))
                    item.SetLayer(_fab_layer_for_silk(layer))
                    moved_board_items += 1
                else:
                    nbb = box_to_mm(item.GetBoundingBox())
                    kept_prims[layer].append(("__BOARD__", [("box", nbb[0], nbb[1], nbb[2], nbb[3], 0.15)]))
            else:
                kept_prims[layer].append(("__BOARD__", [("box", bb[0], bb[1], bb[2], bb[3], 0.15)]))
        else:
            prims = shape_to_primitives(item)
            bad = any(prim_hits_edges(p, edge_segs, board_box, SILK_EDGE_CLR_MM) for p in prims)
            if not bad:
                bad = any(prim_hits_box(p, mbox) for p in prims for mbox in mask_keepouts[layer])
            if not bad:
                bad = any(
                    prims_conflict(p1, p2, same_fp=False)
                    for _, other_prims in kept_prims[layer]
                    for p1 in prims
                    for p2 in other_prims
                )
            if bad:
                item.SetLayer(_fab_layer_for_silk(layer))
                moved_board_items += 1
            else:
                kept_prims[layer].append(("__BOARD__", prims))

    print(
        f"[Silkscreen Graphics] Moved to Fab — footprint shapes: {moved_fp_shapes}, "
        f"board items: {moved_board_items}, non-ref fields hidden: {hidden_extra_fields}."
    )
    return kept_prims


# =============================================================================
# STEP 4: COLLISION-FREE REFERENCE DESIGNATOR PLACEMENT
# =============================================================================

def place_references_cleanly(board, edge_segs, board_box, mask_keepouts, kept_prims):
    placed_ref_boxes = {pcbnew.F_SilkS: [], pcbnew.B_SilkS: []}
    placed_silk = 0
    moved_to_fab = []

    def _fp_sort_key(f):
        b = get_fp_bbox_mm(f)
        return ((b[2] - b[0]) * (b[3] - b[1]), f.GetReference())

    fps = sorted(board.GetFootprints(), key=_fp_sort_key)

    angles = (0.0, 90.0)
    dirs = (
        (0.0, -1.0), (0.0, 1.0), (-1.0, 0.0), (1.0, 0.0),
        (-0.707, -0.707), (0.707, -0.707), (-0.707, 0.707), (0.707, 0.707),
        (-0.35, -0.94), (0.35, -0.94), (-0.35, 0.94), (0.35, 0.94),
    )
    radial_steps = (0.5, 1.0, 1.5, 2.1, 2.8, 3.6, 4.5, 5.5, 6.8, 8.2)

    for fp in fps:
        ref = fp.Reference()
        silk_layer = pcbnew.B_SilkS if fp.IsFlipped() else pcbnew.F_SilkS
        ref.SetLayer(silk_layer)
        ref.SetVisible(True)

        pad_boxes = [box_to_mm(p.GetBoundingBox()) for p in fp.Pads()]
        if pad_boxes:
            fx0 = min(b[0] for b in pad_boxes)
            fy0 = min(b[1] for b in pad_boxes)
            fx1 = max(b[2] for b in pad_boxes)
            fy1 = max(b[3] for b in pad_boxes)
        else:
            fx0, fy0, fx1, fy1 = get_fp_bbox_mm(fp)
        cx, cy = (fx0 + fx1) / 2.0, (fy0 + fy1) / 2.0
        half_w, half_h = (fx1 - fx0) / 2.0, (fy1 - fy0) / 2.0

        found = False
        for sz, th in REF_TEXT_CANDIDATES:
            set_text_style(ref, sz, th)
            for step in radial_steps:
                for ux, uy in dirs:
                    tx = cx + ux * (half_w + step)
                    ty = cy + uy * (half_h + step)
                    for ang in angles:
                        ref.SetPosition(pt_mm(tx, ty))
                        set_text_angle_deg(ref, ang)
                        tbox = get_text_bbox_safe(ref, sz, th, ang)

                        if not box_inside(tbox, board_box, margin=SILK_EDGE_CLR_MM + 0.15):
                            continue
                        if any(
                            seg_to_box_dist(ex1, ey1, ex2, ey2, tbox) < (SILK_EDGE_CLR_MM + 0.10)
                            for ex1, ey1, ex2, ey2 in edge_segs
                        ):
                            continue
                        if any(boxes_overlap(tbox, mbox, margin=0.05) for mbox in mask_keepouts[silk_layer]):
                            continue
                        if any(
                            prim_hits_box(p, tbox, extra_clr=SILK_INTER_CLR_MM)
                            for _, pl in kept_prims[silk_layer]
                            for p in pl
                        ):
                            continue
                        if any(
                            boxes_overlap(tbox, rbox, margin=SILK_INTER_CLR_MM)
                            for rbox in placed_ref_boxes[silk_layer]
                        ):
                            continue

                        placed_ref_boxes[silk_layer].append(tbox)
                        placed_silk += 1
                        found = True
                        break
                    if found:
                        break
                if found:
                    break
            if found:
                break

        if not found:
            ref.SetLayer(_fab_layer_for_silk(silk_layer))
            set_text_style(ref, 0.65, 0.13)
            ref.SetPosition(pt_mm(cx, cy))
            set_text_angle_deg(ref, 0.0)
            moved_to_fab.append(fp.GetReference())

    print(
        f"[Silkscreen Refs] Placed cleanly on silkscreen: {placed_silk}, "
        f"Moved to Fab (ultra-dense): {len(moved_to_fab)}"
    )
    if moved_to_fab:
        print(f"  Moved to Fab: {', '.join(moved_to_fab)}")


# =============================================================================
# STEP 5: SELF-AUDIT & MAIN ENTRYPOINT
# =============================================================================

def audit_board_state(board):
    fps = {fp.GetReference(): fp for fp in board.GetFootprints()}
    missing_expected = []
    for target in SINGLETON_REF_MAP.values():
        if target not in fps:
            missing_expected.append(target)
    for prefix in ZERO_TO_ONE_PREFIXES:
        for ch in range(1, 9):
            if f"{prefix}{ch}" not in fps:
                missing_expected.append(f"{prefix}{ch}")
    for hv_net, tct_list in SCHEMATIC_TCT_BY_NET.items():
        for ref in tct_list:
            if ref not in fps:
                missing_expected.append(ref)
            else:
                pad_nets = {p.GetNetname() for p in fps[ref].Pads()}
                if hv_net not in pad_nets:
                    print(f"[Audit ERROR] {ref} missing expected net {hv_net} (has {pad_nets})")

    print(f"[Audit] Total footprints: {len(fps)}, Missing expected schematic refs: {len(missing_expected)}")
    if missing_expected:
        print(f"  Missing: {', '.join(sorted(missing_expected))}")


def process_board(board):
    edge_segs, board_box = get_board_edge_geometry(board)
    print(
        f"[Board] Outline: {board_box[2] - board_box[0]:.2f} x {board_box[3] - board_box[1]:.2f} mm "
        f"({len(board.GetFootprints())} footprints, {len(board.GetTracks())} tracks/vias preserved)"
    )

    fix_footprint_schematic_parity(board)
    mask_keepouts = collect_solder_mask_keepouts(board)
    kept_prims = sanitize_silkscreen_graphics(board, edge_segs, board_box, mask_keepouts)
    place_references_cleanly(board, edge_segs, board_box, mask_keepouts, kept_prims)
    audit_board_state(board)


def main():
    if len(sys.argv) >= 2 and sys.argv[1].endswith(".kicad_pcb"):
        in_path = os.path.abspath(sys.argv[1])
        in_place = "--in-place" in sys.argv[2:]
        out_path = in_path if in_place else in_path.replace(".kicad_pcb", "_drc_clean.kicad_pcb")
        board = pcbnew.LoadBoard(in_path)
        process_board(board)
        pcbnew.SaveBoard(out_path, board)
        print(f"[Saved] {out_path}")
    else:
        board = pcbnew.GetBoard()
        if board is None:
            print("Usage: python fix_phonic_aegis_v4_drc.py phonic_aegis_v4_1.kicad_pcb [--in-place]")
            sys.exit(1)
        process_board(board)
        pcbnew.Refresh()
        print("[Done] Board updated in KiCad PCB Editor. Press Ctrl+S to save, then re-run DRC.")


if __name__ == "__main__":
    main()