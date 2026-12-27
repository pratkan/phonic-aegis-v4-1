import math, pcbnew, sys

src, dst = sys.argv[1], sys.argv[2]
b = pcbnew.LoadBoard(src)
w_min, w_fix = pcbnew.FromMM(0.127), pcbnew.FromMM(0.128)

def move_vtx(net, lyr, ox, oy, nx, ny):
    np = pcbnew.VECTOR2I(pcbnew.FromMM(nx), pcbnew.FromMM(ny))
    for t in b.GetTracks():
        if t.GetNetname() != net: continue
        if isinstance(t, pcbnew.PCB_VIA):
            p = t.GetPosition()
            if math.hypot(pcbnew.ToMM(p.x)-ox, pcbnew.ToMM(p.y)-oy) < 0.005:
                t.SetPosition(np)
        elif t.GetClass() == "PCB_TRACK" and (lyr == "VIA" or b.GetLayerName(t.GetLayer()) == lyr):
            for g, s in ((t.GetStart, t.SetStart), (t.GetEnd, t.SetEnd)):
                p = g()
                if math.hypot(pcbnew.ToMM(p.x)-ox, pcbnew.ToMM(p.y)-oy) < 0.005:
                    s(np)

for t in b.GetTracks():
    if t.GetClass() != "PCB_TRACK": continue
    if t.GetWidth() < w_min:
        t.SetWidth(w_fix)
    elif t.GetNetname() == "PWM_P_12" and b.GetLayerName(t.GetLayer()) == "F.Cu":
        if any(math.hypot(pcbnew.ToMM(p.x)-87.5115, pcbnew.ToMM(p.y)-142.8499) < 0.005
               for p in (t.GetStart(), t.GetEnd())):
            t.SetWidth(w_fix)

for net, lyr, ox, oy, r_tgt in [
    ("PWM_N_12", "VIA",  80.2916, 139.8469, 44.425),
    ("PWM_N_14", "B.Cu", 137.8447, 123.6528, 44.595),
]:
    dx, dy = ox - 100.0, oy - 100.0
    sc = r_tgt / math.hypot(dx, dy)
    move_vtx(net, lyr, ox, oy, 100.0 + dx * sc, 100.0 + dy * sc)

p35_pads = [(pcbnew.ToMM(p.GetPosition().x), pcbnew.ToMM(p.GetPosition().y))
            for fp in b.GetFootprints() for p in fp.Pads() if p.GetNetname() == "PWM_P_35"]
for ox, oy in ((112.1262, 135.4125), (112.4059, 135.6922)):
    if all(math.hypot(ox-ax, oy-ay) > 0.05 for ax, ay in p35_pads):
        move_vtx("PWM_P_35", "B.Cu", ox, oy, ox - 0.0055, oy + 0.0140)

pcbnew.SaveBoard(dst, b)
b2 = pcbnew.LoadBoard(dst)
pcbnew.ZONE_FILLER(b2).Fill(b2.Zones())
pcbnew.SaveBoard(dst, b2)
print("FIX_A_DONE")
