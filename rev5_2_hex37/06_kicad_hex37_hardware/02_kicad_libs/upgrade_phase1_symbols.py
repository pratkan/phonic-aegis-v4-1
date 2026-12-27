#!/usr/bin/env python3
"""Phase 1B-2 (Fixed): Append discrete symbols (no ; comments, exact pad match) & validate via kicad-cli."""
import re, subprocess
from pathlib import Path

S2 = Path(__file__).resolve().parent
SYM = S2 / "phonic_aegis_hex37.kicad_sym"
PRETTY = S2 / "phonic_aegis_hex37.pretty"
KCLI = "/mnt/c/Program Files/KiCad/9.0/bin/kicad-cli.exe"

def mk_sym(name, ref, val, fp, left_pins, right_pins, w=15.24):
    n = max(len(left_pins), len(right_pins), 2)
    yt = round((n - 1) * 1.27 + 2.54, 2)
    yb = round(-yt, 2)
    hx, px = round(w / 2.0, 2), round(w / 2.0 + 2.54, 2)
    out = [
        f'  (symbol "{name}" (pin_names (offset 1.016)) (exclude_from_sim no) (in_bom yes) (on_board yes)',
        f'    (property "Reference" "{ref}" (at 0 {yt+1.9:.2f} 0) (effects (font (size 1.27 1.27))))',
        f'    (property "Value" "{val}" (at 0 {yb-1.9:.2f} 0) (effects (font (size 1.27 1.27))))',
        f'    (property "Footprint" "PA_HEX37:{fp}" (at 0 {yb-3.8:.2f} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        f'    (property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        f'    (symbol "{name}_0_1" (rectangle (start {-hx} {yt}) (end {hx} {yb}) (stroke (width 0.254) (type default)) (fill (type background))))',
        f'    (symbol "{name}_1_1"',
    ]
    for side, pins, ang, sx in (("L", left_pins, 0, -px), ("R", right_pins, 180, px)):
        for i, (pnum, pname, ptype) in enumerate(pins):
            y = round((len(pins) - 1) * 1.27 - i * 2.54, 2)
            out.append(f'      (pin {ptype} line (at {sx} {y} {ang}) (length 2.54) (name "{pname}" (effects (font (size 1.27 1.27)))) (number "{pnum}" (effects (font (size 1.27 1.27)))))')
    out.append('    )\n  )')
    return "\n".join(out)

DISCRETE = [
    ("CH221K_PD", "U", "CH221K", "SOT_23_6",
     [("1","VDD","power_in"),("4","CC1","bidirectional"),("5","CC2","bidirectional")],
     [("6","CFG","input"),("3","PG","open_collector"),("2","GND","power_in")], 15.24),
    ("TPS54302_BUCK", "U", "TPS54302DDCR", "SOT_23_6",
     [("3","VIN","power_in"),("5","EN","input"),("1","GND","power_in")],
     [("6","BOOT","passive"),("2","SW","power_out"),("4","FB","input")], 15.24),
    ("AMS1117_3V3", "U", "AMS1117-3.3", "SOT_223_3_TabPin2",
     [("3","VIN","power_in"),("1","GND","power_in")],
     [("2","VOUT","power_out")], 15.24),
    ("AP2112K_3V3", "U", "AP2112K-3.3", "SOT_23_5",
     [("1","VIN","power_in"),("3","EN","input"),("2","GND","power_in")],
     [("5","VOUT","power_out"),("4","NC","no_connect")], 15.24),
    ("TPS3808G01_UVLO", "U", "TPS3808G01", "SOT_23_6",
     [("6","VDD","power_in"),("5","SENSE","input"),("3","MR","input")],
     [("1","RESET","open_collector"),("4","CT","passive"),("2","GND","power_in")], 17.78),
    ("SN74LVC1G08_AND", "U", "SN74LVC1G08", "SOT_23_5",
     [("1","A","input"),("2","B","input"),("5","VCC","power_in")],
     [("4","Y","output"),("3","GND","power_in")], 15.24),
    ("SN74LVC1G04_INV", "U", "SN74LVC1G04", "SOT_23_5",
     [("2","A","input"),("5","VCC","power_in"),("1","NC","no_connect")],
     [("4","Y","output"),("3","GND","power_in")], 15.24),
    ("BME680_LGA8", "U", "BME680", "Bosch_LGA8_BME680",
     [("8","VDD","power_in"),("6","VDDIO","power_in"),("2","CSB","input"),("1","GND","power_in")],
     [("3","SDI","bidirectional"),("4","SCK","input"),("5","SDO","input"),("7","GND2","power_in")], 17.78),
    ("USB_C_HRO_16P", "J", "TYPE-C-31-M-12", "USB_C_HRO_16P",
     [("A4","VBUS","power_out"),("A9","VBUS","power_out"),("B4","VBUS","power_out"),("B9","VBUS","power_out"),
      ("A5","CC1","bidirectional"),("B5","CC2","bidirectional"),
      ("A6","DP1","bidirectional"),("B6","DP2","bidirectional"),("A7","DN1","bidirectional"),("B7","DN2","bidirectional")],
     [("A1","GND","power_in"),("A12","GND","power_in"),("B1","GND","power_in"),("B12","GND","power_in"),
      ("A8","SBU1","passive"),("B8","SBU2","passive"),("S1","SHIELD","passive")], 20.32),
    ("D_SCHOTTKY", "D", "SS34", "D_SMA", [("2","A","passive")], [("1","K","passive")], 10.16),
    ("D_TVS", "D", "SMBJ15A", "D_SMB", [("2","A","passive")], [("1","K","passive")], 10.16),
    ("L_PWR", "L", "15uH", "L_6x6_PWR", [("1","1","passive")], [("2","2","passive")], 10.16),
    ("FB_0603", "FB", "BLM18PG121", "R_0603", [("1","1","passive")], [("2","2","passive")], 10.16),
]

def main():
    txt = SYM.read_text(encoding="utf-8")
    # Strip any prior broken Phase 1B section cleanly
    for cut in ("\n\t;; === PHASE_1B_DISCRETE_SYMBOLS ===", '\n  (symbol "CH221K_PD"'):
        if cut in txt:
            txt = txt[:txt.index(cut)] + "\n)\n"
    # Update TC4427 default footprint to SOIC-8 cost-down (-INR 5,692)
    txt = txt.replace("PA_HEX37:TC4427_MSOP8", "PA_HEX37:SOIC_8_TC4427")
    idx = txt.rfind(")")
    blocks = "\n".join(mk_sym(*s) for s in DISCRETE)
    SYM.write_text(txt[:idx] + "\n" + blocks + "\n)\n", encoding="utf-8")

    # 1. Verify every discrete symbol pin exists in its assigned .kicad_mod footprint
    mismatches = []
    for name, _, _, fp, lp, rp, _ in DISCRETE:
        fp_txt = (PRETTY / f"{fp}.kicad_mod").read_text(encoding="utf-8")
        fp_pads = set(re.findall(r'\(pad\s+"([^"]+)"', fp_txt))
        sym_pins = {p[0] for p in lp + rp}
        diff = sym_pins - fp_pads
        if diff:
            mismatches.append(f"{name} -> {fp} missing pads {diff}")
    assert not mismatches, f"PAD_MISMATCH: {mismatches}"

    # 2. Validate library via native kicad-cli SVG export
    out_d = S2 / "_phase1b_svg_check"
    out_d.mkdir(exist_ok=True)
    w_sym = subprocess.check_output(["wslpath", "-w", str(SYM)], text=True).strip()
    w_out = subprocess.check_output(["wslpath", "-w", str(out_d)], text=True).strip()
    subprocess.run([KCLI, "sym", "export", "svg", "-o", w_out, w_sym], check=True)
    svgs = list(out_d.glob("*.svg"))
    print(f"PHASE1B_PASS: {len(svgs)} symbols exported via kicad-cli | 13/13 discrete pin-to-pad maps verified | TC4427 -> SOIC_8_TC4427")

if __name__ == "__main__":
    main()
