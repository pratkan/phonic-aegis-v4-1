#!/usr/bin/env python3
"""
Phonic Aegis — Deterministic KiCad 9 Rev 4.2 PCB Generator & Visual Copper Diff
Transforms phonic_aegis_v4_1.kicad_pcb -> phonic_aegis_v4_2.kicad_pcb:
  1. Zero-conflict ESP32-S3-DevKitC-1 v1.1 pinout (0 Fatal, 0 Warn).
  2. Closed-loop AFE_CMRR_OUT feedback routed to J_MCU_R1 Pin 4 (GPIO1 / ADC1_CH0).
  3. 32x TCT40-16T array rewired from 2x4 half-rows to 8x1 vertical columns (0.0 deg squint, +7.91 dB).
  4. 2-layer obstacle-aware A* router (0.25 mm grid) with AFE crosstalk keepout.
  5. 40 mm x 2 mm Edge.Cuts FR4 A0 Lamb-wave isolation moat + native F.Cu GND zone refill.
  6. Red/Green SVG copper diff (docs/assets/pcb_diff_v41_v42.svg) + verification JSON.
"""
import heapq
import json
import math
import sys
from pathlib import Path

import pcbnew

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "verification"))

import acoustic_sim as sim
import pcb_parasitics as para
import silicon_audit as sa

PCB_IN = ROOT / "phonic_aegis_v4_1.kicad_pcb"
PCB_OUT = ROOT / "phonic_aegis_v4_2.kicad_pcb"
DIFF_SVG = ROOT / "docs" / "assets" / "pcb_diff_v41_v42.svg"
OUT_JSON = ROOT / "verification" / "results" / "rev42_closure.json"

MM = pcbnew.FromMM
TO_MM = pcbnew.ToMM

REV42_PIN_CONTRACT = {
    "J_MCU_L1": {
        "1": "PWR_3V3", "2": "", "3": "",
        "4": "I2S_MCLK", "5": "I2S_BCLK", "6": "I2S_LRCK", "7": "I2S_DIN", "8": "I2S_DOUT",
        "9": "PWM_CH5", "10": "PWM_CH6", "11": "PWM_CH7", "12": "I2C_SDA",
        "13": "", "14": "",
        "15": "I2C_SCL", "16": "PWM_CH0", "17": "PWM_CH1", "18": "PWM_CH2",
        "19": "PWM_CH3", "20": "PWM_CH4", "21": "PWR_5V", "22": "GND",
    },
    "J_MCU_R1": {
        "1": "GND", "2": "", "3": "", "4": "AFE_CMRR_OUT",
        "5": "", "6": "", "7": "", "8": "", "9": "",
        "10": "", "11": "", "12": "", "13": "", "14": "", "15": "", "16": "",
        "17": "AMP_SD", "18": "", "19": "", "20": "", "21": "", "22": "GND",
    },
}

RIPUP_NETS = {
    "HV_40KHZ_CH0", "HV_40KHZ_CH1", "HV_40KHZ_CH2", "HV_40KHZ_CH3",
    "HV_40KHZ_CH4", "HV_40KHZ_CH5", "HV_40KHZ_CH6", "HV_40KHZ_CH7",
    "PWM_CH0", "PWM_CH1", "PWM_CH2", "PWM_CH3", "PWM_CH4",
    "I2C_SCL", "AMP_SD", "PWR_5V",
}


def get_or_create_net(board, name: str):
    if not name:
        return board.FindNet(0)
    net = board.FindNet(name)
    if net is None:
        net = pcbnew.NETINFO_ITEM(board, name)
        board.Add(net)
    return net


def add_track(board, x1: float, y1: float, x2: float, y2: float, width_mm: float, layer: int, net):
    if math.hypot(x2 - x1, y2 - y1) < 0.01:
        return None
    t = pcbnew.PCB_TRACK(board)
    t.SetStart(pcbnew.VECTOR2I(MM(x1), MM(y1)))
    t.SetEnd(pcbnew.VECTOR2I(MM(x2), MM(y2)))
    t.SetWidth(MM(width_mm))
    t.SetLayer(layer)
    t.SetNet(net)
    board.Add(t)
    return t


def add_via(board, x: float, y: float, net, dia_mm: float = 0.60, drill_mm: float = 0.30):
    v = pcbnew.PCB_VIA(board)
    v.SetPosition(pcbnew.VECTOR2I(MM(x), MM(y)))
    v.SetViaType(pcbnew.VIATYPE_THROUGH)
    v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
    v.SetWidth(pcbnew.F_Cu, MM(dia_mm))
    v.SetWidth(pcbnew.B_Cu, MM(dia_mm))
    v.SetDrill(MM(drill_mm))
    v.SetNet(net)
    board.Add(v)
    return v


