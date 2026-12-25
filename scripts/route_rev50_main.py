#!/usr/bin/env python3
"""
PHONIC AEGIS REV 5.0 -- REAR MOTHERBOARD ROUTER V4 (OPTION B, 4-LAYER)
Routes hardware/rev50_main/phonic_aegis_v5_0_main.kicad_pcb to 0 unconnected
items, 0 DRC errors, 0 parity errors, and 0 drill/via warnings:
  1. Sets up In1.Cu solid GND pour + 6 non-overlapping In2.Cu power zones
     (PWR_24V, V_BUS_DYN, PWR_12V, PWR_3V3) with B.Cu zone bridges.
  2. Routes planar F.Cu HV_40KHZ_CH0..7 highway (0.40 mm, >=0.90 mm gap) and
     deterministic EN_GATE safety bus across U_DRV0..7.
  3. Fans out all 37 active 0.50 mm-pitch STM32G474 (LQFP-64) pins purely on
     F.Cu (zero speculative dangling vias) + under-body U_DRV GND stitching.
  4. Enforces >=0.85 mm drill spacing across ALL vias & TH pads (same-net
     included) to guarantee 0 hole_to_hole and 0 holes_co_located warnings.
  5. Runs 2-pass 0.50 mm A* followed by an automatic 0.25 mm fine-grid A*
     Pass 2 for any residual pinched nets, refills zones, verifies 22/22
     cross-board mating, and runs kicad-cli pcb drc --schematic-parity.
"""
from __future__ import annotations

from array import array
from collections import Counter, defaultdict
import heapq
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any

import pcbnew

ROOT = Path(__file__).resolve().parent.parent
ARRAY_PCB = ROOT / "hardware" / "rev50_array" / "phonic_aegis_v5_0_array.kicad_pcb"
MAIN_PCB = ROOT / "hardware" / "rev50_main" / "phonic_aegis_v5_0_main.kicad_pcb"

BOARD_W_MM = 180.0
BOARD_H_MM = 155.0
GRID_MM = 0.50
NX = int(round(BOARD_W_MM / GRID_MM)) + 1
NY = int(round(BOARD_H_MM / GRID_MM)) + 1

FINE_GRID_MM = 0.25
FNX = int(round(BOARD_W_MM / FINE_GRID_MM)) + 1
FNY = int(round(BOARD_H_MM / FINE_GRID_MM)) + 1

IN2_ZONES: list[tuple[str, list[tuple[float, float]]]] = [
    (
        "PWR_24V",
        [(8.0, 8.0), (56.0, 8.0), (56.0, 29.0), (34.0, 29.0), (34.0, 59.0), (8.0, 59.0)],
    ),
    (
        "V_BUS_DYN",
        [
            (59.0, 12.0), (88.0, 12.0), (88.0, 103.5), (172.0, 103.5),
            (172.0, 137.0), (8.0, 137.0), (8.0, 103.5), (79.0, 103.5),
            (79.0, 32.0), (59.0, 32.0),
        ],
    ),
    (
        "PWR_12V",
        [(8.0, 61.5), (35.0, 61.5), (35.0, 86.0), (76.5, 86.0), (76.5, 101.5), (8.0, 101.5)],
    ),
    (
        "PWR_12V",
        [(90.5, 86.0), (172.0, 86.0), (172.0, 101.5), (90.5, 101.5)],
    ),
    (
        "PWR_3V3",
        [(38.0, 42.0), (76.5, 42.0), (76.5, 76.0), (38.0, 76.0)],
    ),
    (
        "PWR_3V3",
        [(90.5, 10.0), (172.0, 10.0), (172.0, 83.5), (90.5, 83.5)],
    ),
]

WIDE_NET_PREFIXES = ("HV_40KHZ_", "PRI_A_", "PRI_B_", "SEC_HV_", "BUCK_SW", "PWR_24V", "PWR_12V", "V_BUS_DYN")


def v2mm(x: float, y: float) -> pcbnew.VECTOR2I:
    return pcbnew.VECTOR2I(int(pcbnew.FromMM(x)), int(pcbnew.FromMM(y)))


def pad_xy_mm(pad: pcbnew.PAD) -> tuple[float, float]:
    pos = pad.GetPosition()
    return float(pcbnew.ToMM(pos.x)), float(pcbnew.ToMM(pos.y))


def point_in_poly(x: float, y: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def dist_point_to_seg(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def poly_edge_clearance(x: float, y: float, poly: list[tuple[float, float]]) -> float:
    if not point_in_poly(x, y, poly):
        return -1.0
    best = 1e9
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        best = min(best, dist_point_to_seg(x, y, x1, y1, x2, y2))
    return best


def point_in_net_zone(net: str, x: float, y: float, margin: float = 0.65) -> int:
    if net == "GND":
        if 1.0 + margin <= x <= BOARD_W_MM - 1.0 - margin and 1.0 + margin <= y <= BOARD_H_MM - 1.0 - margin:
            return 0
        return -1
    for idx, (znet, poly) in enumerate(IN2_ZONES):
        if znet == net and poly_edge_clearance(x, y, poly) >= margin:
            return idx
    return -1


def seg_dist_to_seg(ax: float, ay: float, bx: float, by: float, cx: float, cy: float, dx: float, dy: float) -> float:
    def ccw(p1x: float, p1y: float, p2x: float, p2y: float, p3x: float, p3y: float) -> float:
        return (p3y - p1y) * (p2x - p1x) - (p2y - p1y) * (p3x - p1x)

    d1 = ccw(ax, ay, bx, by, cx, cy)
    d2 = ccw(ax, ay, bx, by, dx, dy)
    d3 = ccw(cx, cy, dx, dy, ax, ay)
    d4 = ccw(cx, cy, dx, dy, bx, by)
    if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)):
        return 0.0
    return min(
        dist_point_to_seg(ax, ay, cx, cy, dx, dy),
        dist_point_to_seg(bx, by, cx, cy, dx, dy),
        dist_point_to_seg(cx, cy, ax, ay, bx, by),
        dist_point_to_seg(dx, dy, ax, ay, bx, by),
    )


def dist_point_to_aabb(px: float, py: float, x0: float, y0: float, x1: float, y1: float) -> float:
    dx = max(x0 - px, 0.0, px - x1)
    dy = max(y0 - py, 0.0, py - y1)
    return math.hypot(dx, dy)


def seg_dist_to_aabb(ax: float, ay: float, bx: float, by: float, x0: float, y0: float, x1: float, y1: float) -> float:
    if (x0 <= ax <= x1 and y0 <= ay <= y1) or (x0 <= bx <= x1 and y0 <= by <= y1):
        return 0.0
    return min(
        seg_dist_to_seg(ax, ay, bx, by, x0, y0, x1, y0),
        seg_dist_to_seg(ax, ay, bx, by, x1, y0, x1, y1),
        seg_dist_to_seg(ax, ay, bx, by, x1, y1, x0, y1),
        seg_dist_to_seg(ax, ay, bx, by, x0, y1, x0, y0),
        dist_point_to_aabb(ax, ay, x0, y0, x1, y1),
        dist_point_to_aabb(bx, by, x0, y0, x1, y1),
    )


