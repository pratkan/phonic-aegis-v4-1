#!/usr/bin/env python3
"""Step 2A: Swap onboard LED L2 to dbg_hb_led + emit self-contained KiCad 9.0 footprints."""
import csv, math
from pathlib import Path

S2 = Path(__file__).resolve().parent
S1 = S2.parent / "01_spec_and_pinout"
PRETTY = S2 / "phonic_aegis_hex37.pretty"
PRETTY.mkdir(exist_ok=True)

def patch_l2_and_audit_flash():
    rows = list(csv.DictReader((S1 / "hex37_pin_contract.csv").open(encoding="utf-8")))
    flash_balls = {"R2", "V2", "W2", "U3"}
    used_flash = [r["fpga_ball"] for r in rows if r["fpga_ball"] in flash_balls]
    assert not used_flash, f"Flash pin collision: {used_flash}"
    i_cs = next(i for i, r in enumerate(rows) if r["net_name"] == "spi_cs_n")
    i_hb = next(i for i, r in enumerate(rows) if r["net_name"] == "dbg_hb_led")
    if rows[i_cs]["fpga_ball"] == "L2":
        for k in ("som_pin", "fpga_ball"):
            rows[i_cs][k], rows[i_hb][k] = rows[i_hb][k], rows[i_cs][k]
        with (S1 / "hex37_pin_contract.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
        lpf = ["# Phonic Aegis v5.2 Hex-37 LPF (L2 assigned to dbg_hb_led)", 'FREQUENCY PORT "clk_25m_in" 25.000000 MHz;', ""]
        for r in rows:
            lpf.append(f'LOCATE COMP "{r["net_name"]}" SITE "{r["fpga_ball"]}";')
            lpf.append(f'IOBUF  PORT "{r["net_name"]}" {r["lpf_attr"]};')
        (S1 / "phonic_aegis_hex37_i9.lpf").write_text("\n".join(lpf) + "\n", encoding="utf-8")
        print(f"SWAPPED L2 -> dbg_hb_led; spi_cs_n now on {rows[i_cs]['som_pin']} ({rows[i_cs]['fpga_ball']})")

def fp_wrap(name, body, desc=""):
    return (f'(footprint "{name}"\n  (version 20241229)\n  (generator "pa_hex37")\n  (layer "F.Cu")\n'
            f'  (descr "{desc}")\n  (property "Reference" "REF**" (at 0 -3 0) (layer "F.SilkS") (effects (font (size 0.8 0.8) (thickness 0.12))))\n'
            f'  (property "Value" "{name}" (at 0 3 0) (layer "F.Fab") (effects (font (size 0.8 0.8) (thickness 0.12))))\n'
            f'{body})\n')

def rect_lines(x1, y1, x2, y2, layer, w=0.12):
    return (f'  (fp_rect (start {x1:.3f} {y1:.3f}) (end {x2:.3f} {y2:.3f}) '
            f'(stroke (width {w}) (type solid)) (fill none) (layer "{layer}"))\n')

def gen_all():
    # 1. MA40S4S (10.0mm dia, 5.0mm pitch, 0.9mm drill, 10.1mm courtyard fits 10.2mm hex cell)
    b = (f'  (fp_circle (center 0 0) (end 5.00 0) (stroke (width 0.15) (type solid)) (fill none) (layer "F.SilkS"))\n'
         f'  (fp_circle (center 0 0) (end 5.05 0) (stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd"))\n'
         f'  (fp_circle (center -3.6 0) (end -3.3 0) (stroke (width 0.2) (type solid)) (fill solid) (layer "F.SilkS"))\n'
         f'  (pad "1" thru_hole rect (at -2.5 0) (size 1.65 1.65) (drill 0.90) (layers "*.Cu" "*.Mask"))\n'
         f'  (pad "2" thru_hole circle (at 2.5 0) (size 1.65 1.65) (drill 0.90) (layers "*.Cu" "*.Mask"))\n')
    (PRETTY / "MA40S4S_10mm.kicad_mod").write_text(fp_wrap("MA40S4S_10mm", b, "Murata MA40S4S 10mm 40kHz"), encoding="utf-8")

    # 2. TC4427_MSOP8 (3.0x3.0mm body, 0.65mm pitch, 5.2x3.4mm courtyard -> fits under 10.2mm hex cell)
    b = rect_lines(-1.5, -1.5, 1.5, 1.5, "F.SilkS") + rect_lines(-2.85, -1.75, 2.85, 1.75, "F.CrtYd", 0.05)
    b += '  (fp_circle (center -2.2 -1.4) (end -2.0 -1.4) (stroke (width 0.15) (type solid)) (fill solid) (layer "F.SilkS"))\n'
    for i in range(4):
        y = -0.975 + i * 0.65
        b += f'  (pad "{i+1}" smd roundrect (at -2.15 {y:.3f}) (size 1.15 0.40) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25))\n'
        b += f'  (pad "{8-i}" smd roundrect (at 2.15 {y:.3f}) (size 1.15 0.40) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25))\n'
    (PRETTY / "TC4427_MSOP8.kicad_mod").write_text(fp_wrap("TC4427_MSOP8", b, "Microchip TC4427AEMOA MSOP-8"), encoding="utf-8")

    # 3. R_Array_0603x4_YC164 (3.2x1.6mm, 0.8mm pitch, 8 pads = 4x 10k pull-downs)
    b = rect_lines(-1.6, -0.8, 1.6, 0.8, "F.SilkS") + rect_lines(-1.85, -1.30, 1.85, 1.30, "F.CrtYd", 0.05)
    for i in range(4):
        x = -1.2 + i * 0.8
        b += f'  (pad "{i+1}" smd rect (at {x:.2f} 0.80) (size 0.45 0.70) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
        b += f'  (pad "{8-i}" smd rect (at {x:.2f} -0.80) (size 0.45 0.70) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
    (PRETTY / "R_Array_0603x4_YC164.kicad_mod").write_text(fp_wrap("R_Array_0603x4_YC164", b, "4x10k 0603 Resistor Array"), encoding="utf-8")

    # 4. Mezz_2x25_P1.27mm (50-pin 1.27mm dual-row mezzanine header)
    b = rect_lines(-16.2, -2.0, 16.2, 2.0, "F.SilkS") + rect_lines(-16.5, -2.6, 16.5, 2.6, "F.CrtYd", 0.05)
    for col in range(25):
        x = -15.24 + col * 1.27
        b += f'  (pad "{2*col+1}" smd rect (at {x:.3f} -1.35) (size 0.74 1.80) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
        b += f'  (pad "{2*col+2}" smd rect (at {x:.3f} 1.35) (size 0.74 1.80) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
    (PRETTY / "Mezz_2x25_P1.27mm.kicad_mod").write_text(fp_wrap("Mezz_2x25_P1.27mm", b, "50-pin 1.27mm Mezzanine"), encoding="utf-8")

    # 5. SODIMM_200_Colorlight_i9 (200-pin DDR2 0.60mm pitch + 67.6x35.5mm module outline)
    b = rect_lines(-33.8, -4.0, 33.8, 31.5, "F.Fab") + rect_lines(-34.2, -4.5, 34.2, 32.0, "F.CrtYd", 0.05)
    b += '  (pad "" np_thru_hole circle (at -31.8 0.0) (size 1.6 1.6) (drill 1.6) (layers "*.Cu" "*.Mask"))\n'
    b += '  (pad "" np_thru_hole circle (at 31.8 0.0) (size 1.6 1.6) (drill 1.6) (layers "*.Cu" "*.Mask"))\n'
    for pair in range(100):
        # DDR2 key notch after pair 19 (pins 39/40 -> 1.8mm gap)
        x = -30.6 + pair * 0.60 + (1.80 if pair >= 20 else 0.0)
        b += f'  (pad "{2*pair+1}" smd rect (at {x:.3f} -2.10) (size 0.35 1.75) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
        b += f'  (pad "{2*pair+2}" smd rect (at {x:.3f} 2.10) (size 0.35 1.75) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
    (PRETTY / "SODIMM_200_Colorlight_i9.kicad_mod").write_text(fp_wrap("SODIMM_200_Colorlight_i9", b, "Colorlight i9 v7.2 DDR2 SODIMM-200"), encoding="utf-8")

    # 6. Standard passives & Board B ICs (self-contained)
    for name, px, sx, sy, cx, cy in [
        ("C_0603", 0.78, 0.85, 0.95, 1.45, 0.75), ("R_0603", 0.78, 0.85, 0.95, 1.45, 0.75),
        ("C_1206", 1.50, 1.15, 1.75, 2.30, 1.15), ("D_SMA", 2.00, 1.60, 1.70, 3.00, 1.35),
        ("C_Elec_8x10.5", 3.10, 2.80, 1.40, 4.40, 4.40),
    ]:
        b = (rect_lines(-cx, -cy, cx, cy, "F.CrtYd", 0.05) +
             f'  (pad "1" smd rect (at {-px:.2f} 0) (size {sx:.2f} {sy:.2f}) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
             f'  (pad "2" smd rect (at {px:.2f} 0) (size {sx:.2f} {sy:.2f}) (layers "F.Cu" "F.Paste" "F.Mask"))\n')
        (PRETTY / f"{name}.kicad_mod").write_text(fp_wrap(name, b, name), encoding="utf-8")

    # SOIC-8 (OPA2172 / Logic), TSSOP-14 (PCM1808), QFN/LGA-8 (BME680), JST-GH-4P, ESP32-S3-WROOM-1, M2.5 Hole
    for name, npins, pitch, span, pw, ph in [
        ("SOIC_8", 8, 1.27, 5.4, 1.55, 0.60), ("TSSOP_14", 14, 0.65, 5.8, 1.35, 0.42),
    ]:
        half = npins // 2
        b = rect_lines(-span/2-0.8, -(half*pitch)/2-0.5, span/2+0.8, (half*pitch)/2+0.5, "F.CrtYd", 0.05)
        for i in range(half):
            y = (i - (half - 1) / 2.0) * pitch
            b += f'  (pad "{i+1}" smd rect (at {-span/2:.2f} {y:.3f}) (size {pw:.2f} {ph:.2f}) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
            b += f'  (pad "{npins-i}" smd rect (at {span/2:.2f} {y:.3f}) (size {pw:.2f} {ph:.2f}) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
        (PRETTY / f"{name}.kicad_mod").write_text(fp_wrap(name, b, name), encoding="utf-8")

    # JST_GH_4P & Power_2P & USB_C_16P & ESP32_S3_WROOM_1 & MountingHole_M2.5
    for name, n, p in [("JST_GH_4P", 4, 1.25), ("Conn_1x02_Power", 2, 3.50), ("USB_C_16P", 16, 0.50)]:
        b = rect_lines(-n*p/2-1.0, -2.5, n*p/2+1.0, 2.5, "F.CrtYd", 0.05)
        for i in range(n):
            x = (i - (n - 1) / 2.0) * p
            b += f'  (pad "{i+1}" smd rect (at {x:.3f} 0) (size {min(p*0.65, 1.6):.2f} 1.80) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
        (PRETTY / f"{name}.kicad_mod").write_text(fp_wrap(name, b, name), encoding="utf-8")

    # ESP32-S3-WROOM-1 (18x25.5mm, 41 pins)
    b = rect_lines(-9.0, -12.75, 9.0, 12.75, "F.SilkS") + rect_lines(-9.5, -13.25, 9.5, 13.25, "F.CrtYd", 0.05)
    for i in range(14): # Left 1..14
        b += f'  (pad "{i+1}" smd rect (at -8.75 {-5.0+i*1.27:.3f}) (size 1.50 0.85) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
    for i in range(12): # Bottom 15..26
        b += f'  (pad "{15+i}" smd rect (at {-6.985+i*1.27:.3f} 12.50) (size 0.85 1.50) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
    for i in range(14): # Right 27..40
        b += f'  (pad "{27+i}" smd rect (at 8.75 {11.51-i*1.27:.3f}) (size 1.50 0.85) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
    b += '  (pad "41" smd rect (at 0 2.0) (size 3.9 3.9) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
    (PRETTY / "ESP32_S3_WROOM_1.kicad_mod").write_text(fp_wrap("ESP32_S3_WROOM_1", b, "ESP32-S3-WROOM-1"), encoding="utf-8")

    b = '  (pad "1" thru_hole circle (at 0 0) (size 4.8 4.8) (drill 2.7) (layers "*.Cu" "*.Mask"))\n'
    (PRETTY / "MountingHole_M2.5.kicad_mod").write_text(fp_wrap("MountingHole_M2.5", b, "M2.5 Standoff"), encoding="utf-8")
    print(f"GENERATED {len(list(PRETTY.glob('*.kicad_mod')))} KiCad 9.0 footprints in {PRETTY.name}")

if __name__ == "__main__":
    patch_l2_and_audit_flash()
    gen_all()
