import heapq
import math
import pcbnew

board = pcbnew.GetBoard()
STEP = pcbnew.FromMM(0.25)
TRACK_W = pcbnew.FromMM(0.35)
VIA_W = pcbnew.FromMM(0.80)
VIA_DRILL = pcbnew.FromMM(0.40)
CLR = pcbnew.FromMM(0.28)
LAYERS = [pcbnew.F_Cu, pcbnew.B_Cu]


def tr_key(tr):
    s, e = tr.GetStart(), tr.GetEnd()
    return (s.x, s.y, e.x, e.y, tr.GetLayer(), tr.GetNetCode())


# 1. Remove colliding stub segments previously attached to R_DMP1..8 Pad 2
rdmp_pads = {}
for i in range(1, 9):
    fp = board.FindFootprintByReference(f"R_DMP{i}")
    if fp:
        rdmp_pads[i] = fp.FindPadByNumber("2")

to_remove = {}
for i, pad in rdmp_pads.items():
    nc = pad.GetNetCode()
    p0 = pad.GetPosition()
    seeds = []
    for tr in board.GetTracks():
        if tr.GetNetCode() != nc or isinstance(tr, pcbnew.PCB_VIA):
            continue
        s, e = tr.GetStart(), tr.GetEnd()
        if math.hypot(s.x - p0.x, s.y - p0.y) < 5000 or math.hypot(e.x - p0.x, e.y - p0.y) < 5000:
            to_remove[tr_key(tr)] = tr
            seeds.append(e if math.hypot(s.x - p0.x, s.y - p0.y) < 5000 else s)

    for pt in seeds:
        has_pad = any(
            math.hypot(op.GetPosition().x - pt.x, op.GetPosition().y - pt.y) < 5000
            for fp in board.GetFootprints()
            for op in fp.Pads()
            if op.GetNetCode() == nc
        )
        if not has_pad:
            for tr in board.GetTracks():
                k = tr_key(tr)
                if k in to_remove or tr.GetNetCode() != nc or isinstance(tr, pcbnew.PCB_VIA):
                    continue
                s, e = tr.GetStart(), tr.GetEnd()
                if math.hypot(s.x - pt.x, s.y - pt.y) < 5000 or math.hypot(e.x - pt.x, e.y - pt.y) < 5000:
                    to_remove[k] = tr

for tr in to_remove.values():
    board.Remove(tr)
print(f"[CLEAN] Removed {len(to_remove)} colliding stub segments")

# 2. Build 2-layer obstacle grid covering board bounds
bbox = board.GetBoardEdgesBoundingBox()
if bbox.GetWidth() == 0:
    bbox = board.ComputeBoundingBox(True)