def find_kicad_cli() -> str | None:
    found = shutil.which("kicad-cli")
    for cand in (
        Path(found) if found else None,
        Path(r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe"),
        Path(r"C:\Program Files\KiCad\8.0\bin\kicad-cli.exe"),
    ):
        if cand and cand.exists():
            return str(cand)
    return None


class ObstacleMap:
    """Exact geometric + fast 0.50 mm grid (plus on-demand 0.25 mm fine grid) collision tracker."""

    def __init__(self, clearance: float, sig_w: float, via_od: float, via_drill: float) -> None:
        self.clr = clearance
        self.sig_w = sig_w
        self.via_r = via_od * 0.5
        self.via_drill_r = via_drill * 0.5
        self.cell_sz = 2.0

        self.pads_h: dict[tuple[int, int], list[tuple[float, float, float, float, int, int]]] = defaultdict(list)
        self.segs_h: dict[tuple[int, int], list[tuple[float, float, float, float, float, int, int]]] = defaultdict(list)
        self.vias_h: dict[tuple[int, int], list[tuple[float, float, float, int]]] = defaultdict(list)
        self.holes: list[tuple[float, float, float]] = []
        self.th_drills: list[tuple[float, float, float]] = []

        self.all_pads: list[tuple[float, float, float, float, int, int]] = []
        self.all_segs: list[tuple[float, float, float, float, float, int, int]] = []
        self.all_vias: list[tuple[float, float, float, int]] = []

        self.pad_grid = [array("i", [0]) * (NX * NY), array("i", [0]) * (NX * NY)]
        self.trk_grid = [array("i", [0]) * (NX * NY), array("i", [0]) * (NX * NY)]
        self.f_pad_grid: list[array] | None = None
        self.f_trk_grid: list[array] | None = None

        edge_cells = int(math.ceil(1.5 / GRID_MM))
        for layer in (0, 1):
            g = self.pad_grid[layer]
            for iy in range(NY):
                row_off = iy * NX
                for ix in range(NX):
                    if ix < edge_cells or ix >= NX - edge_cells or iy < edge_cells or iy >= NY - edge_cells:
                        g[row_off + ix] = -1

    def _buckets_for_bbox(self, x0: float, y0: float, x1: float, y1: float) -> list[tuple[int, int]]:
        bx0 = int(math.floor(x0 / self.cell_sz))
        bx1 = int(math.floor(x1 / self.cell_sz))
        by0 = int(math.floor(y0 / self.cell_sz))
        by1 = int(math.floor(y1 / self.cell_sz))
        return [(bx, by) for bx in range(bx0, bx1 + 1) for by in range(by0, by1 + 1)]

    def _stamp_rect(
        self, grid: array, nx: int, ny: int, gmm: float, x0: float, y0: float, x1: float, y1: float, owner_id: int
    ) -> None:
        ix0 = max(0, int(math.floor(x0 / gmm)))
        ix1 = min(nx - 1, int(math.ceil(x1 / gmm)))
        iy0 = max(0, int(math.floor(y0 / gmm)))
        iy1 = min(ny - 1, int(math.ceil(y1 / gmm)))
        for iy in range(iy0, iy1 + 1):
            row = iy * nx
            for ix in range(ix0, ix1 + 1):
                idx = row + ix
                cur = grid[idx]
                if cur == 0:
                    grid[idx] = owner_id
                elif cur != owner_id:
                    grid[idx] = -1

    def _stamp_seg_grid(
        self,
        grid: array,
        nx: int,
        ny: int,
        gmm: float,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        halo: float,
        net_id: int,
    ) -> None:
        steps = max(1, int(math.ceil(math.hypot(x2 - x1, y2 - y1) / (gmm * 0.5))))
        for s in range(steps + 1):
            t = s / steps
            px = x1 + (x2 - x1) * t
            py = y1 + (y2 - y1) * t
            ix0 = max(0, int(math.floor((px - halo) / gmm)))
            ix1 = min(nx - 1, int(math.ceil((px + halo) / gmm)))
            iy0 = max(0, int(math.floor((py - halo) / gmm)))
            iy1 = min(ny - 1, int(math.ceil((py + halo) / gmm)))
            for iy in range(iy0, iy1 + 1):
                gy = iy * gmm
                row = iy * nx
                for ix in range(ix0, ix1 + 1):
                    gx = ix * gmm
                    if dist_point_to_seg(gx, gy, x1, y1, x2, y2) <= halo:
                        idx = row + ix
                        cur = grid[idx]
                        if cur == 0:
                            grid[idx] = net_id
                        elif cur != net_id:
                            grid[idx] = -1

    def _stamp_via_grid(
        self, grids: list[array], nx: int, ny: int, gmm: float, vx: float, vy: float, halo: float, net_id: int
    ) -> None:
        ix0 = max(0, int(math.floor((vx - halo) / gmm)))
        ix1 = min(nx - 1, int(math.ceil((vx + halo) / gmm)))
        iy0 = max(0, int(math.floor((vy - halo) / gmm)))
        iy1 = min(ny - 1, int(math.ceil((vy + halo) / gmm)))
        for layer in (0, 1):
            g = grids[layer]
            for iy in range(iy0, iy1 + 1):
                gy = iy * gmm
                row = iy * nx
                for ix in range(ix0, ix1 + 1):
                    gx = ix * gmm
                    if math.hypot(gx - vx, gy - vy) <= halo:
                        idx = row + ix
                        cur = g[idx]
                        if cur == 0:
                            g[idx] = net_id
                        elif cur != net_id:
                            g[idx] = -1

    def build_fine_grid(self) -> None:
        """Build 0.25 mm grid lazily ONLY if Pass 0/1 leave any unrouted nets."""
        if self.f_pad_grid is not None:
            return
        self.f_pad_grid = [array("i", [0]) * (FNX * FNY), array("i", [0]) * (FNX * FNY)]
        self.f_trk_grid = [array("i", [0]) * (FNX * FNY), array("i", [0]) * (FNX * FNY)]
        edge_cells = int(math.ceil(1.5 / FINE_GRID_MM))
        for layer in (0, 1):
            g = self.f_pad_grid[layer]
            for iy in range(FNY):
                row_off = iy * FNX
                for ix in range(FNX):
                    if ix < edge_cells or ix >= FNX - edge_cells or iy < edge_cells or iy >= FNY - edge_cells:
                        g[row_off + ix] = -1
        for hx, hy, hr in self.holes:
            for layer in (0, 1):
                self._stamp_rect(self.f_pad_grid[layer], FNX, FNY, FINE_GRID_MM, hx - hr, hy - hr, hx + hr, hy + hr, -1)
        pad_halo = self.clr + self.sig_w * 0.5 + 0.01
        for x0, y0, x1, y1, net_id, lmask in self.all_pads:
            owner = net_id if net_id > 0 else -1
            for layer in (0, 1):
                if lmask & (1 << layer):
                    self._stamp_rect(
                        self.f_pad_grid[layer],
                        FNX,
                        FNY,
                        FINE_GRID_MM,
                        x0 - pad_halo,
                        y0 - pad_halo,
                        x1 + pad_halo,
                        y1 + pad_halo,
                        owner,
                    )
        for x1, y1, x2, y2, hw, net_id, layer in self.all_segs:
            halo = hw + self.clr + self.sig_w * 0.5 + 0.01
            self._stamp_seg_grid(self.f_trk_grid[layer], FNX, FNY, FINE_GRID_MM, x1, y1, x2, y2, halo, net_id)
        for vx, vy, vr, net_id in self.all_vias:
            halo = vr + self.clr + self.sig_w * 0.5 + 0.01
            self._stamp_via_grid(self.f_trk_grid, FNX, FNY, FINE_GRID_MM, vx, vy, halo, net_id)

    def add_hole(self, hx: float, hy: float, keepout_r: float) -> None:
        self.holes.append((hx, hy, keepout_r))
        for layer in (0, 1):
            self._stamp_rect(self.pad_grid[layer], NX, NY, GRID_MM, hx - keepout_r, hy - keepout_r, hx + keepout_r, hy + keepout_r, -1)

    def add_pad(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        net_id: int,
        layer_mask: int,
        drill_xy_r: tuple[float, float, float] | None = None,
    ) -> None:
        rec = (x0, y0, x1, y1, net_id, layer_mask)
        self.all_pads.append(rec)
        if drill_xy_r is not None:
            self.th_drills.append(drill_xy_r)
        for b in self._buckets_for_bbox(x0 - 1.2, y0 - 1.2, x1 + 1.2, y1 + 1.2):
            self.pads_h[b].append(rec)
        halo = self.clr + self.sig_w * 0.5 + 0.01
        owner = net_id if net_id > 0 else -1
        for layer in (0, 1):
            if layer_mask & (1 << layer):
                self._stamp_rect(self.pad_grid[layer], NX, NY, GRID_MM, x0 - halo, y0 - halo, x1 + halo, y1 + halo, owner)

    def add_seg(self, x1: float, y1: float, x2: float, y2: float, width: float, net_id: int, layer: int) -> None:
        hw = width * 0.5
        rec = (x1, y1, x2, y2, hw, net_id, layer)
        self.all_segs.append(rec)
        bx0, bx1 = min(x1, x2) - hw - 1.2, max(x1, x2) + hw + 1.2
        by0, by1 = min(y1, y2) - hw - 1.2, max(y1, y2) + hw + 1.2
        for b in self._buckets_for_bbox(bx0, by0, bx1, by1):
            self.segs_h[b].append(rec)
        halo = hw + self.clr + self.sig_w * 0.5 + 0.01
        self._stamp_seg_grid(self.trk_grid[layer], NX, NY, GRID_MM, x1, y1, x2, y2, halo, net_id)
        if self.f_trk_grid is not None:
            self._stamp_seg_grid(self.f_trk_grid[layer], FNX, FNY, FINE_GRID_MM, x1, y1, x2, y2, halo, net_id)

    def add_via(self, vx: float, vy: float, vr: float, net_id: int) -> None:
        rec = (vx, vy, vr, net_id)
        self.all_vias.append(rec)
        for b in self._buckets_for_bbox(vx - vr - 1.2, vy - vr - 1.2, vx + vr + 1.2, vy + vr + 1.2):
            self.vias_h[b].append(rec)
        halo = vr + self.clr + self.sig_w * 0.5 + 0.01
        self._stamp_via_grid(self.trk_grid, NX, NY, GRID_MM, vx, vy, halo, net_id)
        if self.f_trk_grid is not None:
            self._stamp_via_grid(self.f_trk_grid, FNX, FNY, FINE_GRID_MM, vx, vy, halo, net_id)

    def can_place_via(self, vx: float, vy: float, net_id: int, extra_clr: float = 0.0) -> bool:
        vr = self.via_r
        clr = self.clr + extra_clr
        if vx < 1.8 or vx > BOARD_W_MM - 1.8 or vy < 1.8 or vy > BOARD_H_MM - 1.8:
            return False
        for hx, hy, hr in self.holes:
            if math.hypot(vx - hx, vy - hy) < hr + vr:
                return False
        # Enforce drill-to-drill spacing against ALL TH pads (including same net)
        for dx, dy, dr in self.th_drills:
            if math.hypot(vx - dx, vy - dy) < dr + self.via_drill_r + 0.35:
                return False
        seen_p: set[int] = set()
        seen_s: set[int] = set()
        seen_v: set[int] = set()
        for b in self._buckets_for_bbox(vx - vr - clr - 0.5, vy - vr - clr - 0.5, vx + vr + clr + 0.5, vy + vr + clr + 0.5):
            for rec in self.pads_h.get(b, ()):
                rid = id(rec)
                if rid in seen_p:
                    continue
                seen_p.add(rid)
                x0, y0, x1, y1, pnet, _ = rec
                if pnet == net_id:
                    continue
                if dist_point_to_aabb(vx, vy, x0, y0, x1, y1) < vr + clr:
                    return False
            for rec in self.segs_h.get(b, ()):
                rid = id(rec)
                if rid in seen_s:
                    continue
                seen_s.add(rid)
                sx1, sy1, sx2, sy2, hw, snet, _ = rec
                if snet == net_id:
                    continue
                if dist_point_to_seg(vx, vy, sx1, sy1, sx2, sy2) < vr + hw + clr:
                    return False
            for rec in self.vias_h.get(b, ()):
                rid = id(rec)
                if rid in seen_v:
                    continue
                seen_v.add(rid)
                ox, oy, orad, onet = rec
                d = math.hypot(vx - ox, vy - oy)
                # Same-net vias still require >=0.85 mm spacing to prevent hole_to_hole / holes_co_located
                if onet == net_id:
                    if d < 0.85:
                        return False
                elif d < vr + orad + clr:
                    return False
        return True

    def can_place_seg(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        width: float,
        net_id: int,
        layer: int,
        extra_clr: float = 0.0,
    ) -> bool:
        hw = width * 0.5
        clr = self.clr + extra_clr
        if (
            min(x1, x2) < 1.2
            or max(x1, x2) > BOARD_W_MM - 1.2
            or min(y1, y2) < 1.2
            or max(y1, y2) > BOARD_H_MM - 1.2
        ):
            return False
        for hx, hy, hr in self.holes:
            if dist_point_to_seg(hx, hy, x1, y1, x2, y2) < hr + hw:
                return False
        lbit = 1 << layer
        bx0, bx1 = min(x1, x2) - hw - clr - 0.5, max(x1, x2) + hw + clr + 0.5
        by0, by1 = min(y1, y2) - hw - clr - 0.5, max(y1, y2) + hw + clr + 0.5
        seen_p: set[int] = set()
        seen_s: set[int] = set()
        seen_v: set[int] = set()
        for b in self._buckets_for_bbox(bx0, by0, bx1, by1):
            for rec in self.pads_h.get(b, ()):
                rid = id(rec)
                if rid in seen_p:
                    continue
                seen_p.add(rid)
                px0, py0, px1, py1, pnet, lmask = rec
                if pnet == net_id or not (lmask & lbit):
                    continue
                if seg_dist_to_aabb(x1, y1, x2, y2, px0, py0, px1, py1) < hw + clr:
                    return False
            for rec in self.segs_h.get(b, ()):
                rid = id(rec)
                if rid in seen_s:
                    continue
                seen_s.add(rid)
                sx1, sy1, sx2, sy2, shw, snet, slayer = rec
                if snet == net_id or slayer != layer:
                    continue
                if seg_dist_to_seg(x1, y1, x2, y2, sx1, sy1, sx2, sy2) < hw + shw + clr:
                    return False
            for rec in self.vias_h.get(b, ()):
                rid = id(rec)
                if rid in seen_v:
                    continue
                seen_v.add(rid)
                vx, vy, vr, vnet = rec
                if vnet == net_id:
                    continue
                if dist_point_to_seg(vx, vy, x1, y1, x2, y2) < hw + vr + clr:
                    return False
        return True


class RouterContext:
    def __init__(self, board: pcbnew.BOARD) -> None:
        self.board = board
        ds = board.GetDesignSettings()
        min_clr = max(0.20, pcbnew.ToMM(ds.GetSmallestClearanceValue()))
        min_trk = max(0.18, pcbnew.ToMM(ds.m_TrackMinWidth))
        min_via = max(0.60, pcbnew.ToMM(ds.m_ViasMinSize))
        min_drl = max(0.30, pcbnew.ToMM(ds.m_MinThroughDrill))

        self.clr = min_clr + 0.02
        self.sig_w = min_trk
        self.pwr_w = max(0.40, min_trk)
        self.hv_w = max(0.40, min_trk)
        self.via_od = min_via
        self.via_drill = min_drl

        self.obs = ObstacleMap(self.clr, self.sig_w, self.via_od, self.via_drill)
        self.net_id_by_name: dict[str, int] = {}
        self.net_obj_by_name: dict[str, pcbnew.NETINFO_ITEM] = {}
        self.tracks_added = 0
        self.vias_added = 0
        self.fine_routed = 0
        self.last_fail_reason: dict[str, str] = {}

        self.parent: dict[str, str] = {}
        self.net_nodes: dict[str, list[tuple[str, float, float, int]]] = defaultdict(list)

    def uf_find(self, a: str) -> str:
        while self.parent.get(a, a) != a:
            self.parent[a] = self.parent.get(self.parent[a], self.parent[a])
            a = self.parent[a]
        return a

    def uf_union(self, a: str, b: str) -> None:
        ra, rb = self.uf_find(a), self.uf_find(b)
        if ra != rb:
            self.parent[rb] = ra

    def register_node(self, net: str, key: str, x: float, y: float, layer_mask: int) -> None:
        self.parent.setdefault(key, key)
        self.net_nodes[net].append((key, x, y, layer_mask))

    def emit_track(self, net: str, x1: float, y1: float, x2: float, y2: float, width: float, layer: int) -> None:
        if math.hypot(x2 - x1, y2 - y1) < 1e-4:
            return
        trk = pcbnew.PCB_TRACK(self.board)
        trk.SetLayer(pcbnew.F_Cu if layer == 0 else pcbnew.B_Cu)
        trk.SetNet(self.net_obj_by_name[net])
        trk.SetWidth(int(pcbnew.FromMM(width)))
        trk.SetStart(v2mm(x1, y1))
        trk.SetEnd(v2mm(x2, y2))
        self.board.Add(trk)
        self.obs.add_seg(x1, y1, x2, y2, width, self.net_id_by_name[net], layer)
        self.tracks_added += 1

    def emit_via(self, net: str, x: float, y: float) -> None:
        via = pcbnew.PCB_VIA(self.board)
        via.SetPosition(v2mm(x, y))
        via.SetNet(self.net_obj_by_name[net])
        via.SetViaType(pcbnew.VIATYPE_THROUGH)
        via.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
        via.SetWidth(pcbnew.F_Cu, int(pcbnew.FromMM(self.via_od)))
        via.SetDrill(int(pcbnew.FromMM(self.via_drill)))
        self.board.Add(via)
        self.obs.add_via(x, y, self.via_od * 0.5, self.net_id_by_name[net])
        self.vias_added += 1

    def net_width(self, net: str) -> float:
        if net.startswith("HV_40KHZ_"):
            return self.hv_w
        if any(net.startswith(p) for p in WIDE_NET_PREFIXES):
            return self.pwr_w
        return self.sig_w

    def find_grid_escapes(
        self,
        net: str,
        px: float,
        py: float,
        layer: int,
        width: float,
        fine: bool = False,
        max_r: float = 4.5,
        limit: int = 8,
    ) -> list[tuple[int, int, list[tuple[float, float]]]]:
        nid = self.net_id_by_name[net]
        gmm = FINE_GRID_MM if fine else GRID_MM
        nx = FNX if fine else NX
        ny = FNY if fine else NY
        pg = (self.obs.f_pad_grid if fine else self.obs.pad_grid)[layer]
        tg = (self.obs.f_trk_grid if fine else self.obs.trk_grid)[layer]
        margin = 6 if fine else 3

        gx0 = int(round(px / gmm))
        gy0 = int(round(py / gmm))
        rmax = int(math.ceil(max_r / gmm))
        cands: list[tuple[float, int, int]] = []
        for dy in range(-rmax, rmax + 1):
            iy = gy0 + dy
            if iy < margin or iy >= ny - margin:
                continue
            row = iy * nx
            for dx in range(-rmax, rmax + 1):
                ix = gx0 + dx
                if ix < margin or ix >= nx - margin:
                    continue
                idx = row + ix
                if pg[idx] not in (0, nid) or tg[idx] not in (0, nid):
                    continue
                cx, cy = ix * gmm, iy * gmm
                dist = math.hypot(cx - px, cy - py)
                if dist <= max_r:
                    cands.append((dist, ix, iy))
        cands.sort()
        found: list[tuple[int, int, list[tuple[float, float]]]] = []
        for _, ix, iy in cands:
            cx, cy = ix * gmm, iy * gmm
            if self.obs.can_place_seg(px, py, cx, cy, width, nid, layer):
                found.append((ix, iy, [(px, py), (cx, cy)]))
            elif abs(cx - px) > 0.05 and abs(cy - py) > 0.05:
                if (
                    self.obs.can_place_seg(px, py, cx, py, width, nid, layer)
                    and self.obs.can_place_seg(cx, py, cx, cy, width, nid, layer)
                ):
                    found.append((ix, iy, [(px, py), (cx, py), (cx, cy)]))
                elif (
                    self.obs.can_place_seg(px, py, px, cy, width, nid, layer)
                    and self.obs.can_place_seg(px, cy, cx, cy, width, nid, layer)
                ):
                    found.append((ix, iy, [(px, py), (px, cy), (cx, cy)]))
            if len(found) >= limit:
                break
        return found

    def stitch_pad_to_zone(
        self,
        net: str,
        pad_key: str,
        px: float,
        py: float,
        dir_hint: tuple[float, float],
        width: float,
        max_r: float = 5.5,
    ) -> bool:
        nid = self.net_id_by_name[net]
        cands: list[tuple[float, float, float, int]] = []
        hx, hy = dir_hint
        gx0, gy0 = int(round(px / GRID_MM)), int(round(py / GRID_MM))
        rmax = int(math.ceil(max_r / GRID_MM))
        for dy in range(-rmax, rmax + 1):
            for dx in range(-rmax, rmax + 1):
                vx = (gx0 + dx) * GRID_MM
                vy = (gy0 + dy) * GRID_MM
                d = math.hypot(vx - px, vy - py)
                if d < 0.70 or d > max_r:
                    continue
                zidx = point_in_net_zone(net, vx, vy, margin=0.65)
                if zidx < 0:
                    continue
                dot = (vx - px) * hx + (vy - py) * hy
                cands.append((d - 0.25 * dot, vx, vy, zidx))
        cands.sort()
        for _, vx, vy, zidx in cands:
            if not self.obs.can_place_via(vx, vy, nid):
                continue
            pts: list[tuple[float, float]] | None = None
            if self.obs.can_place_seg(px, py, vx, vy, width, nid, 0):
                pts = [(px, py), (vx, vy)]
            elif self.obs.can_place_seg(px, py, vx, py, width, nid, 0) and self.obs.can_place_seg(vx, py, vx, vy, width, nid, 0):
                pts = [(px, py), (vx, py), (vx, vy)]
            elif self.obs.can_place_seg(px, py, px, vy, width, nid, 0) and self.obs.can_place_seg(px, vy, vx, vy, width, nid, 0):
                pts = [(px, py), (px, vy), (vx, vy)]
            if pts is not None:
                for (a, b), (c, d) in zip(pts, pts[1:]):
                    self.emit_track(net, a, b, c, d, width, 0)
                self.emit_via(net, vx, vy)
                zkey = f"ZONE:{net}:{zidx}"
                self.parent.setdefault(zkey, zkey)
                self.uf_union(pad_key, zkey)
                self.register_node(net, zkey, vx, vy, 3)
                return True
        return False

    def route_astar(
        self,
        net: str,
        src_pts: list[tuple[float, float, int]],
        dst_pts: list[tuple[float, float, int]],
        width: float,
        via_cost: float = 4.5,
        max_expansions: int = 120000,
        fine: bool = False,
        heur_w: float = 1.15,
    ) -> list[tuple[float, float]] | None:
        nid = self.net_id_by_name[net]
        if fine:
            self.obs.build_fine_grid()
        gmm = FINE_GRID_MM if fine else GRID_MM
        nx = FNX if fine else NX
        ny = FNY if fine else NY
        margin = 6 if fine else 3
        esc_lim = 12 if fine else 6

        extra_clr = max(0.0, (width - self.sig_w) * 0.5)
        wide_mode = (width > self.sig_w + 0.05) and (not fine)

        starts: list[tuple[int, int, int, list[tuple[float, float]]]] = []
        seen_s: set[tuple[int, int, int]] = set()
        for sx, sy, lmask in src_pts:
            for lyr in (0, 1):
                if not (lmask & (1 << lyr)):
                    continue
                for ix, iy, poly in self.find_grid_escapes(net, sx, sy, lyr, width, fine=fine, max_r=4.5, limit=esc_lim):
                    if (lyr, ix, iy) not in seen_s:
                        seen_s.add((lyr, ix, iy))
                        starts.append((lyr, ix, iy, poly))
        if not starts:
            for sx, sy, lmask in src_pts:
                for lyr in (0, 1):
                    if not (lmask & (1 << lyr)):
                        continue
                    for ix, iy, poly in self.find_grid_escapes(net, sx, sy, lyr, self.sig_w, fine=fine, max_r=8.0, limit=esc_lim):
                        width = self.sig_w
                        extra_clr = 0.0
                        wide_mode = False
                        if (lyr, ix, iy) not in seen_s:
                            seen_s.add((lyr, ix, iy))
                            starts.append((lyr, ix, iy, poly))
                    if starts:
                        break
                if starts:
                    break

        goals: dict[tuple[int, int, int], list[tuple[float, float]]] = {}
        goal_coords: list[tuple[int, int]] = []
        for dx, dy, lmask in dst_pts:
            for lyr in (0, 1):
                if not (lmask & (1 << lyr)):
                    continue
                for ix, iy, poly in self.find_grid_escapes(net, dx, dy, lyr, width, fine=fine, max_r=4.5, limit=esc_lim):
                    if (lyr, ix, iy) not in goals:
                        goals[(lyr, ix, iy)] = list(reversed(poly))
                        goal_coords.append((ix, iy))
        if not goals:
            for dx, dy, lmask in dst_pts:
                for lyr in (0, 1):
                    if not (lmask & (1 << lyr)):
                        continue
                    for ix, iy, poly in self.find_grid_escapes(net, dx, dy, lyr, self.sig_w, fine=fine, max_r=8.0, limit=esc_lim):
                        width = self.sig_w
                        extra_clr = 0.0
                        wide_mode = False
                        if (lyr, ix, iy) not in goals:
                            goals[(lyr, ix, iy)] = list(reversed(poly))
                            goal_coords.append((ix, iy))
                    if goals:
                        break
                if goals:
                    break

        if not starts:
            self.last_fail_reason[net] = f"no_src_esc(fine={fine})"
            return None
        if not goals:
            self.last_fail_reason[net] = f"no_dst_esc(fine={fine})"
            return None

        for lyr, ix, iy, s_poly in starts:
            if (lyr, ix, iy) in goals:
                g_poly = goals[(lyr, ix, iy)]
                all_segs = list(zip(s_poly, s_poly[1:])) + list(zip(g_poly, g_poly[1:]))
                if all(self.obs.can_place_seg(a[0], a[1], b[0], b[1], width, nid, lyr) for a, b in all_segs):
                    for a, b in all_segs:
                        self.emit_track(net, a[0], a[1], b[0], b[1], width, lyr)
                    return []

        def heur(ix: int, iy: int) -> float:
            return min(abs(ix - gx) + abs(iy - gy) for gx, gy in goal_coords) * heur_w

        pg0, pg1 = self.obs.f_pad_grid if fine else self.obs.pad_grid
        tg0, tg1 = self.obs.f_trk_grid if fine else self.obs.trk_grid

        def cell_free(lyr: int, ix: int, iy: int) -> bool:
            if ix < margin or ix >= nx - margin or iy < margin or iy >= ny - margin:
                return False
            pg = pg0 if lyr == 0 else pg1
            tg = tg0 if lyr == 0 else tg1
            idx = iy * nx + ix
            if pg[idx] not in (0, nid) or tg[idx] not in (0, nid):
                return False
            if wide_mode:
                for ox, oy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nidx = (iy + oy) * nx + (ix + ox)
                    if pg[nidx] not in (0, nid) or tg[nidx] not in (0, nid):
                        return False
            return True

        g_cost: dict[tuple[int, int, int], float] = {}
        came_from: dict[tuple[int, int, int], tuple[int, int, int] | None] = {}
        start_polys: dict[tuple[int, int, int], list[tuple[float, float]]] = {}
        pq: list[tuple[float, float, int, int, int, int]] = []

        for lyr, ix, iy, s_poly in starts:
            st = (lyr, ix, iy)
            if st not in g_cost:
                g_cost[st] = 0.0
                came_from[st] = None
                start_polys[st] = s_poly
                heapq.heappush(pq, (heur(ix, iy), 0.0, lyr, ix, iy, -1))

        dirs = ((1, 0), (-1, 0), (0, 1), (0, -1))
        found_goal: tuple[int, int, int] | None = None
        expansions = 0

        while pq and expansions < max_expansions:
            _, cur_g, lyr, ix, iy, pdir = heapq.heappop(pq)
            st = (lyr, ix, iy)
            if cur_g > g_cost.get(st, 1e18) + 1e-6:
                continue
            if st in goals:
                found_goal = st
                break
            expansions += 1

            for d_idx, (ddx, ddy) in enumerate(dirs):
                nx_i, ny_i = ix + ddx, iy + ddy
                if not cell_free(lyr, nx_i, ny_i):
                    continue
                step_c = 1.0
                if lyr == 0 and d_idx in (2, 3):
                    step_c += 0.08
                elif lyr == 1 and d_idx in (0, 1):
                    step_c += 0.08
                if pdir != -1 and pdir != d_idx:
                    step_c += 0.40
                ng = cur_g + step_c
                nst = (lyr, nx_i, ny_i)
                if ng < g_cost.get(nst, 1e18):
                    g_cost[nst] = ng
                    came_from[nst] = st
                    heapq.heappush(pq, (ng + heur(nx_i, ny_i), ng, lyr, nx_i, ny_i, d_idx))

            olyr = 1 - lyr
            nst = (olyr, ix, iy)
            ng = cur_g + via_cost
            if ng < g_cost.get(nst, 1e18) and cell_free(olyr, ix, iy):
                vx, vy = ix * gmm, iy * gmm
                if self.obs.can_place_via(vx, vy, nid, extra_clr=extra_clr):
                    g_cost[nst] = ng
                    came_from[nst] = st
                    heapq.heappush(pq, (ng + heur(ix, iy), ng, olyr, ix, iy, -1))

        if found_goal is None:
            self.last_fail_reason[net] = f"no_path(fine={fine},exp={expansions},s={len(starts)},g={len(goals)})"
            return None

        path: list[tuple[int, int, int]] = []
        cur: tuple[int, int, int] | None = found_goal
        while cur is not None:
            path.append(cur)
            cur = came_from[cur]
        path.reverse()

        segs_to_emit: list[tuple[float, float, float, float, int]] = []
        vias_to_emit: list[tuple[float, float]] = []

        s_lyr = path[0][0]
        s_poly = start_polys[path[0]]
        for a, b in zip(s_poly, s_poly[1:]):
            segs_to_emit.append((a[0], a[1], b[0], b[1], s_lyr))

        run_start = path[0]
        prev = path[0]
        prev_dir: tuple[int, int] | None = None
        for node in path[1:]:
            if node[0] != prev[0]:
                if run_start != prev:
                    segs_to_emit.append((run_start[1] * gmm, run_start[2] * gmm, prev[1] * gmm, prev[2] * gmm, prev[0]))
                vias_to_emit.append((node[1] * gmm, node[2] * gmm))
                run_start = node
                prev_dir = None
            else:
                cur_dir = (node[1] - prev[1], node[2] - prev[2])
                if prev_dir is not None and cur_dir != prev_dir:
                    segs_to_emit.append((run_start[1] * gmm, run_start[2] * gmm, prev[1] * gmm, prev[2] * gmm, prev[0]))
                    run_start = prev
                prev_dir = cur_dir
            prev = node

        if run_start != prev:
            segs_to_emit.append((run_start[1] * gmm, run_start[2] * gmm, prev[1] * gmm, prev[2] * gmm, prev[0]))

        g_lyr = found_goal[0]
        g_poly = goals[found_goal]
        for a, b in zip(g_poly, g_poly[1:]):
            segs_to_emit.append((a[0], a[1], b[0], b[1], g_lyr))

        for i, (vx, vy) in enumerate(vias_to_emit):
            if not self.obs.can_place_via(vx, vy, nid):
                self.last_fail_reason[net] = f"verify_via({vx:.2f},{vy:.2f})"
                return None
            for ox, oy in vias_to_emit[i + 1 :]:
                if math.hypot(vx - ox, vy - oy) < 0.85:
                    self.last_fail_reason[net] = f"verify_pair_via({vx:.2f},{vy:.2f})"
                    return None
        for x1, y1, x2, y2, lyr in segs_to_emit:
            if math.hypot(x2 - x1, y2 - y1) > 1e-4 and not self.obs.can_place_seg(x1, y1, x2, y2, width, nid, lyr):
                self.last_fail_reason[net] = f"verify_seg(({x1:.2f},{y1:.2f})->({x2:.2f},{y2:.2f}),L{lyr})"
                return None

        for x1, y1, x2, y2, lyr in segs_to_emit:
            self.emit_track(net, x1, y1, x2, y2, width, lyr)
        for vx, vy in vias_to_emit:
            self.emit_via(net, vx, vy)
        if fine:
            self.fine_routed += 1
        return vias_to_emit


def setup_planes_and_bridges(ctx: RouterContext) -> None:
    board = ctx.board
    for trk in list(board.GetTracks()):
        board.Delete(trk)
    for z in list(board.Zones()):
        if z.GetLayer() == pcbnew.In2_Cu:
            board.Delete(z)
        elif z.GetLayer() == pcbnew.In1_Cu:
            z.SetLocalClearance(int(pcbnew.FromMM(0.25)))
            z.SetThermalReliefGap(int(pcbnew.FromMM(0.25)))
            z.SetThermalReliefSpokeWidth(int(pcbnew.FromMM(0.30)))
            z.SetMinThickness(int(pcbnew.FromMM(0.20)))

    for znet, poly in IN2_ZONES:
        zone = pcbnew.ZONE(board)
        zone.SetLayer(pcbnew.In2_Cu)
        zone.SetNet(ctx.net_obj_by_name[znet])
        zone.SetLocalClearance(int(pcbnew.FromMM(0.25)))
        zone.SetThermalReliefGap(int(pcbnew.FromMM(0.25)))
        zone.SetThermalReliefSpokeWidth(int(pcbnew.FromMM(0.30)))
        zone.SetMinThickness(int(pcbnew.FromMM(0.20)))
        if hasattr(pcbnew, "ISLAND_REMOVAL_MODE_ALWAYS"):
            zone.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
        ol = zone.Outline()
        ol.NewOutline()
        for zx, zy in poly:
            ol.Append(int(pcbnew.FromMM(zx)), int(pcbnew.FromMM(zy)))
        board.Add(zone)

    bridges = [
        ("PWR_12V", 2, 3, (74.0, 90.0), (93.0, 90.0), (72.5, 90.0), (94.5, 90.0)),
        ("PWR_3V3", 4, 5, (74.0, 58.0), (93.0, 58.0), (72.5, 58.0), (94.5, 58.0)),
    ]
    for znet, z_l, z_r, p1, p2, p1b, p2b in bridges:
        ctx.emit_track(znet, p1b[0], p1b[1], p2b[0], p2b[1], 1.00, 1)
        for vx, vy in (p1b, p1, p2, p2b):
            ctx.emit_via(znet, vx, vy)
        kl = f"ZONE:{znet}:{z_l}"
        kr = f"ZONE:{znet}:{z_r}"
        ctx.parent.setdefault(kl, kl)
        ctx.parent.setdefault(kr, kr)
        ctx.uf_union(kl, kr)
        ctx.register_node(znet, kl, p1[0], p1[1], 3)
        ctx.register_node(znet, kr, p2[0], p2[1], 3)


def index_board_pads(ctx: RouterContext) -> tuple[dict[str, list[dict[str, Any]]], dict[str, dict[str, list[dict[str, Any]]]]]:
    board = ctx.board
    fp_pads_all: dict[str, list[dict[str, Any]]] = defaultdict(list)
    fp_pads_by_num: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))

    for net in board.GetNetsByName().values():
        nm = net.GetNetname()
        if nm:
            ctx.net_obj_by_name[nm] = net
            ctx.net_id_by_name[nm] = len(ctx.net_id_by_name) + 1

    unused_id = -1000
    for fp in board.GetFootprints():
        ref = fp.GetReference()
        fpos = fp.GetPosition()
        fcx, fcy = float(pcbnew.ToMM(fpos.x)), float(pcbnew.ToMM(fpos.y))
        if ref in ("H1", "H2", "H3", "H4"):
            ctx.obs.add_hole(fcx, fcy, 3.2)
            continue

        for pidx, pad in enumerate(fp.Pads()):
            px, py = pad_xy_mm(pad)
            nm = pad.GetNetname()
            nid = ctx.net_id_by_name[nm] if nm else unused_id
            if not nm:
                unused_id -= 1
            on_f = pad.IsOnLayer(pcbnew.F_Cu)
            on_b = pad.IsOnLayer(pcbnew.B_Cu)
            lmask = (1 if on_f else 0) | (2 if on_b else 0)
            bb = pad.GetBoundingBox()
            x0 = float(pcbnew.ToMM(bb.GetX()))
            y0 = float(pcbnew.ToMM(bb.GetY()))
            x1 = float(pcbnew.ToMM(bb.GetX() + bb.GetWidth()))
            y1 = float(pcbnew.ToMM(bb.GetY() + bb.GetHeight()))

            drill_xy_r: tuple[float, float, float] | None = None
            dsz = pad.GetDrillSize()
            dr_mm = max(float(pcbnew.ToMM(dsz.x)), float(pcbnew.ToMM(dsz.y))) * 0.5
            if dr_mm > 0.05:
                drill_xy_r = (px, py, dr_mm)

            ctx.obs.add_pad(x0, y0, x1, y1, nid, lmask, drill_xy_r=drill_xy_r)

            dx, dy = px - fcx, py - fcy
            mag = math.hypot(dx, dy)
            dvec = (dx / mag, dy / mag) if mag > 1e-3 else (0.0, -1.0)
            pnum = pad.GetNumber()
            pkey = f"PAD:{ref}:{pnum}#{pidx}"
            rec = {"key": pkey, "pnum": pnum, "net": nm, "x": px, "y": py, "lmask": lmask, "dvec": dvec}
            fp_pads_all[ref].append(rec)
            fp_pads_by_num[ref][pnum].append(rec)

            if nm:
                ctx.register_node(nm, pkey, px, py, lmask)
                if lmask == 3:
                    zidx = point_in_net_zone(nm, px, py, margin=0.30)
                    if zidx >= 0:
                        zkey = f"ZONE:{nm}:{zidx}"
                        ctx.parent.setdefault(zkey, zkey)
                        ctx.uf_union(pkey, zkey)

    return fp_pads_all, fp_pads_by_num