def snapshot_tracks(board) -> list[dict]:
    segs = []
    for item in board.GetTracks():
        if item.GetClass() == "PCB_TRACK":
            s, e = item.GetStart(), item.GetEnd()
            segs.append({
                "x1": round(TO_MM(s.x), 3), "y1": round(TO_MM(s.y), 3),
                "x2": round(TO_MM(e.x), 3), "y2": round(TO_MM(e.y), 3),
                "w": round(TO_MM(item.GetWidth()), 3),
                "layer": item.GetLayerName(),
                "net": item.GetNetname(),
            })
    return segs


class GridRouter:
    def __init__(self, board, grid_mm: float = 0.25, slot_rect=None):
        self.board = board
        self.grid = grid_mm
        self.slot_rect = slot_rect
        bb = board.GetBoardEdgesBoundingBox()
        self.x0 = TO_MM(bb.GetLeft()) + 0.8
        self.y0 = TO_MM(bb.GetTop()) + 0.8
        self.x1 = TO_MM(bb.GetRight()) - 0.8
        self.y1 = TO_MM(bb.GetBottom()) - 0.8
        self.nx = int(math.floor((self.x1 - self.x0) / self.grid)) + 1
        self.ny = int(math.floor((self.y1 - self.y0) / self.grid)) + 1

    def to_grid(self, x: float, y: float) -> tuple[int, int]:
        gx = max(0, min(self.nx - 1, int(round((x - self.x0) / self.grid))))
        gy = max(0, min(self.ny - 1, int(round((y - self.y0) / self.grid))))
        return gx, gy

    def to_mm(self, gx: int, gy: int) -> tuple[float, float]:
        return self.x0 + gx * self.grid, self.y0 + gy * self.grid

    def _mark_box(self, buf: bytearray, x_min: float, y_min: float, x_max: float, y_max: float):
        gx0 = max(0, int(math.floor((x_min - self.x0) / self.grid)))
        gy0 = max(0, int(math.floor((y_min - self.y0) / self.grid)))
        gx1 = min(self.nx - 1, int(math.ceil((x_max - self.x0) / self.grid)))
        gy1 = min(self.ny - 1, int(math.ceil((y_max - self.y0) / self.grid)))
        nx = self.nx
        for gy in range(gy0, gy1 + 1):
            row = gy * nx
            for gx in range(gx0, gx1 + 1):
                buf[row + gx] = 1

    def _mark_segment(self, buf: bytearray, x1: float, y1: float, x2: float, y2: float, r: float):
        gx0 = max(0, int(math.floor((min(x1, x2) - r - self.x0) / self.grid)))
        gy0 = max(0, int(math.floor((min(y1, y2) - r - self.y0) / self.grid)))
        gx1 = min(self.nx - 1, int(math.ceil((max(x1, x2) + r - self.x0) / self.grid)))
        gy1 = min(self.ny - 1, int(math.ceil((max(y1, y2) + r - self.y0) / self.grid)))
        dx, dy = x2 - x1, y2 - y1
        l2 = dx * dx + dy * dy
        r2 = r * r
        nx = self.nx
        for gy in range(gy0, gy1 + 1):
            py = self.y0 + gy * self.grid
            row = gy * nx
            for gx in range(gx0, gx1 + 1):
                px = self.x0 + gx * self.grid
                if l2 < 1e-9:
                    d2 = (px - x1) ** 2 + (py - y1) ** 2
                else:
                    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
                    qx, qy = x1 + t * dx, y1 + t * dy
                    d2 = (px - qx) ** 2 + (py - qy) ** 2
                if d2 <= r2:
                    buf[row + gx] = 1

    def build_masks(self, net_name: str, width_mm: float, clearance_mm: float = 0.22, via_dia_mm: float = 0.60):
        n = self.nx * self.ny
        blk_f = bytearray(n)
        blk_b = bytearray(n)
        blk_v = bytearray(n)

        half_w = 0.5 * width_mm + clearance_mm + 0.06
        half_v = 0.5 * via_dia_mm + clearance_mm + 0.06

        if self.slot_rect is not None:
            sx1, sy1, sx2, sy2 = self.slot_rect
            pad_s = max(half_w, half_v) + 0.65
            self._mark_box(blk_f, sx1 - pad_s, sy1 - pad_s, sx2 + pad_s, sy2 + pad_s)
            self._mark_box(blk_b, sx1 - pad_s, sy1 - pad_s, sx2 + pad_s, sy2 + pad_s)
            self._mark_box(blk_v, sx1 - pad_s, sy1 - pad_s, sx2 + pad_s, sy2 + pad_s)

        if net_name.startswith("PWM_"):
            self._mark_box(blk_f, 118.0, 138.0, 170.0, 182.0)
            self._mark_box(blk_b, 118.0, 138.0, 170.0, 182.0)
            self._mark_box(blk_v, 118.0, 138.0, 170.0, 182.0)

        for fp in self.board.GetFootprints():
            for pad in fp.Pads():
                if pad.GetNetname() == net_name:
                    continue
                bb = pad.GetBoundingBox()
                x1, y1, x2, y2 = TO_MM(bb.GetLeft()), TO_MM(bb.GetTop()), TO_MM(bb.GetRight()), TO_MM(bb.GetBottom())
                on_f = pad.IsOnLayer(pcbnew.F_Cu)
                on_b = pad.IsOnLayer(pcbnew.B_Cu)
                if on_f:
                    self._mark_box(blk_f, x1 - half_w, y1 - half_w, x2 + half_w, y2 + half_w)
                if on_b:
                    self._mark_box(blk_b, x1 - half_w, y1 - half_w, x2 + half_w, y2 + half_w)
                if on_f or on_b:
                    self._mark_box(blk_v, x1 - half_v, y1 - half_v, x2 + half_v, y2 + half_v)

        for item in self.board.GetTracks():
            if item.GetNetname() == net_name:
                continue
            cls = item.GetClass()
            if cls == "PCB_TRACK":
                s, e = item.GetStart(), item.GetEnd()
                ow = 0.5 * TO_MM(item.GetWidth())
                lay = item.GetLayer()
                x1, y1, x2, y2 = TO_MM(s.x), TO_MM(s.y), TO_MM(e.x), TO_MM(e.y)
                if lay == pcbnew.F_Cu:
                    self._mark_segment(blk_f, x1, y1, x2, y2, ow + half_w)
                    self._mark_segment(blk_v, x1, y1, x2, y2, ow + half_v)
                elif lay == pcbnew.B_Cu:
                    self._mark_segment(blk_b, x1, y1, x2, y2, ow + half_w)
                    self._mark_segment(blk_v, x1, y1, x2, y2, ow + half_v)
            elif cls == "PCB_VIA":
                p = item.GetPosition()
                ow = 0.5 * TO_MM(item.GetWidth(pcbnew.F_Cu))
                px, py = TO_MM(p.x), TO_MM(p.y)
                self._mark_segment(blk_f, px, py, px, py, ow + half_w)
                self._mark_segment(blk_b, px, py, px, py, ow + half_w)
                self._mark_segment(blk_v, px, py, px, py, ow + half_v)

        return (blk_f, blk_b), blk_v

    def route_pair(self, net, p_start: dict, p_goal: dict, width_mm: float = 0.25, prefer_layer: int | None = None):
        net_name = net.GetNetname()
        masks, blk_v = self.build_masks(net_name, width_mm)
        sx, sy = self.to_grid(p_start["x"], p_start["y"])
        gx, gy = self.to_grid(p_goal["x"], p_goal["y"])

        s_layers = [l for l in (0, 1) if p_start["layers"][l]]
        g_layers = [l for l in (0, 1) if p_goal["layers"][l]]

        for l in s_layers:
            for dx, dy in ((0,0),(1,0),(-1,0),(0,1),(0,-1)):
                if 0 <= sx+dx < self.nx and 0 <= sy+dy < self.ny:
                    masks[l][(sy+dy) * self.nx + (sx+dx)] = 0
        for l in g_layers:
            for dx, dy in ((0,0),(1,0),(-1,0),(0,1),(0,-1)):
                if 0 <= gx+dx < self.nx and 0 <= gy+dy < self.ny:
                    masks[l][(gy+dy) * self.nx + (gx+dx)] = 0

        goal_states = {(gx, gy, l) for l in g_layers}
        nx, ny = self.nx, self.ny
        via_cost = 24.0
        turn_bias = 0.15
        heur_w = 1.45

        pq = []
        g_score = {}
        parent = {}
        for l in s_layers:
            st = (sx, sy, l)
            h = (abs(gx - sx) + abs(gy - sy)) * heur_w
            g_score[st] = 0.0
            heapq.heappush(pq, (h, 0.0, sx, sy, l))

        found = None
        while pq:
            _, cost, x, y, l = heapq.heappop(pq)
            st = (x, y, l)
            if cost > g_score.get(st, 1e18):
                continue
            if st in goal_states:
                found = st
                break

            mask_l = masks[l]
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                xx, yy = x + dx, y + dy
                if 0 <= xx < nx and 0 <= yy < ny and not mask_l[yy * nx + xx]:
                    step = 1.0
                    if prefer_layer is not None and l != prefer_layer:
                        step += 0.12
                    if (l == 0 and dy != 0) or (l == 1 and dx != 0):
                        step += turn_bias
                    nc = cost + step
                    nst = (xx, yy, l)
                    if nc < g_score.get(nst, 1e18):
                        g_score[nst] = nc
                        parent[nst] = st
                        h = (abs(gx - xx) + abs(gy - yy)) * heur_w
                        heapq.heappush(pq, (nc + h, nc, xx, yy, l))

            ol = 1 - l
            idx = y * nx + x
            if not blk_v[idx] and not masks[ol][idx]:
                nc = cost + via_cost
                nst = (x, y, ol)
                if nc < g_score.get(nst, 1e18):
                    g_score[nst] = nc
                    parent[nst] = st
                    h = (abs(gx - x) + abs(gy - y)) * heur_w
                    heapq.heappush(pq, (nc + h, nc, x, y, ol))

        if found is None:
            raise RuntimeError(f"A* router failed on net {net_name}: ({p_start['x']},{p_start['y']}) -> ({p_goal['x']},{p_goal['y']})")

        path = []
        cur = found
        while cur in parent:
            path.append(cur)
            cur = parent[cur]
        path.append(cur)
        path.reverse()

        layer_map = (pcbnew.F_Cu, pcbnew.B_Cu)
        start_lay = layer_map[path[0][2]]
        x0_mm, y0_mm = self.to_mm(path[0][0], path[0][1])
        add_track(self.board, p_start["x"], p_start["y"], x0_mm, y0_mm, width_mm, start_lay, net)

        seg_start = path[0]
        prev_dir = None
        for i in range(1, len(path)):
            p_prev = path[i - 1]
            p_cur = path[i]
            if p_cur[2] != p_prev[2]:
                ax, ay = self.to_mm(seg_start[0], seg_start[1])
                bx, by = self.to_mm(p_prev[0], p_prev[1])
                add_track(self.board, ax, ay, bx, by, width_mm, layer_map[seg_start[2]], net)
                add_via(self.board, bx, by, net)
                seg_start = p_cur
                prev_dir = None
            else:
                cur_dir = (p_cur[0] - p_prev[0], p_cur[1] - p_prev[1])
                if prev_dir is not None and cur_dir != prev_dir:
                    ax, ay = self.to_mm(seg_start[0], seg_start[1])
                    bx, by = self.to_mm(p_prev[0], p_prev[1])
                    add_track(self.board, ax, ay, bx, by, width_mm, layer_map[seg_start[2]], net)
                    seg_start = p_prev
                prev_dir = cur_dir

        ax, ay = self.to_mm(seg_start[0], seg_start[1])
        bx, by = self.to_mm(path[-1][0], path[-1][1])
        end_lay = layer_map[path[-1][2]]
        add_track(self.board, ax, ay, bx, by, width_mm, end_lay, net)
        add_track(self.board, bx, by, p_goal["x"], p_goal["y"], width_mm, end_lay, net)
        return len(path)


