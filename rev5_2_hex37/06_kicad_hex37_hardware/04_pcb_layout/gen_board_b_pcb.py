"""Phase 2B: Native pcbnew Board B (73 Discrete Parts + 4 MH), DRC & 100-Pin Mezzanine Mating Audit."""
import json, math, subprocess
from pathlib import Path
import pcbnew
from pcbnew_builder import add_circle_zone, add_fp, finish_and_save, init_4layer_circle, load_xml_netlist
from pcb_builder import write_pcb_pro

S4 = Path(__file__).resolve().parent
S2, S3 = S4.parent/"02_kicad_libs/phonic_aegis_hex37.pretty", S4.parent/"03_schematics"
KCLI = r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe"
CX, CY = 100.0, 100.0

LAYOUT = {
    "J1":(0.0,-35.8,0,"F.Cu"),"J2":(0.0,35.8,0,"F.Cu"),"U2":(0.0,-14.0,0,"B.Cu"),
    "J3":(-12.0,25.5,0,"B.Cu"),"J4":(-14.0,-25.5,0,"B.Cu"),"J5":(14.0,-25.5,0,"B.Cu"),"J6":(14.0,25.5,0,"B.Cu"),
    "U3":(0.0,-3.5,0,"F.Cu"),"U4":(0.0,15.0,0,"F.Cu"),"C16":(0.0,20.0,0,"F.Cu"),"R8":(4.5,14.0,0,"F.Cu"),"R9":(4.5,16.5,0,"F.Cu"),
    "R2":(-12.5,-11.5,0,"F.Cu"),"R3":(-12.5,-9.0,0,"F.Cu"),"R4":(-12.5,-6.5,0,"F.Cu"),"R5":(-12.5,-4.0,0,"F.Cu"),
    "R6":(-12.5,-1.5,0,"F.Cu"),"C4":(-12.5,1.0,0,"F.Cu"),"R7":(-12.5,3.5,0,"F.Cu"),"C17":(-12.5,6.0,0,"F.Cu"),
    "D1":(-21.5,-16.0,0,"F.Cu"),"D2":(-21.5,-10.0,0,"F.Cu"),"D3":(-33.5,-4.5,0,"F.Cu"),"U9":(-24.5,-3.5,0,"F.Cu"),
    "L1":(-33.5,4.0,0,"F.Cu"),"U10":(-23.0,4.5,0,"F.Cu"),"C11":(-33.5,11.5,0,"F.Cu"),"C1":(-33.5,14.5,0,"F.Cu"),
    "C14":(-33.5,17.5,0,"F.Cu"),"C2":(-26.5,11.5,0,"F.Cu"),"C12":(-26.5,14.0,0,"F.Cu"),"C13":(-26.5,16.5,0,"F.Cu"),
    "R23":(-21.5,11.5,0,"F.Cu"),"R24":(-21.5,14.0,0,"F.Cu"),"R25":(-21.5,16.5,0,"F.Cu"),
    "U1":(-23.5,21.5,0,"F.Cu"),"R21":(-29.5,21.0,0,"F.Cu"),"C10":(-29.5,23.5,0,"F.Cu"),"R22":(-21.0,26.0,0,"F.Cu"),
    "U5":(-5.5,-21.0,0,"F.Cu"),"U12":(0.0,-21.0,0,"F.Cu"),"U13":(5.5,-21.0,0,"F.Cu"),
    "R26":(-6.0,-26.0,0,"F.Cu"),"R27":(-2.0,-26.0,0,"F.Cu"),"R28":(2.0,-26.0,0,"F.Cu"),"R10":(6.0,-26.0,0,"F.Cu"),
    "C18":(-6.0,-29.0,0,"F.Cu"),"R12":(-2.0,-29.0,0,"F.Cu"),"R11":(2.0,-29.0,0,"F.Cu"),"C5":(6.0,-29.0,0,"F.Cu"),
    "U6":(18.0,-14.0,0,"F.Cu"),"U7":(18.0,0.0,0,"F.Cu"),"U8":(18.0,16.0,0,"F.Cu"),
    "C19":(12.5,-14.0,90,"F.Cu"),"C20":(12.5,0.0,90,"F.Cu"),"C21":(12.5,16.0,90,"F.Cu"),"R1":(12.5,21.0,0,"F.Cu"),
    "FB1":(33.5,-5.0,0,"F.Cu"),"C15":(33.5,-2.5,0,"F.Cu"),"U11":(33.5,2.5,0,"F.Cu"),"C3":(33.5,7.5,0,"F.Cu"),
    "R13":(25.5,-17.0,0,"F.Cu"),"R14":(25.5,-14.5,0,"F.Cu"),"R15":(25.5,-11.5,0,"F.Cu"),"R16":(25.5,-9.0,0,"F.Cu"),
    "R17":(25.5,-6.5,0,"F.Cu"),"R18":(25.5,-4.0,0,"F.Cu"),"R19":(25.5,1.0,0,"F.Cu"),"R20":(25.5,3.5,0,"F.Cu"),
    "C6":(25.5,6.0,0,"F.Cu"),"C7":(25.5,8.5,0,"F.Cu"),"C8":(25.5,11.5,0,"F.Cu"),"C9":(25.5,14.0,0,"F.Cu"),
}