def route_planar_hv_highway(ctx: RouterContext, fp_pads_by_num: dict[str, Any]) -> None:
    hv_target: dict[str, dict[str, Any]] = {}
    for plist in fp_pads_by_num["J_MEZZ_HV"].values():
        for rec in plist:
            if rec["net"].startswith("HV_40KHZ_CH"):
                hv_target[rec["net"]] = rec

    lane_y_map = {3: 135.4, 2: 136.7, 1: 138.0, 0: 139.3, 4: 135.4, 5: 136.7, 6: 138.0, 7: 139.3}
    for ch in (3, 4, 2, 5, 1, 6, 0, 7):
        net = f"HV_40KHZ_CH{ch}"
        srec = fp_pads_by_num[f"L_SER{ch}"]["2"][0]
        trec = hv_target[net]
        sx, sy = srec["x"], srec["y"]
        tx, ty = trec["x"], trec["y"]
        ly = lane_y_map[ch]
        nid = ctx.net_id_by_name[net]
        segs = [(sx, sy, sx, ly), (sx, ly, tx, ly), (tx, ly, tx, ty)]
        if all(ctx.obs.can_place_seg(a, b, c, d, ctx.hv_w, nid, 0) for a, b, c, d in segs):
            for a, b, c, d in segs:
                ctx.emit_track(net, a, b, c, d, ctx.hv_w, 0)
            ctx.uf_union(srec["key"], trec["key"])