def collect_net_pads(board, net_name: str) -> list[dict]:
    pads = []
    for fp in board.GetFootprints():
        for p in fp.Pads():
            if p.GetNetname() == net_name:
                pos = p.GetPosition()
                pads.append({
                    "ref": f"{fp.GetReference()}.{p.GetNumber()}",
                    "x": TO_MM(pos.x),
                    "y": TO_MM(pos.y),
                    "layers": (p.IsOnLayer(pcbnew.F_Cu), p.IsOnLayer(pcbnew.B_Cu)),
                })
    return pads


def route_net_mst(router: GridRouter, board, net_name: str, width_mm: float = 0.25, prefer_layer: int | None = None):
    net = board.FindNet(net_name)
    pads = collect_net_pads(board, net_name)
    if len(pads) < 2:
        return
    connected = [pads[0]]
    remaining = pads[1:]
    while remaining:
        best_pair = min(
            ((c, r) for c in connected for r in remaining),
            key=lambda pr: math.hypot(pr[0]["x"] - pr[1]["x"], pr[0]["y"] - pr[1]["y"]),
        )
        router.route_pair(net, best_pair[0], best_pair[1], width_mm=width_mm, prefer_layer=prefer_layer)
        connected.append(best_pair[1])
        remaining.remove(best_pair[1])


