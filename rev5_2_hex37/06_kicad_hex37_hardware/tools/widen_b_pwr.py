import json, math, pcbnew, subprocess, sys

src, dst, drc_out = sys.argv[1], sys.argv[2], sys.argv[3]
KCLI = r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe"
NETS = {"+12V_ARRAY", "+5V_DIG"}
STEPS = [1.00, 0.80, 0.60, 0.50, 0.40, 0.30]

b = pcbnew.LoadBoard(src)
idx = {}
for t in b.GetTracks():
    if t.GetClass() == "PCB_TRACK" and t.GetNetname() in NETS:
        idx[t.m_Uuid.AsString()] = 0
        t.SetWidth(pcbnew.FromMM(STEPS[0]))

for rnd in range(12):
    pcbnew.SaveBoard(dst, b)
    b2 = pcbnew.LoadBoard(dst)
    pcbnew.ZONE_FILLER(b2).Fill(b2.Zones())
    pcbnew.SaveBoard(dst, b2)
    subprocess.run([KCLI, "pcb", "drc", "--format", "json", "--severity-all",
                    "--all-track-errors", "-o", drc_out, dst],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    r = json.load(open(drc_out, encoding="utf-8"))
    vs, uc = r["violations"], r["unconnected_items"]
    bad = {it["uuid"] for v in vs for it in v.get("items", []) if it.get("uuid") in idx}
    if not bad and (vs or uc):
        for t in b.GetTracks():
            u = t.m_Uuid.AsString()
            if u in idx and b.GetLayerName(t.GetLayer()) == "In2.Cu" and idx[u] < len(STEPS) - 1:
                bad.add(u)
    print(f"RND {rnd}: viols={len(vs)} unconn={len(uc)} stepdown={len(bad)}", flush=True)
    if not vs and not uc:
        break
    if not bad:
        break
    for t in b.GetTracks():
        u = t.m_Uuid.AsString()
        if u in bad and idx[u] < len(STEPS) - 1:
            idx[u] += 1
            t.SetWidth(pcbnew.FromMM(STEPS[idx[u]]))

for net in sorted(NETS):
    hist = {}
    for t in b.GetTracks():
        if t.GetClass() == "PCB_TRACK" and t.GetNetname() == net:
            k = (b.GetLayerName(t.GetLayer()), round(pcbnew.ToMM(t.GetWidth()), 2))
            ln = math.hypot(pcbnew.ToMM(t.GetEnd().x - t.GetStart().x),
                            pcbnew.ToMM(t.GetEnd().y - t.GetStart().y))
            hist[k] = round(hist.get(k, 0.0) + ln, 1)
    print(f"FINAL {net} (mm by layer,width):", sorted(hist.items()))