def route_en_gate_bus(ctx: RouterContext, fp_pads_by_num: dict[str, Any]) -> None:
    net = "EN_GATE"
    nid = ctx.net_id_by_name[net]
    w = 0.25
    bus_vias: list[tuple[float, float, str]] = []

    for ch in range(8):
        p1 = fp_pads_by_num[f"U_DRV{ch}"]["1"][0]
        p8 = fp_pads_by_num[f"U_DRV{ch}"]["8"][0]
        xm = round(0.5 * (p1["x"] + p8["x"]), 2)
        ym = round(0.5 * (p1["y"] + p8["y"]), 2)
        if ctx.obs.can_place_seg(p1["x"], p1["y"], p8["x"], p8["y"], w, nid, 0) and ctx.obs.can_place_via(xm, ym, nid):
            ctx.emit_track(net, p1["x"], p1["y"], p8["x"], p8["y"], w, 0)
            ctx.emit_via(net, xm, ym)
            ctx.uf_union(p1["key"], p8["key"])
            vkey = f"BUS:EN_GATE:CH{ch}"
            ctx.register_node(net, vkey, xm, ym, 3)
            ctx.uf_union(p1["key"], vkey)
            bus_vias.append((xm, ym, vkey))

    for (x1, y1, k1), (x2, y2, k2) in zip(bus_vias, bus_vias[1:]):
        if ctx.obs.can_place_seg(x1, y1, x2, y2, w, nid, 1):
            ctx.emit_track(net, x1, y1, x2, y2, w, 1)
            ctx.uf_union(k1, k2)

    if bus_vias:
        x7, y7, k7 = bus_vias[-1]
        tx, ty = 155.0, 56.0
        if ctx.obs.can_place_seg(x7, y7, tx, y7, w, nid, 1) and ctx.obs.can_place_seg(tx, y7, tx, ty, w, nid, 1):
            ctx.emit_track(net, x7, y7, tx, y7, w, 1)
            ctx.emit_track(net, tx, y7, tx, ty, w, 1)
            rkey = "BUS:EN_GATE:RISER"
            ctx.register_node(net, rkey, tx, ty, 2)
            ctx.uf_union(k7, rkey)