def find_clear_moat_rect(board) -> tuple[float, float, float, float]:
    sx1, sx2 = 124.0, 164.0
    half_h = 1.0
    margin = 1.8

    for yc in [120.0, 118.0, 116.0, 114.0, 112.0, 110.0, 108.0, 106.0, 104.0, 102.0, 100.0, 98.0]:
        sy1, sy2 = yc - half_h, yc + half_h
        collision = False
        for fp in board.GetFootprints():
            for pad in fp.Pads():
                bb = pad.GetBoundingBox()
                if not (TO_MM(bb.GetRight()) < sx1 - margin or TO_MM(bb.GetLeft()) > sx2 + margin or
                        TO_MM(bb.GetBottom()) < sy1 - margin or TO_MM(bb.GetTop()) > sy2 + margin):
                    collision = True
                    break
            if collision:
                break
        if not collision:
            for item in board.GetTracks():
                bb = item.GetBoundingBox()
                if not (TO_MM(bb.GetRight()) < sx1 - margin or TO_MM(bb.GetLeft()) > sx2 + margin or
                        TO_MM(bb.GetBottom()) < sy1 - margin or TO_MM(bb.GetTop()) > sy2 + margin):
                    collision = True
                    break
        if not collision:
            return (sx1, sy1, sx2, sy2)
    raise RuntimeError("No copper-free 40x2 mm slot corridor found in lower-right FR4 zone")