def main():
    comps, nets, pad_nets = load_xml_netlist(S3 / "hex37_carrier.xml")
    missing = set(comps.keys()) - set(LAYOUT.keys())
    assert not missing, f"Unplaced Board B parts: {missing}"
    pcb_p = S4 / "hex37_carrier.kicad_pcb"
    b, net_objs = init_4layer_circle(pcb_p, nets, CX, CY, 45.0)
    for ref, (dx, dy, rot, lyr) in LAYOUT.items():
        add_fp(b, S2, comps[ref][1], ref, comps[ref][0], CX+dx, CY+dy, float(rot), lyr, pad_nets, net_objs)
    for i, (dx, dy) in enumerate([(-27.9,-27.9),(27.9,-27.9),(-27.9,27.9),(27.9,27.9)], 1):
        add_fp(b, S2, "MountingHole_M2.5", f"H{i}", "M2.5", CX+dx, CY+dy, 0.0, "F.Cu", {}, net_objs)
    add_circle_zone(b, net_objs["GND"], pcbnew.In1_Cu)
    add_circle_zone(b, net_objs["+3V3_DIG"], pcbnew.In2_Cu)
    finish_and_save(b, pcb_p)
    write_pcb_pro(S4 / "hex37_carrier.kicad_pro")

    drc_p = S4 / "drc_board_b.json"
    subprocess.run([KCLI, "pcb", "drc", "--format", "json", "--severity-all", "-o", str(drc_p), str(pcb_p)], check=False)
    subprocess.run([KCLI, "pcb", "export", "pdf", "--layers", "F.Cu,B.Cu,F.SilkS,B.SilkS,Edge.Cuts", "-o", str(S4/"hex37_carrier_layout.pdf"), str(pcb_p)], check=True)

    # 100-pin Board A <-> Board B Mezzanine Mating Audit
    ba = pcbnew.LoadBoard(str(S4 / "hex37_emitter.kicad_pcb"))
    max_mate_err, net_mismatches = 0.0, 0
    for ref in ("J1", "J2"):
        pa = {p.GetNumber(): (pcbnew.ToMM(p.GetPosition().x), pcbnew.ToMM(p.GetPosition().y), p.GetNetname()) for p in ba.FindFootprintByReference(ref).Pads()}
        pb = {p.GetNumber(): (pcbnew.ToMM(p.GetPosition().x), pcbnew.ToMM(p.GetPosition().y), p.GetNetname()) for p in b.FindFootprintByReference(ref).Pads()}
        for k in pa:
            max_mate_err = max(max_mate_err, math.hypot(pa[k][0]-pb[k][0], pa[k][1]-pb[k][1]))
            if pa[k][2] != pb[k][2]: net_mismatches += 1

    ra, rb = json.loads((S4/"drc_board_a.json").read_text()), json.loads(drc_p.read_text())
    va, ua = ra.get("violations", []), ra.get("unconnected_items", [])
    vb, ub = rb.get("violations", []), rb.get("unconnected_items", [])
    audit = (f"# Gate 4 Audit (Phase 2B Native pcbnew — 100% Discrete)\n"
             f"- Board A (221 fp, SOIC-8 TC4427): {len(va)} DRC viols, {len(ua)} pre-route rats\n"
             f"- Board B (77 fp, 73 discrete + 4 MH): {len(vb)} DRC viols, {len(ub)} pre-route rats\n"
             f"- Mezzanine 100-Pin Mating (J1/J2): max_err={max_mate_err:.4f} mm, net_mismatches={net_mismatches}\n"
             f"- Verdict: {'PASS' if (not va and not vb and max_mate_err < 0.001 and net_mismatches == 0) else 'CHECK'}\n")
    (S4 / "GATE4_AUDIT.md").write_text(audit, encoding="utf-8")
    print(audit)
    for v in vb[:10]: print("  DRC_B:", v.get("type"), v.get("description"))

if __name__ == "__main__": main()