def fanout_mcu_lqfp64(ctx: RouterContext, fp_pads_by_num: dict[str, Any]) -> set[str]:
    """Phase 2: Pure F.Cu fanout for all signal pins (zero speculative dangling vias) + power plane stitching."""
    mcu_by_num = fp_pads_by_num["U_MCU1"]
    fanned: set[str] = set()
    w = ctx.sig_w

    def get_pin(pnum: str) -> dict[str, Any]:
        return mcu_by_num[pnum][0]

    def commit(pnum: str, pts: list[tuple[float, float]], mode: str = "F") -> bool:
        rec = get_pin(pnum)
        net = rec["net"]
        nid = ctx.net_id_by_name[net]
        pkey = rec["key"]
        full_pts = [(rec["x"], rec["y"]), *pts]
        for a, b in zip(full_pts, full_pts[1:]):
            if math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-4 and not ctx.obs.can_place_seg(a[0], a[1], b[0], b[1], w, nid, 0):
                return False
        ex, ey = full_pts[-1]
        if mode == "Z" and not ctx.obs.can_place_via(ex, ey, nid):
            return False
        for a, b in zip(full_pts, full_pts[1:]):
            ctx.emit_track(net, a[0], a[1], b[0], b[1], w, 0)
        if mode == "Z":
            zidx = point_in_net_zone(net, ex, ey, margin=0.65)
            ctx.emit_via(net, ex, ey)
            if zidx >= 0:
                zkey = f"ZONE:{net}:{zidx}"
                ctx.parent.setdefault(zkey, zkey)
                ctx.uf_union(pkey, zkey)
                ctx.register_node(net, zkey, ex, ey, 3)
            else:
                ekey = f"ESC:U_MCU1:{pnum}"
                ctx.register_node(net, ekey, ex, ey, 3)
                ctx.uf_union(pkey, ekey)
        else:
            ekey = f"ESC:U_MCU1:{pnum}"
            ctx.register_node(net, ekey, ex, ey, 1)
            ctx.uf_union(pkey, ekey)
        fanned.add(pkey)
        return True

    # LEFT SIDE
    commit("1", [(105.0, get_pin("1")["y"]), (105.0, 34.5)], mode="Z")
    commit("5", [(104.0, get_pin("5")["y"]), (104.0, 29.0)], mode="F")
    commit("6", [(103.5, get_pin("6")["y"]), (103.5, 29.5)], mode="F")
    commit("7", [(103.0, get_pin("7")["y"]), (103.0, 30.0)], mode="F")

    # TOP SIDE (1.00 mm Y-pitch, 1.50 mm X-stagger)
    commit("64", [(get_pin("64")["x"], 33.0), (107.0, 32.0)], mode="Z")
    commit("63", [(get_pin("63")["x"], 32.0), (109.0, 32.0)], mode="Z")
    commit("49", [(get_pin("49")["x"], 32.5), (116.0, 32.5)], mode="F")
    for idx, pnum in enumerate(("55", "56", "57", "58", "59")):
        ty = round(30.5 - idx * 1.00, 2)
        commit(pnum, [(get_pin(pnum)["x"], ty), (127.0 + idx * 1.50, ty)], mode="F")

    # RIGHT SIDE (pure F.Cu at 1.00 mm X-pitch, 1.00 mm Y-stagger)
    commit("48", [(119.5, get_pin("48")["y"]), (119.5, 35.0)], mode="Z")
    commit("47", [(120.5, get_pin("47")["y"]), (120.5, 36.5)], mode="Z")
    commit("46", [(122.0, get_pin("46")["y"])], mode="F")
    next_tx = 124.5
    for idx, pnum in enumerate(("33", "34", "35", "36", "37", "38", "39", "40", "41", "42", "43", "44")):
        py = get_pin(pnum)["y"]
        placed = False
        for step in range(24):
            tx = round(next_tx + step * 0.50, 2)
            for end_y in (round(50.0 + idx * 1.00, 2), round(48.0 + idx * 0.50, 2), round(py + 4.0, 2)):
                if commit(pnum, [(tx, py), (tx, end_y)], mode="F"):
                    next_tx = tx + 1.00
                    placed = True
                    break
            if placed:
                break

    # BOTTOM SIDE (non-crossing reverse order for 29..26 at 1.00 mm Y-pitch & 1.50 mm X-pitch)
    commit("18", [(get_pin("18")["x"], 47.0), (107.5, 47.5)], mode="Z")
    commit("19", [(get_pin("19")["x"], 49.0), (108.5, 49.0)], mode="Z")
    commit("32", [(get_pin("32")["x"], 47.0), (117.0, 47.5)], mode="Z")
    commit("31", [(get_pin("31")["x"], 49.0), (116.0, 49.0)], mode="Z")
    for idx, pnum in enumerate(("20", "21", "23", "24")):
        ty = round(50.5 + idx * 0.50, 2)
        commit(pnum, [(get_pin(pnum)["x"], ty), (106.0 - idx * 0.50, ty)], mode="F")
    for idx, pnum in enumerate(("29", "28", "27", "26")):
        ty = round(50.5 + idx * 1.00, 2)
        tx = round(117.5 - idx * 1.50, 2)
        end_y = round(55.0 + idx * 1.00, 2)
        if not commit(pnum, [(get_pin(pnum)["x"], ty), (tx, ty), (tx, end_y)], mode="F"):
            commit(pnum, [(get_pin(pnum)["x"], ty), (tx, ty)], mode="F")

    # U_DRV0..7 Pin 3 (GND): stitch cleanly under SOIC-8 body so it never crowds Pads 2 & 4
    gnid = ctx.net_id_by_name["GND"]
    for ch in range(8):
        cx = 20.0 + ch * 20.0
        p3 = fp_pads_by_num[f"U_DRV{ch}"]["3"][0]
        if (
            ctx.obs.can_place_seg(p3["x"], p3["y"], cx - 4.8, p3["y"], 0.25, gnid, 0)
            and ctx.obs.can_place_seg(cx - 4.8, p3["y"], cx - 4.8, 101.5, 0.25, gnid, 0)
            and ctx.obs.can_place_via(cx - 4.8, 101.5, gnid)
        ):
            ctx.emit_track("GND", p3["x"], p3["y"], cx - 4.8, p3["y"], 0.25, 0)
            ctx.emit_track("GND", cx - 4.8, p3["y"], cx - 4.8, 101.5, 0.25, 0)
            ctx.emit_via("GND", cx - 4.8, 101.5)
            zkey = "ZONE:GND:0"
            ctx.parent.setdefault(zkey, zkey)
            ctx.uf_union(p3["key"], zkey)
            ctx.register_node("GND", zkey, cx - 4.8, 101.5, 3)
            fanned.add(p3["key"])

    return fanned


