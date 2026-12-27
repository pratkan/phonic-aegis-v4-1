#!/usr/bin/env python3
"""Step 3A: Generate Board A (hex37_emitter) 5-sheet KiCad 9.0 schematic (0 ERC, 0 annotation warnings)."""
import csv, json, subprocess
from pathlib import Path
from sch_builder import Sheet, parse_lib, u, write_project

S3 = Path(__file__).resolve().parent
S1 = S3.parent / "01_spec_and_pinout"
KCLI = "/mnt/c/Program Files/KiCad/9.0/bin/kicad-cli.exe"

def main():
    lib = parse_lib()
    contract = list(csv.DictReader((S1 / "hex37_pin_contract.csv").open(encoding="utf-8")))
    mezz_map = {"J_MEZZ_A": {}, "J_MEZZ_B": {}}
    for cname in mezz_map:
        for p in range(1, 51):
            if p <= 5: mezz_map[cname][str(p)] = "+12V_ARRAY"
            elif p in (6, 12, 18, 24, 30, 36, 42, 50): mezz_map[cname][str(p)] = "GND"
    for r in contract:
        if r["mezz_conn"] in mezz_map:
            mezz_map[r["mezz_conn"]][r["mezz_pin"]] = r["net_name"].replace("[", "_").replace("]", "").upper()

    root_u = u()
    root = Sheet("hex37_emitter", root_u, root_u, lib, paper="A3", page="1")
    root.add_sym("Mezz_2x25", "J1", "Mezz_50P_A", 76.20, 127.00, pin_nets=mezz_map["J_MEZZ_A"])
    root.add_sym("Mezz_2x25", "J2", "Mezz_50P_B", 165.10, 127.00, pin_nets=mezz_map["J_MEZZ_B"])

    root.add_sym("C_Bulk", "C100", "470uF_25V_LowESR", 241.30, 50.80, pin_nets={"1": "+12V_ARRAY", "2": "GND"})
    for i in range(10):
        root.add_sym("C_0603", f"C{101+i}", "10uF_25V_X5R", 241.30, 76.20 + i*17.78,
                     fp="PA_HEX37:C_1206", pin_nets={"1": "+12V_ARRAY", "2": "GND"})
    root.add_sym("PWR_FLAG", "#FLG01", "PWR_FLAG", 292.10, 50.80, pin_nets={"1": "+12V_ARRAY"})
    root.add_sym("PWR_FLAG", "#FLG02", "PWR_FLAG", 292.10, 63.50, pin_nets={"1": "GND"})

    banks = [(0, 10), (10, 20), (20, 30), (30, 37)]
    rn_idx = 1
    for b_i, (c0, c1) in enumerate(banks):
        su = u()
        fn = f"hex37_emitter_bank{b_i}.kicad_sch"
        root.add_child_sheet(f"Emitter Bank {b_i} (Ch {c0}-{c1-1})", fn, 304.80, 50.80 + b_i*30.48, su, str(b_i + 2))
        sh = Sheet("hex37_emitter", root_u, su, lib, paper="A2", page=str(b_i + 2))
        for k, ch in enumerate(range(c0, c1)):
            col, row = k // 5, k % 5
            bx, by = 50.80 + col * 241.30, 45.72 + row * 71.12
            pp, pn = f"PWM_P_{ch}", f"PWM_N_{ch}"
            gp, gn = f"GP_{ch}", f"GN_{ch}"
            op, on = f"OUT_P_{ch}", f"OUT_N_{ch}"
            sh.add_sym("R_0603", f"R{2*ch+1}", "100R", bx, by - 10.16, pin_nets={"1": pp, "2": gp})
            sh.add_sym("R_0603", f"R{2*ch+2}", "100R", bx, by + 10.16, pin_nets={"1": pn, "2": gn})
            sh.add_sym("TC4427_BTL", f"U{ch+1}", "TC4427AEOA713", bx + 63.50, by,
                       pin_nets={"2": gp, "4": gn, "6": "+12V_ARRAY", "3": "GND", "7": op, "5": on, "1": "NC", "8": "NC"})
            sh.add_sym("C_0603", f"C{ch+1}", "100nF_25V", bx + 114.30, by - 15.24, pin_nets={"1": "+12V_ARRAY", "2": "GND"})
            sh.add_sym("MA40S4S", f"LS{ch+1}", "MA40S4S", bx + 152.40, by, pin_nets={"1": op, "2": on})
            if k % 2 == 0:
                if ch + 1 < c1:
                    rn_nets = {"1": pp, "8": "GND", "2": pn, "7": "GND",
                               "3": f"PWM_P_{ch+1}", "6": "GND", "4": f"PWM_N_{ch+1}", "5": "GND"}
                else:
                    rn_nets = {"1": pp, "8": "GND", "2": pn, "7": "GND", "3": "GND", "6": "GND", "4": "GND", "5": "GND"}
                sh.add_sym("R_Array_4x10k", f"RN{rn_idx}", "4x10k_YC164", bx + 195.58, by + 15.24, pin_nets=rn_nets)
                rn_idx += 1
        sh.save(S3 / fn)

    root_p = S3 / "hex37_emitter.kicad_sch"
    root.save(root_p)
    write_project(S3 / "hex37_emitter.kicad_pro")

    w_sch = subprocess.check_output(["wslpath", "-w", str(root_p)], text=True).strip()
    w_erc = subprocess.check_output(["wslpath", "-w", str(S3 / "erc_board_a.json")], text=True).strip()
    w_net = subprocess.check_output(["wslpath", "-w", str(S3 / "hex37_emitter.xml")], text=True).strip()
    w_pdf = subprocess.check_output(["wslpath", "-w", str(S3 / "hex37_emitter_schematic.pdf")], text=True).strip()
    subprocess.run([KCLI, "sch", "erc", "--format", "json", "--severity-all", "-o", w_erc, w_sch], check=False)
    r_net = subprocess.run([KCLI, "sch", "export", "netlist", "--format", "kicadxml", "-o", w_net, w_sch], text=True, capture_output=True, check=True)
    subprocess.run([KCLI, "sch", "export", "pdf", "-o", w_pdf, w_sch], check=True)
    rep = json.loads((S3 / "erc_board_a.json").read_text(encoding="utf-8"))
    viols = [v for s in rep.get("sheets", []) for v in s.get("violations", [])]
    print(f"BOARD_A_DONE: erc_violations={len(viols)}, netlist_warn={'YES' if 'Warning' in (r_net.stdout+r_net.stderr) else 'NONE'}")

if __name__ == "__main__":
    main()
