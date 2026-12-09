#!/usr/bin/env python3
"""
Phonic Aegis — Native KiCad 9 (pcbnew) Copper Parasitic & 2-Layer Return-Path Extractor
Extracts directly from .kicad_pcb geometry:
  1. Per-net copper length, R_dc (1 oz, 25 C), via count, and loop inductance L.
  2. 2-Layer B.Cu ground-plane integrity (non-GND routing slots + copper pour detection).
  3. High-di/dt TX (PWM/DRV/TCT) vs. Sensitive Analog (AFE/PIEZO/MIC) clearance & overlaps.
"""
import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

import pcbnew

COPPER_RHO_OHM_MM = 1.724e-5  # Annealed Cu @ 25 C (Ohm*mm)
COPPER_THICK_MM = 0.035       # 1 oz copper (35 um)
L_TRACE_NH_PER_MM = 0.80      # 2-layer FR4 trace self-inductance (~0.8 nH/mm)
L_VIA_NH = 0.60               # Standard 0.3 mm drill / 1.6 mm FR4 via inductance
R_VIA_OHM = 0.0015            # Plated via barrel resistance

TX_TOKENS = (
    "PWM", "U_DRV", "DRV", "TCT", "R_DMP", "C_BLK", "R_PWM", "LC_BLK",
    "CH0", "CH1", "CH2", "CH3", "CH4", "CH5", "CH6", "CH7",
)
AFE_TOKENS = (
    "U_AFE", "AFE", "J_PIEZO", "PIEZO", "J_AMB", "MIC",
    "C_HP", "R_IN", "R_FB", "R_B1", "R_B2", "RX", "ECHO", "CMRR", "VREF_1V65", "STR_AC", "THY_AC",
)
PWR_TOKENS = ("GND", "PWR", "VCC", "VDD", "5V", "3V3", "12V", "24V", "VBUS", "VIN")


def _cross2d(ax, ay, bx, by):
    return ax * by - ay * bx


def _point_seg_dist(px, py, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 < 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _segs_intersect(a, b):
    x1, y1, x2, y2 = a
    x3, y3, x4, y4 = b
    d1 = _cross2d(x4 - x3, y4 - y3, x1 - x3, y1 - y3)
    d2 = _cross2d(x4 - x3, y4 - y3, x2 - x3, y2 - y3)
    d3 = _cross2d(x2 - x1, y2 - y1, x3 - x1, y3 - y1)
    d4 = _cross2d(x2 - x1, y2 - y1, x4 - x1, y4 - y1)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))


def seg_to_seg_dist(a, b):
    if _segs_intersect(a, b):
        return 0.0
    x1, y1, x2, y2 = a
    x3, y3, x4, y4 = b
    return min(
        _point_seg_dist(x1, y1, x3, y3, x4, y4),
        _point_seg_dist(x2, y2, x3, y3, x4, y4),
        _point_seg_dist(x3, y3, x1, y1, x2, y2),
        _point_seg_dist(x4, y4, x1, y1, x2, y2),
    )


def classify_net(name: str) -> str:
    u = name.strip().upper()
    if not u or u == "GND" or any(tok in u for tok in PWR_TOKENS):
        return "POWER_GND"
    if any(tok in u for tok in AFE_TOKENS):
        return "AFE_ANALOG"
    if any(tok in u for tok in TX_TOKENS):
        return "TX_HIGH_DIDT"
    return "OTHER"