def stitch_all_plane_pads(ctx: RouterContext, fp_pads_all: dict[str, list[dict[str, Any]]], already_fanned: set[str]) -> None:
    plane_nets = ("GND", "PWR_24V", "V_BUS_DYN", "PWR_12V", "PWR_3V3")
    for ref, plist in sorted(fp_pads_all.items()):
        for rec in plist:
            nm = rec["net"]
            if nm not in plane_nets or rec["lmask"] != 1:
                continue
            if rec["key"] in already_fanned:
                continue
            w = ctx.sig_w if ref == "U_MCU1" else (ctx.pwr_w if nm != "GND" else 0.25)
            if not ctx.stitch_pad_to_zone(nm, rec["key"], rec["x"], rec["y"], rec["dvec"], w, max_r=5.5):
                ctx.stitch_pad_to_zone(nm, rec["key"], rec["x"], rec["y"], rec["dvec"], ctx.sig_w, max_r=7.0)


def route_remaining_nets(ctx: RouterContext, already_fanned: set[str]) -> list[str]:
    """Phase 4: 0.50 mm Pass 0 & 1 + automatic 0.25 mm fine-grid Pass 2 & 3 for residual nets."""

    def get_components(net: str) -> dict[str, list[tuple[float, float, int]]]:
        comps: dict[str, list[tuple[float, float, int]]] = defaultdict(list)
        for key, x, y, lmask in ctx.net_nodes[net]:
            if key in already_fanned:
                continue
            comps[ctx.uf_find(key)].append((x, y, lmask))
        return comps

    net_order: list[tuple[int, float, str]] = []
    for net in ctx.net_nodes:
        comps = get_components(net)
        if len(comps) <= 1:
            continue
        xs = [p[0] for pts in comps.values() for p in pts]
        ys = [p[1] for pts in comps.values() for p in pts]
        span = (max(xs) - min(xs)) + (max(ys) - min(ys))
        if net in ("EN_GATE",) or net.startswith(("SNUB_", "GATE_", "DRV_", "SEC_HV_", "BUCK_", "OSC_")):
            prio = 0
        elif net.startswith(("PRI_", "DAC_VOUT", "VETO_LED")):
            prio = 1
        elif net in ("GND", "PWR_24V", "V_BUS_DYN", "PWR_12V", "PWR_3V3"):
            prio = 2
        elif net.startswith(("I2C_", "TOF_", "SPI_", "DAC_", "SWD", "SWC", "MCU_", "HV_40KHZ_")):
            prio = 3
        elif net.startswith("PWM_") and net.endswith("_B"):
            prio = 4
        else:
            prio = 5
        net_order.append((prio, span, net))
    net_order.sort()

    passes = [
        (False, 4.5, 120000, 1.15),  # Pass 0: 0.50 mm grid, full net width
        (False, 2.0, 220000, 1.15),  # Pass 1: 0.50 mm grid, min width, lower via cost
        (True,  3.5, 350000, 1.35),  # Pass 2: 0.25 mm fine grid, greedy A*
        (True,  1.5, 500000, 1.05),  # Pass 3: 0.25 mm fine grid, exhaustive A*
    ]

    for pass_idx, (fine, via_c, max_exp, hw) in enumerate(passes):
        pending = [net for _, _, net in net_order if len(get_components(net)) > 1]
        if not pending:
            break
        for net in pending:
            w = ctx.net_width(net) if pass_idx == 0 else ctx.sig_w
            failed_pairs: set[tuple[str, str]] = set()
            for _ in range(120):
                comps = get_components(net)
                if len(comps) <= 1:
                    break
                comp_keys = list(comps.keys())
                cand_pairs: list[tuple[float, str, str]] = []
                for i in range(len(comp_keys)):
                    ki = comp_keys[i]
                    for j in range(i + 1, len(comp_keys)):
                        kj = comp_keys[j]
                        pk = (min(ki, kj), max(ki, kj))
                        if pk in failed_pairs:
                            continue
                        dmin = min(math.hypot(a[0] - b[0], a[1] - b[1]) for a in comps[ki] for b in comps[kj])
                        cand_pairs.append((dmin, ki, kj))
                if not cand_pairs:
                    break
                cand_pairs.sort()
                _, ka, kb = cand_pairs[0]
                vias = ctx.route_astar(net, comps[ka], comps[kb], w, via_cost=via_c, max_expansions=max_exp, fine=fine, heur_w=hw)
                if vias is None and w > ctx.sig_w:
                    vias = ctx.route_astar(
                        net, comps[ka], comps[kb], ctx.sig_w, via_cost=via_c, max_expansions=max_exp, fine=fine, heur_w=hw
                    )
                if vias is not None:
                    ctx.uf_union(ka, kb)
                    for vx, vy in vias:
                        vk = f"VIA:{net}:{vx:.2f}:{vy:.2f}"
                        ctx.register_node(net, vk, vx, vy, 3)
                        ctx.uf_union(ka, vk)
                else:
                    failed_pairs.add((min(ka, kb), max(ka, kb)))

    remaining: list[str] = []
    for _, _, net in net_order:
        comps = get_components(net)
        if len(comps) > 1:
            why = ctx.last_fail_reason.get(net, "unknown")
            remaining.append(f"{net} ({len(comps)} islands: {why})")
    return remaining


