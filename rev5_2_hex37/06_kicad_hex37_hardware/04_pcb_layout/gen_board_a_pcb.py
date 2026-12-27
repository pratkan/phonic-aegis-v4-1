"""Phase 2B: Native pcbnew Board A (hex37_emitter, SOIC-8 TC4427AEOA713 + Mating Mezzanine) & DRC."""
import csv, json, math, subprocess
from pathlib import Path
import pcbnew
from pcbnew_builder import add_circle_zone, add_fp, finish_and_save, init_4layer_circle, load_xml_netlist
from pcb_builder import write_pcb_pro

S4 = Path(__file__).resolve().parent
S1, S2, S3 = S4.parent/"01_spec_and_pinout", S4.parent/"02_kicad_libs/phonic_aegis_hex37.pretty", S4.parent/"03_schematics"
KCLI = r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe"
CX, CY = 100.0, 100.0

def main():
    comps, nets, pad_nets = load_xml_netlist(S3 / "hex37_emitter.xml")
    geom = list(csv.DictReader((S1 / "hex37_geometry.csv").open(encoding="utf-8")))
    pcb_p = S4 / "hex37_emitter.kicad_pcb"
    b, net_objs = init_4layer_circle(pcb_p, nets, CX, CY, 45.0)
    placed = set()

    def put(fp, ref, val, x, y, rot, lyr):
        add_fp(b, S2, fp, ref, val, x, y, rot, lyr, pad_nets, net_objs)
        placed.add(ref)

    for g in geom:
        ch = int(g["ch_id"])
        px, py = CX + float(g["x_mm"]), CY - float(g["y_mm"])
        put("MA40S4S_10mm",  f"LS{ch+1}",   "MA40S4S",       px, py,        0.0, "F.Cu")
        put("SOIC_8_TC4427", f"U{ch+1}",    "TC4427AEOA713", px, py - 3.85, 0.0, "B.Cu")
        put("C_0603",        f"C{ch+1}",    "100nF_25V",     px, py + 0.40, 90.0,"B.Cu")
        put("R_0603",        f"R{2*ch+1}",  "100R",          px + 5.10, py - 5.15, 90.0, "B.Cu")
        put("R_0603",        f"R{2*ch+2}",  "100R",          px + 5.10, py - 1.95, 90.0, "B.Cu")

    put("Mezz_2x25_P1.27mm_Mate", "J1", "Mezz_50P_A", CX, CY - 35.8, 0.0, "B.Cu")
    put("Mezz_2x25_P1.27mm_Mate", "J2", "Mezz_50P_B", CX, CY + 35.8, 0.0, "B.Cu")
    for i, (dx, dy) in enumerate([(-27.9,-27.9),(27.9,-27.9),(-27.9,27.9),(27.9,27.9)], 1):
        put("MountingHole_M2.5", f"H{i}", "M2.5", CX + dx, CY + dy, 0.0, "F.Cu")
    put("C_Elec_8x10.5", "C100", "470uF_25V_LowESR", CX - 33.5, CY + 16.5, 0.0, "B.Cu")
    for i, deg in enumerate(range(18, 360, 36), 101):
        rad = math.radians(deg)
        put("C_1206", f"C{i}", "10uF_25V_X5R", CX + 39.2*math.cos(rad), CY + 39.2*math.sin(rad), 90.0 - deg, "F.Cu")
    rn_xy = [(-11.0+5.5*k, -40.2, 0.0) for k in range(5)] + [(-11.0+5.5*k,  40.2, 0.0) for k in range(5)] + [(-18.0+4.5*k,  30.8, 0.0) for k in range(9)]
    for i, (dx, dy, rot) in enumerate(rn_xy, 1):
        put("R_Array_0603x4_YC164", f"RN{i}", "4x10k_YC164", CX + dx, CY + dy, rot, "B.Cu")

    missing = set(comps.keys()) - placed
    assert not missing, f"Unplaced Board A parts: {missing}"
    add_circle_zone(b, net_objs["GND"], pcbnew.In1_Cu)
    add_circle_zone(b, net_objs["+12V_ARRAY"], pcbnew.In2_Cu)
    finish_and_save(b, pcb_p)
    write_pcb_pro(S4 / "hex37_emitter.kicad_pro")

    drc_p = S4 / "drc_board_a.json"
    subprocess.run([KCLI, "pcb", "drc", "--format", "json", "--severity-all", "-o", str(drc_p), str(pcb_p)], check=False)
    subprocess.run([KCLI, "pcb", "export", "pdf", "--layers", "F.Cu,B.Cu,F.SilkS,B.SilkS,Edge.Cuts", "-o", str(S4/"hex37_emitter_layout.pdf"), str(pcb_p)], check=True)
    rep = json.loads(drc_p.read_text(encoding="utf-8"))
    vs, ua = rep.get("violations", []), rep.get("unconnected_items", [])
    print(f"BOARD_A_NATIVE_OK: fps={len(placed)}, drc_viols={len(vs)}, rats={len(ua)}")
    for v in vs[:10]: print("  DRC_A:", v.get("type"), v.get("description"))

if __name__ == "__main__": main()