def analyze_pcb(pcb_path: Path) -> dict:
    board = pcbnew.LoadBoard(str(pcb_path))
    afe_pad_nets = set()
    for fp in board.GetFootprints():
        if any(k in (fp.GetReference()+fp.GetValue()).upper() for k in ("U_AFE","MCP6002","J_PIEZO","J_AMB")):
            for pad in fp.Pads():
                nn = pad.GetNetname().strip()
                if nn and not any(tok in nn.upper() for tok in PWR_TOKENS): afe_pad_nets.add(nn)

    net_stats = defaultdict(
        lambda: {"len_mm": 0.0, "r_ohm": 0.0, "l_nh": 0.0, "vias": 0, "bcu_len_mm": 0.0, "segs": 0}
    )
    tx_segs = []
    afe_segs = []
    total_fcu_mm = 0.0
    total_bcu_signal_mm = 0.0
    total_bcu_gnd_mm = 0.0
    total_vias = 0

    for trk in board.GetTracks():
        cls = trk.GetClass()
        net_name = trk.GetNetname().strip() or "UNCONNECTED"

        if cls == "PCB_VIA":
            net_stats[net_name]["vias"] += 1
            net_stats[net_name]["r_ohm"] += R_VIA_OHM
            net_stats[net_name]["l_nh"] += L_VIA_NH
            total_vias += 1
            continue

        if cls not in ("PCB_TRACK", "PCB_ARC"):
            continue

        p1 = trk.GetStart()
        p2 = trk.GetEnd()
        x1, y1 = pcbnew.ToMM(p1.x), pcbnew.ToMM(p1.y)
        x2, y2 = pcbnew.ToMM(p2.x), pcbnew.ToMM(p2.y)
        try:
            length = pcbnew.ToMM(trk.GetLength())
        except Exception:
            length = math.hypot(x2 - x1, y2 - y1)

        if length < 1e-6:
            continue

        w = max(pcbnew.ToMM(trk.GetWidth()), 0.05)
        layer = trk.GetLayerName()

        r_seg = COPPER_RHO_OHM_MM * length / (w * COPPER_THICK_MM)
        l_seg = L_TRACE_NH_PER_MM * length

        st = net_stats[net_name]
        st["len_mm"] += length
        st["r_ohm"] += r_seg
        st["l_nh"] += l_seg
        st["segs"] += 1

        if layer == "F.Cu":
            total_fcu_mm += length
        elif layer == "B.Cu":
            if net_name.upper() == "GND":
                total_bcu_gnd_mm += length
            else:
                total_bcu_signal_mm += length
                st["bcu_len_mm"] += length

        role = "AFE_ANALOG" if net_name in afe_pad_nets else classify_net(net_name)
        if role == "TX_HIGH_DIDT":
            tx_segs.append((net_name, layer, (x1, y1, x2, y2)))
        elif role == "AFE_ANALOG":
            afe_segs.append((net_name, layer, (x1, y1, x2, y2)))

    # Inspect copper pour zones (e.g., B.Cu GND plane)
    zones = []
    for z in board.Zones():
        try:
            z_net = z.GetNetname().strip()
            z_layer = board.GetLayerName(z.GetFirstLayer())
            zones.append({"net": z_net, "layer": z_layer, "filled": bool(z.IsFilled())})
        except Exception:
            pass

    # Crosstalk proximity & cross-layer overlap check (TX vs. AFE)
    min_same_layer_mm = float("inf")
    min_same_pair = None
    cross_layer_crossings = []

    for tx_net, tx_l, tx_xy in tx_segs:
        for afe_net, afe_l, afe_xy in afe_segs:
            d = seg_to_seg_dist(tx_xy, afe_xy)
            if tx_l == afe_l:
                if d < min_same_layer_mm:
                    min_same_layer_mm = d
                    min_same_pair = {
                        "tx_net": tx_net,
                        "afe_net": afe_net,
                        "layer": tx_l,
                        "clearance_mm": round(d, 3),
                    }
            elif d == 0.0:
                cross_layer_crossings.append({"tx_net": tx_net, "afe_net": afe_net})

    unique_crossings = []
    seen = set()
    for c in cross_layer_crossings:
        k = (c["tx_net"], c["afe_net"])
        if k not in seen:
            seen.add(k)
            unique_crossings.append(c)

    critical_nets = {}
    for net, st in sorted(net_stats.items()):
        role = "AFE_ANALOG" if net in afe_pad_nets else classify_net(net)
        if role in ("TX_HIGH_DIDT", "AFE_ANALOG", "POWER_GND"):
            critical_nets[net] = {
                "role": role,
                "length_mm": round(st["len_mm"], 2),
                "bcu_slot_mm": round(st["bcu_len_mm"], 2),
                "vias": st["vias"],
                "r_dc_mohm": round(st["r_ohm"] * 1000.0, 2),
                "l_loop_nh": round(st["l_nh"], 1),
            }

    tx_items = [(n, v) for n, v in critical_nets.items() if v["role"] == "TX_HIGH_DIDT"]
    afe_items = [(n, v) for n, v in critical_nets.items() if v["role"] == "AFE_ANALOG"]
    tx_l_vals = [v["l_loop_nh"] for _, v in tx_items]
    tx_r_vals = [v["r_dc_mohm"] for _, v in tx_items]

    return {
        "board": pcb_path.name,
        "copper_assumptions": "1 oz (35 um) FR4 1.6 mm, 25 C",
        "copper_zones": zones,
        "layer_return_path_summary": {
            "total_fcu_route_mm": round(total_fcu_mm, 1),
            "total_bcu_non_gnd_slot_mm": round(total_bcu_signal_mm, 1),
            "total_bcu_gnd_trace_mm": round(total_bcu_gnd_mm, 1),
            "total_vias": total_vias,
            "bcu_slot_ratio_pct": round(100.0 * total_bcu_signal_mm / max(total_fcu_mm + total_bcu_signal_mm, 1.0), 1),
        },
        "tx_parasitic_bounds": {
            "tx_nets_analyzed": len(tx_items),
            "max_r_dc_mohm": max(tx_r_vals) if tx_r_vals else 0.0,
            "max_l_loop_nh": max(tx_l_vals) if tx_l_vals else 0.0,
            "l_mismatch_nh": round(max(tx_l_vals) - min(tx_l_vals), 1) if len(tx_l_vals) > 1 else 0.0,
            "worst_tx_net": max(tx_items, key=lambda kv: kv[1]["l_loop_nh"])[0] if tx_items else None,
        },
        "afe_nets_found": [n for n, _ in afe_items],
        "crosstalk_audit_tx_vs_afe": {
            "tx_segments_checked": len(tx_segs),
            "afe_segments_checked": len(afe_segs),
            "min_same_layer_clearance": min_same_pair,
            "cross_layer_overlap_pairs": unique_crossings,
            "cross_layer_overlap_count": len(unique_crossings),
        },
        "critical_nets": critical_nets,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pcb", default="phonic_aegis_v4_1.kicad_pcb", type=Path)
    ap.add_argument("--out", default="verification/results/pcb_parasitics.json", type=Path)
    args = ap.parse_args()

    res = analyze_pcb(args.pcb)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(res, indent=2), encoding="utf-8")

    lr = res["layer_return_path_summary"]
    tx = res["tx_parasitic_bounds"]
    xt = res["crosstalk_audit_tx_vs_afe"]
    print(f"=== PCB COPPER PARASITICS & 2-LAYER RETURN-PATH AUDIT ({res['board']}) ===")
    print(f"Copper Zones : {res['copper_zones']}")
    print(f"F.Cu Route   : {lr['total_fcu_route_mm']} mm | B.Cu Non-GND Slots: {lr['total_bcu_non_gnd_slot_mm']} mm ({lr['bcu_slot_ratio_pct']}%) | Vias: {lr['total_vias']}")
    print(f"TX High-di/dt ({tx['tx_nets_analyzed']} nets): Max R_dc = {tx['max_r_dc_mohm']} mOhm | Max L_loop = {tx['max_l_loop_nh']} nH ({tx['worst_tx_net']}) | Skew Delta L = {tx['l_mismatch_nh']} nH")
    print(f"AFE Nets ({len(res['afe_nets_found'])}): {res['afe_nets_found']}")
    print(f"TX vs AFE Crosstalk ({xt['tx_segments_checked']} TX x {xt['afe_segments_checked']} AFE segs):")
    print(f"  Min Same-Layer Clearance : {xt['min_same_layer_clearance']}")
    print(f"  Cross-Layer XY Overlaps  : {xt['cross_layer_overlap_count']} pair(s) -> {xt['cross_layer_overlap_pairs'][:5]}")
    print(f"[OK] Saved JSON -> {args.out}")


if __name__ == "__main__":
    main()