X0 = bbox.GetX() - pcbnew.FromMM(2.0)
Y0 = bbox.GetY() - pcbnew.FromMM(2.0)
NX = int((bbox.GetWidth() + pcbnew.FromMM(4.0)) // STEP) + 2
NY = int((bbox.GetHeight() + pcbnew.FromMM(4.0)) // STEP) + 2


def to_g(x, y):
    return (
        max(0, min(NX - 1, int(round((x - X0) / STEP)))),
        max(0, min(NY - 1, int(round((y - Y0) / STEP)))),
    )


def to_w(gx, gy):
    return int(X0 + gx * STEP), int(Y0 + gy * STEP)


def mark_disk(grid, cx, cy, r):
    gx0, gy0 = to_g(cx - r, cy - r)
    gx1, gy1 = to_g(cx + r, cy + r)
    r2 = r * r
    for gx in range(gx0, gx1 + 1):
        wx = X0 + gx * STEP
        dx2 = (wx - cx) ** 2
        for gy in range(gy0, gy1 + 1):
            wy = Y0 + gy * STEP
            if dx2 + (wy - cy) ** 2 <= r2:
                grid[gx][gy] = True


def mark_seg(grid, ax, ay, bx, by, r):
    dist = math.hypot(bx - ax, by - ay)
    steps = max(1, int(dist // (STEP * 0.5)) + 1)
    for k in range(steps + 1):
        t = k / steps
        mark_disk(grid, ax + t * (bx - ax), ay + t * (by - ay), r)


def build_obstacles(target_nc):
    obs = [[[False] * NY for _ in range(NX)] for _ in range(2)]
    keepout = max(TRACK_W // 2, VIA_W // 2) + CLR
    for fp in board.GetFootprints():
        for op in fp.Pads():
            if op.GetNetCode() == target_nc:
                continue
            sz = op.GetSize()
            pr = int(math.hypot(sz.x, sz.y) * 0.5) + keepout
            pos = op.GetPosition()
            for li, lyr in enumerate(LAYERS):
                if op.IsOnLayer(lyr):
                    mark_disk(obs[li], pos.x, pos.y, pr)
    for tr in board.GetTracks():
        if tr.GetNetCode() == target_nc:
            continue
        if isinstance(tr, pcbnew.PCB_VIA):
            pos = tr.GetPosition()
            vr = tr.GetWidth() // 2 + keepout
            for li in range(2):
                mark_disk(obs[li], pos.x, pos.y, vr)
        else:
            s, e = tr.GetStart(), tr.GetEnd()
            tr_r = tr.GetWidth() // 2 + keepout
            for li, lyr in enumerate(LAYERS):
                if tr.GetLayer() == lyr:
                    mark_seg(obs[li], s.x, s.y, e.x, e.y, tr_r)
    return obs


# 3. Route each R_DMP1..8 Pad 2 via 2-layer A* (F.Cu + B.Cu with vias)
DIRS = [(-1, 0, 10), (1, 0, 10), (0, -1, 10), (0, 1, 10), (-1, -1, 14), (-1, 1, 14), (1, -1, 14), (1, 1, 14)]

for i in sorted(rdmp_pads):
    pad = rdmp_pads[i]
    nc = pad.GetNetCode()
    net_name = pad.GetNetname()
    p0 = pad.GetPosition()
    start_li = 0 if pad.IsOnLayer(pcbnew.F_Cu) else 1
    obs = build_obstacles(nc)

    targets_w = []
    for fp in board.GetFootprints():
        for op in fp.Pads():
            if op.GetNetCode() == nc and not (fp.GetReference() == f"R_DMP{i}" and op.GetNumber() == "2"):
                pos = op.GetPosition()
                for li, lyr in enumerate(LAYERS):
                    if op.IsOnLayer(lyr):
                        targets_w.append((li, pos.x, pos.y))
    for tr in board.GetTracks():
        if tr.GetNetCode() != nc or isinstance(tr, pcbnew.PCB_VIA):
            continue
        for li, lyr in enumerate(LAYERS):
            if tr.GetLayer() == lyr:
                s, e = tr.GetStart(), tr.GetEnd()
                targets_w.append((li, s.x, s.y))
                targets_w.append((li, e.x, e.y))
                targets_w.append((li, (s.x + e.x) // 2, (s.y + e.y) // 2))

    goal_map = {}
    for li, tx, ty in targets_w:
        gx, gy = to_g(tx, ty)
        if not obs[li][gx][gy]:
            goal_map[(li, gx, gy)] = (tx, ty)

    sgx, sgy = to_g(p0.x, p0.y)
    for dx in range(-2, 3):
        for dy in range(-2, 3):
            if 0 <= sgx + dx < NX and 0 <= sgy + dy < NY:
                obs[start_li][sgx + dx][sgy + dy] = False

    if not goal_map:
        print(f"[WARN] No unblocked goal cells for R_DMP{i} ({net_name})")
        continue

    pq = [(0, 0, start_li, sgx, sgy)]
    dist = {(start_li, sgx, sgy): 0}
    parent = {}
    found = None

    while pq:
        f, g, li, gx, gy = heapq.heappop(pq)
        if (li, gx, gy) in goal_map:
            found = (li, gx, gy)
            break
        if g > dist.get((li, gx, gy), 10**12):
            continue
        for dx, dy, step_c in DIRS:
            nx, ny = gx + dx, gy + dy
            if 0 <= nx < NX and 0 <= ny < NY and not obs[li][nx][ny]:
                ng = g + step_c
                st = (li, nx, ny)
                if ng < dist.get(st, 10**12):
                    dist[st] = ng
                    parent[st] = (li, gx, gy)
                    heapq.heappush(pq, (ng, ng, li, nx, ny))
        oli = 1 - li
        if not obs[oli][gx][gy] and not obs[li][gx][gy]:
            ng = g + 60
            st = (oli, gx, gy)
            if ng < dist.get(st, 10**12):
                dist[st] = ng
                parent[st] = (li, gx, gy)
                heapq.heappush(pq, (ng, ng, oli, gx, gy))

    if not found:
        print(f"[FAIL] No collision-free path found for R_DMP{i} ({net_name})")
        continue

    path = [found]
    while path[-1] in parent:
        path.append(parent[path[-1]])
    path.reverse()

    pts = [(start_li, p0.x, p0.y)]
    for li, gx, gy in path:
        wx, wy = to_w(gx, gy)
        pts.append((li, wx, wy))
    tx, ty = goal_map[found]
    pts.append((found[0], tx, ty))

    merged = [pts[0]]
    for pt in pts[1:]:
        if len(merged) >= 2 and merged[-1][0] == merged[-2][0] == pt[0]:
            ax, ay = merged[-2][1], merged[-2][2]
            bx, by = merged[-1][1], merged[-1][2]
            cx, cy = pt[1], pt[2]
            if (bx - ax) * (cy - by) == (by - ay) * (cx - bx):
                merged[-1] = pt
                continue
        merged.append(pt)

    vias_added = 0
    for (l1, x1, y1), (l2, x2, y2) in zip(merged, merged[1:]):
        if l1 != l2:
            via = pcbnew.PCB_VIA(board)
            via.SetPosition(pcbnew.VECTOR2I(int(x1), int(y1)))
            via.SetWidth(VIA_W)
            via.SetDrill(VIA_DRILL)
            via.SetNetCode(nc)
            board.Add(via)
            vias_added += 1
        elif x1 != x2 or y1 != y2:
            tr = pcbnew.PCB_TRACK(board)
            tr.SetStart(pcbnew.VECTOR2I(int(x1), int(y1)))
            tr.SetEnd(pcbnew.VECTOR2I(int(x2), int(y2)))
            tr.SetWidth(TRACK_W)
            tr.SetLayer(LAYERS[l1])
            tr.SetNetCode(nc)
            board.Add(tr)

    print(f"[OK  ] Routed R_DMP{i} Pad 2 -> {net_name} ({vias_added} vias)")

pcbnew.ZONE_FILLER(board).Fill(board.Zones())
pcbnew.Refresh()
print("[DONE] Press Ctrl+S to save phonic_aegis_v4_1.kicad_pcb")