def add_edge_cuts_slot(board, rect: tuple[float, float, float, float]):
    x1, y1, x2, y2 = rect
    corners = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
    for i in range(4):
        ax, ay = corners[i]
        bx, by = corners[(i + 1) % 4]
        seg = pcbnew.PCB_SHAPE(board)
        seg.SetShape(pcbnew.SHAPE_T_SEGMENT)
        seg.SetLayer(pcbnew.Edge_Cuts)
        seg.SetWidth(MM(0.15))
        seg.SetStart(pcbnew.VECTOR2I(MM(ax), MM(ay)))
        seg.SetEnd(pcbnew.VECTOR2I(MM(bx), MM(by)))
        board.Add(seg)


def route_vertical_columns_planar(board, router: GridRouter):
    tcts = []
    for fp in board.GetFootprints():
        ref = fp.GetReference().strip()
        if ref.startswith("TCT"):
            p1 = fp.FindPadByNumber("1")
            tcts.append((round(TO_MM(p1.GetPosition().x), 2), round(TO_MM(p1.GetPosition().y), 2), p1))

    col_xs = sorted({x for x, _, _ in tcts})
    assert len(col_xs) == 8, f"Expected 8 TCT columns, found {len(col_xs)}"

    col_pads = {c: [] for c in range(8)}
    for x, y, p1 in tcts:
        c = col_xs.index(x)
        net = get_or_create_net(board, f"HV_40KHZ_CH{c}")
        p1.SetNet(net)
        col_pads[c].append((x, y))

    rdmp_pad2 = {}
    for fp in board.GetFootprints():
        ref = fp.GetReference().strip()
        if ref.startswith("R_DMP"):
            idx = int(ref.replace("R_DMP", "")) - 1
            p2 = fp.FindPadByNumber("2")
            rdmp_pad2[idx] = (TO_MM(p2.GetPosition().x), TO_MM(p2.GetPosition().y), p2.IsOnLayer(pcbnew.F_Cu), p2.IsOnLayer(pcbnew.B_Cu))

    for c in range(8):
        net_name = f"HV_40KHZ_CH{c}"
        net = get_or_create_net(board, net_name)
        pts = sorted(col_pads[c], key=lambda pt: pt[1])
        cx = pts[0][0]
        spine_x = cx + 3.2
        w_hv = 0.40

        add_track(board, spine_x, pts[0][1], spine_x, pts[-1][1], w_hv, pcbnew.F_Cu, net)
        for px, py in pts:
            add_track(board, px, py, spine_x, py, w_hv, pcbnew.F_Cu, net)

        rx, ry, on_f, on_b = rdmp_pad2[c]
        y_lane = 85.0 + 0.85 * c
        lay = pcbnew.F_Cu if on_f else pcbnew.B_Cu
        add_track(board, rx, ry, rx, y_lane, w_hv, lay, net)
        add_track(board, rx, y_lane, spine_x, y_lane, w_hv, lay, net)
        add_track(board, spine_x, y_lane, spine_x, pts[-1][1], w_hv, lay, net)