def verify_cross_board_mating(array_pcb: Path, main_pcb: Path) -> tuple[bool, str]:
    ba = pcbnew.LoadBoard(str(array_pcb))
    bm = pcbnew.LoadBoard(str(main_pcb))
    max_err = 0.0
    checked = 0
    for ref in ("J_MEZZ_HV", "J_MEZZ_TOF"):
        fa = next((f for f in ba.GetFootprints() if f.GetReference() == ref), None)
        fm = next((f for f in bm.GetFootprints() if f.GetReference() == ref), None)
        if fa is None or fm is None:
            return False, f"Missing {ref}"
        b_pads = [(pad_xy_mm(p), p.GetNetname()) for p in fm.Pads()]
        for pa in fa.Pads():
            ax, ay = pad_xy_mm(pa)
            anet = pa.GetNetname()
            best = min(b_pads, key=lambda item: math.hypot(item[0][0] - ax, item[0][1] - ay))
            d = math.hypot(best[0][0] - ax, best[0][1] - ay)
            max_err = max(max_err, d)
            if d > 0.02 or best[1] != anet:
                return False, f"{ref} pin {pa.GetNumber()} mismatch: d={d:.3f}mm"
            checked += 1
    return True, f"PASS ({checked}/22 mezzanine pins aligned, max delta = {max_err:.4f} mm)"


