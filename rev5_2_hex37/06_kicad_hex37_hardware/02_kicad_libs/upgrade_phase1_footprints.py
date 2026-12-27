#!/usr/bin/env python3
"""Phase 1B-1: Clone official KiCad 9.0 IPC footprints into phonic_aegis_hex37.pretty & verify pad maps."""
import re, shutil
from pathlib import Path

S2 = Path(__file__).resolve().parent
PRETTY = S2 / "phonic_aegis_hex37.pretty"
KFP = Path("/mnt/c/Program Files/KiCad/9.0/share/kicad/footprints")

IMPORTS = {
    "SOIC_8_TC4427":      "Package_SO.pretty/SOIC-8_3.9x4.9mm_P1.27mm.kicad_mod",
    "Bosch_LGA8_BME680":  "Package_LGA.pretty/Bosch_LGA-8_3x3mm_P0.8mm_ClockwisePinNumbering.kicad_mod",
    "SOT_23_6":           "Package_TO_SOT_SMD.pretty/SOT-23-6.kicad_mod",
    "SOT_23_5":           "Package_TO_SOT_SMD.pretty/SOT-23-5.kicad_mod",
    "SOT_223_3_TabPin2":  "Package_TO_SOT_SMD.pretty/SOT-223-3_TabPin2.kicad_mod",
    "D_SMA":              "Diode_SMD.pretty/D_SMA.kicad_mod",
    "D_SMB":              "Diode_SMD.pretty/D_SMB.kicad_mod",
    "L_6x6_PWR":          "Inductor_SMD.pretty/L_6.3x6.3_H3.kicad_mod",
    "USB_C_HRO_16P":      "Connector_USB.pretty/USB_C_Receptacle_HRO_TYPE-C-31-M-12.kicad_mod",
}

def main():
    for dst_name, rel_src in IMPORTS.items():
        src = KFP / rel_src
        if not src.exists():
            raise FileNotFoundError(f"Missing official footprint: {src}")
        txt = src.read_text(encoding="utf-8")
        # Rename internal footprint header to match our library filename
        txt = re.sub(r'\(footprint\s+"[^"]+"', f'(footprint "{dst_name}"', txt, count=1)
        dst = PRETTY / f"{dst_name}.kicad_mod"
        dst.write_text(txt, encoding="utf-8")
        pads = sorted(set(re.findall(r'\(pad\s+"([^"]+)"', txt)))
        print(f"  IMPORTED {dst_name:20s} -> pads={pads}")
    print(f"TOTAL_FOOTPRINTS_IN_LIB: {len(list(PRETTY.glob('*.kicad_mod')))}")

if __name__ == "__main__":
    main()