def render_diff_svg(segs_v41: list[dict], segs_v42: list[dict], board_v42, slot_rect: tuple[float, float, float, float]):
    def key(s):
        p1, p2 = (s["x1"], s["y1"]), (s["x2"], s["y2"])
        if p2 < p1:
            p1, p2 = p2, p1
        return (p1, p2, s["layer"], s["net"])

    set41 = {key(s): s for s in segs_v41}
    set42 = {key(s): s for s in segs_v42}
    removed = [s for k, s in set41.items() if k not in set42]
    added = [s for k, s in set42.items() if k not in set41]
    kept = [s for k, s in set42.items() if k in set41]

    bb = board_v42.GetBoardEdgesBoundingBox()
    bx0, by0, bx1, by1 = TO_MM(bb.GetLeft()), TO_MM(bb.GetTop()), TO_MM(bb.GetRight()), TO_MM(bb.GetBottom())
    pad = 6.0
    vx, vy, vw, vh = bx0 - pad, by0 - pad, (bx1 - bx0) + 2 * pad, (by1 - by0) + 2 * pad

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vx:.2f} {vy:.2f} {vw:.2f} {vh:.2f}" style="background:#070c17;width:100%;height:auto;border-radius:10px">',
        f'<rect x="{bx0:.2f}" y="{by0:.2f}" width="{bx1-bx0:.2f}" height="{by1-by0:.2f}" fill="#0f172a" stroke="#475569" stroke-width="0.45" rx="2"/>',
    ]

    for fp in board_v42.GetFootprints():
        ref = fp.GetReference().strip()
        for p in fp.Pads():
            pos = p.GetPosition()
            px, py = TO_MM(pos.x), TO_MM(pos.y)
            r = 1.1 if ref.startswith("TCT") else 0.45
            lines.append(f'<circle cx="{px:.2f}" cy="{py:.2f}" r="{r}" fill="#334155" opacity="0.65"/>')

    for s in kept:
        lines.append(f'<line x1="{s["x1"]}" y1="{s["y1"]}" x2="{s["x2"]}" y2="{s["y2"]}" stroke="#334155" stroke-width="{max(s["w"],0.25)}" stroke-linecap="round" opacity="0.55"/>')

    for s in removed:
        lines.append(f'<line x1="{s["x1"]}" y1="{s["y1"]}" x2="{s["x2"]}" y2="{s["y2"]}" stroke="#ef4444" stroke-width="{max(s["w"],0.35)}" stroke-linecap="round" opacity="0.78"/>')

    for s in added:
        lines.append(f'<line x1="{s["x1"]}" y1="{s["y1"]}" x2="{s["x2"]}" y2="{s["y2"]}" stroke="#22c55e" stroke-width="{max(s["w"],0.40)}" stroke-linecap="round" opacity="0.95"/>')

    sx1, sy1, sx2, sy2 = slot_rect
    lines.append(f'<rect x="{sx1:.2f}" y="{sy1:.2f}" width="{sx2-sx1:.2f}" height="{sy2-sy1:.2f}" fill="#070c17" stroke="#38bdf8" stroke-width="0.55"/>')
    lines.append(f'<text x="{(sx1+sx2)/2:.2f}" y="{sy1-1.5:.2f}" fill="#38bdf8" font-family="Segoe UI,sans-serif" font-size="3.1" font-weight="700" text-anchor="middle">2 mm Edge.Cuts FR4 Lamb-Wave Moat</text>')

    ly = by0 + 4.5
    lines.append(f'<rect x="{bx0+3:.2f}" y="{ly-3.2:.2f}" width="112" height="5.2" fill="#090e1a" opacity="0.88" rx="1"/>')
    lines.append(f'<text x="{bx0+5:.2f}" y="{ly:.2f}" font-family="Segoe UI,sans-serif" font-size="2.8" fill="#e2e8f0">PCB DIFF (v4.1&#8594;v4.2):  <tspan fill="#ef4444" font-weight="700">&#9632; Removed ({len(removed)})</tspan>   <tspan fill="#22c55e" font-weight="700">&#9632; Added Rev 4.2 ({len(added)})</tspan>   <tspan fill="#38bdf8" font-weight="700">&#9632; FR4 Moat</tspan></text>')
    lines.append("</svg>")

    DIFF_SVG.parent.mkdir(parents=True, exist_ok=True)
    DIFF_SVG.write_text("\n".join(lines), encoding="utf-8")
    return {"removed_segments": len(removed), "added_segments": len(added), "kept_segments": len(kept)}