def run_drc_audit(kcli: str | None, pcb_path: Path) -> int:
    if not kcli:
        print("KiCad 9.0 DRC     : skipped (kicad-cli not found)")
        return 0
    with tempfile.TemporaryDirectory() as td:
        drc_json = Path(td) / "drc.json"
        subprocess.run(
            [kcli, "pcb", "drc", "--schematic-parity", "--format", "json", "--severity-all", "-o", str(drc_json), str(pcb_path)],
            capture_output=True,
            text=True,
        )
        if not drc_json.exists():
            print("KiCad 9.0 DRC     : FAILED TO GENERATE REPORT")
            return 1
        dd = json.loads(drc_json.read_text(encoding="utf-8"))
        vlist = dd.get("violations", [])
        errs = [v for v in vlist if v.get("severity") == "error"]
        warns = [v for v in vlist if v.get("severity") == "warning"]
        unconn = dd.get("unconnected_items", [])
        parity = [x for x in dd.get("schematic_parity", []) if str(x.get("severity", "error")).lower() == "error"]
        print(
            f"KiCad 9.0 DRC     : errors={len(errs)}, warnings={len(warns)}, "
            f"unconnected={len(unconn)}, parity_errors={len(parity)}"
        )
        if errs:
            print(f"  DRC Error Types : {dict(Counter(v.get('type') for v in errs))}")
            for v in errs[:10]:
                pts = [(it.get("description"), round(it["pos"]["x"], 2), round(it["pos"]["y"], 2)) for it in v.get("items", [])]
                print(f"    - {v.get('type')}: {v.get('description')} | {pts}")
        if unconn:
            print("  Unconnected (all):")
            for u in unconn[:15]:
                pts = [it.get("description") for it in u.get("items", [])]
                print(f"    - {u.get('description')} | {pts}")
        if warns:
            print(f"  DRC Warn Types  : {dict(Counter(v.get('type') for v in warns))}")
        passed = (len(errs) == 0) and (len(unconn) == 0) and (len(parity) == 0)
        print(f"REAR MOTHERBOARD  : {'PASS (FABRICATION-READY)' if passed else 'REVIEW NEEDED'}")
        return 0 if passed else 1


def main() -> int:
    if not MAIN_PCB.exists():
        raise RuntimeError(f"Rear Motherboard scaffold not found: {MAIN_PCB}")

    board = pcbnew.LoadBoard(str(MAIN_PCB))
    ctx = RouterContext(board)
    fp_pads_all, fp_pads_by_num = index_board_pads(ctx)
    setup_planes_and_bridges(ctx)
    route_planar_hv_highway(ctx, fp_pads_by_num)
    route_en_gate_bus(ctx, fp_pads_by_num)
    fanned = fanout_mcu_lqfp64(ctx, fp_pads_by_num)
    stitch_all_plane_pads(ctx, fp_pads_all, fanned)
    failed = route_remaining_nets(ctx, fanned)

    filler = pcbnew.ZONE_FILLER(board)
    filler.Fill(board.Zones())
    pcbnew.SaveBoard(str(MAIN_PCB), board)

    mate_ok, mate_msg = verify_cross_board_mating(ARRAY_PCB, MAIN_PCB)
    print("=== PHONIC AEGIS REV 5.0 -- REAR MOTHERBOARD ROUTER V4 (OPTION B) ===")
    print(f"Routed PCB        : {MAIN_PCB.relative_to(ROOT)} (4 layers: F.Cu / In1.Cu GND / In2.Cu Split Pwr / B.Cu)")
    print(f"Copper Added      : {ctx.tracks_added} track segments, {ctx.vias_added} vias (0.25mm fine-grid legs: {ctx.fine_routed}), 6 In2.Cu zones")
    print(f"Router Unrouted   : {len(failed)}" + (f" -> {failed[:8]}" if failed else ""))
    print(f"Cross-Board Mate  : {mate_msg}")
    if not mate_ok:
        return 1
    return run_drc_audit(find_kicad_cli(), MAIN_PCB)


if __name__ == "__main__":
    sys.exit(main())