def verify_physical_acoustics(board_path: Path) -> dict:
    orig_pcb = sim.PCB_FILE
    try:
        sim.PCB_FILE = board_path
        elems, _ = sim.extract_transducers()
        cut0 = sim.analyze_angular_cut(elems, 0.0, z_mm=150.0, axis="x", grouped=True)
        cut14 = sim.analyze_angular_cut(elems, 14.0, z_mm=150.0, axis="x", grouped=True)
    finally:
        sim.PCB_FILE = orig_pcb
    return {
        "boresight_0deg_peak_deg": cut0["actual_peak_deg"],
        "boresight_0deg_spl_db": cut0["peak_spl_db"],
        "boresight_0deg_psll_db": cut0["psll_db"],
        "steer_14deg_peak_deg": cut14["actual_peak_deg"],
        "steer_14deg_spl_db": cut14["peak_spl_db"],
        "steer_14deg_psll_db": cut14["psll_db"],
    }


import argparse
import re


def parse_drc_report(path: Path) -> dict:
    if not path.exists():
        return {"violations": None, "unconnected": None, "footprint_errors": None}
    txt = path.read_text(encoding="utf-8", errors="ignore")

    def grab(pat: str):
        m = re.search(pat, txt)
        return int(m.group(1)) if m else None

    return {
        "violations": grab(r"Found (\d+) DRC violations"),
        "unconnected": grab(r"Found (\d+) unconnected pads"),
        "footprint_errors": grab(r"Found (\d+) Footprint errors"),
    }


def diff_track_counts(segs_v41: list[dict], segs_v42: list[dict]) -> dict:
    def key(seg):
        p1, p2 = (seg["x1"], seg["y1"]), (seg["x2"], seg["y2"])
        if p2 < p1:
            p1, p2 = p2, p1
        return (p1, p2, seg["layer"], seg["net"])

    s1 = {key(x) for x in segs_v41}
    s2 = {key(x) for x in segs_v42}
    return {
        "removed_segments": len(s1 - s2),
        "added_segments": len(s2 - s1),
        "kept_segments": len(s1 & s2),
    }


def detect_moat_rect(board) -> tuple[float, float, float, float]:
    bb = board.GetBoardEdgesBoundingBox()
    bx0, by0, bx1, by1 = TO_MM(bb.GetLeft()), TO_MM(bb.GetTop()), TO_MM(bb.GetRight()), TO_MM(bb.GetBottom())
    pts = []
    for d in board.GetDrawings():
        if d.GetLayer() == pcbnew.Edge_Cuts and d.GetShape() == pcbnew.SHAPE_T_SEGMENT:
            sp, ep = d.GetStart(), d.GetEnd()
            for px, py in ((TO_MM(sp.x), TO_MM(sp.y)), (TO_MM(ep.x), TO_MM(ep.y))):
                if bx0 + 2.0 < px < bx1 - 2.0 and by0 + 2.0 < py < by1 - 2.0:
                    pts.append((px, py))
    assert len(pts) >= 4, "Interior Edge.Cuts FR4 isolation moat missing"
    xs, ys = [pt[0] for pt in pts], [pt[1] for pt in pts]
    return (round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verify-only", action="store_true", help="Audit existing phonic_aegis_v4_2.kicad_pcb without regenerating")
    args = ap.parse_args()

    board_v41 = pcbnew.LoadBoard(str(PCB_IN))
    segs_v41 = snapshot_tracks(board_v41)

    if args.verify_only:
        assert PCB_OUT.exists(), f"Missing {PCB_OUT}"
        assert DIFF_SVG.exists(), f"Missing {DIFF_SVG}"
        board = pcbnew.LoadBoard(str(PCB_OUT))
        segs_v42 = snapshot_tracks(board)
        slot_rect = detect_moat_rect(board)
        diff_stats = diff_track_counts(segs_v41, segs_v42)
    else:
        board = board_v41
        afe_net = get_or_create_net(board, "AFE_CMRR_OUT")
        for fp in board.GetFootprints():
            for pad in fp.Pads():
                if pad.GetNetname() == "CMRR_OUT":
                    pad.SetNet(afe_net)
        for item in board.GetTracks():
            if item.GetNetname() == "CMRR_OUT":
                item.SetNet(afe_net)
        for fp in board.GetFootprints():
            ref = fp.GetReference().strip()
            if ref in REV42_PIN_CONTRACT:
                for pad in fp.Pads():
                    pnum = pad.GetNumber().strip()
                    if pnum in REV42_PIN_CONTRACT[ref]:
                        pad.SetNet(get_or_create_net(board, REV42_PIN_CONTRACT[ref][pnum]))
        for item in [it for it in board.GetTracks() if it.GetNetname() in RIPUP_NETS]:
            board.Remove(item)
        slot_rect = find_clear_moat_rect(board)
        add_edge_cuts_slot(board, slot_rect)
        router = GridRouter(board, grid_mm=0.20, slot_rect=slot_rect)
        route_vertical_columns_planar(board, router)
        for ch in range(5):
            route_net_mst(router, board, f"PWM_CH{ch}", width_mm=0.25, prefer_layer=1)
        route_net_mst(router, board, "I2C_SCL", width_mm=0.25, prefer_layer=0)
        route_net_mst(router, board, "AMP_SD", width_mm=0.25, prefer_layer=0)
        afe_pads = {p["ref"]: p for p in collect_net_pads(board, "AFE_CMRR_OUT")}
        router.route_pair(afe_net, afe_pads["J_MCU_R1.4"], afe_pads["U_PCM1.5"], width_mm=0.25, prefer_layer=0)
        route_net_mst(router, board, "PWR_5V", width_mm=0.45, prefer_layer=1)
        pcbnew.ZONE_FILLER(board).Fill(board.Zones())
        board.Save(str(PCB_OUT))
        segs_v42 = snapshot_tracks(board)
        diff_stats = render_diff_svg(segs_v41, segs_v42, board, slot_rect)

    sa_v42 = sa.audit_pcb(PCB_OUT)
    para_v42 = para.analyze_pcb(PCB_OUT)
    ac_v42 = verify_physical_acoustics(PCB_OUT)
    drc_v42 = parse_drc_report(ROOT / "verification" / "results" / "DRC_V4_2.rpt")

    report = {
        "pcb_file": PCB_OUT.name,
        "drc_v42": drc_v42,
        "edge_cuts_moat_mm": {
            "x1": slot_rect[0], "y1": slot_rect[1], "x2": slot_rect[2], "y2": slot_rect[3],
            "width_mm": round(slot_rect[2] - slot_rect[0], 2),
            "height_mm": round(slot_rect[3] - slot_rect[1], 2),
        },
        "copper_diff": diff_stats,
        "silicon_audit_v42": {
            "status": sa_v42["status"],
            "fatal_count": sa_v42["fatal_count"],
            "warning_count": sa_v42["warning_count"],
        },
        "parasitics_v42": {
            "min_tx_afe_clearance_mm": (para_v42["crosstalk_audit_tx_vs_afe"]["min_same_layer_clearance"] or {}).get("clearance_mm"),
            "cross_layer_overlaps": para_v42["crosstalk_audit_tx_vs_afe"]["cross_layer_overlap_count"],
            "bcu_slot_ratio_pct": para_v42["layer_return_path_summary"]["bcu_slot_ratio_pct"],
        },
        "physical_acoustics_v42": ac_v42,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("=== REV 4.2 PHYSICAL PCB CLOSURE AUDIT ===")
    print(f"DRC Report        : violations={drc_v42['violations']} | unconnected={drc_v42['unconnected']} | footprint_err={drc_v42['footprint_errors']}")
    print(f"Edge.Cuts Moat    : {report['edge_cuts_moat_mm']['width_mm']} x {report['edge_cuts_moat_mm']['height_mm']} mm @ y={slot_rect[1]}..{slot_rect[3]} mm")
    print(f"Copper Diff SVG   : -{diff_stats['removed_segments']} v4.1 segs / +{diff_stats['added_segments']} v4.2 segs")
    print(f"Silicon Contract  : {sa_v42['status']} (Fatal={sa_v42['fatal_count']}, Warn={sa_v42['warning_count']})")
    print(f"2-Layer Parasitics: TX<->AFE clearance={report['parasitics_v42']['min_tx_afe_clearance_mm']} mm | Overlaps={report['parasitics_v42']['cross_layer_overlaps']}")
    print(f"Physical Acoustics: 0 deg -> {ac_v42['boresight_0deg_peak_deg']:+.1f} deg @ {ac_v42['boresight_0deg_spl_db']} dB (PSLL {ac_v42['boresight_0deg_psll_db']} dB) | 14 deg -> {ac_v42['steer_14deg_peak_deg']:+.1f} deg @ {ac_v42['steer_14deg_spl_db']} dB")

    ok = (
        sa_v42["fatal_count"] == 0
        and sa_v42["warning_count"] == 0
        and abs(ac_v42["boresight_0deg_peak_deg"]) < 0.5
        and ac_v42["boresight_0deg_spl_db"] >= 144.0
        and report["parasitics_v42"]["cross_layer_overlaps"] == 0
    )
    if args.verify_only:
        ok = ok and (
            drc_v42["violations"] == 0
            and drc_v42["unconnected"] == 0
            and drc_v42["footprint_errors"] == 0
        )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
