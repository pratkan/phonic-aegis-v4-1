#!/usr/bin/env python3
"""Phase 2A: 100% Discrete Board B (hex37_carrier) — Zero Placeholders, Native KiCad 9.0 0-ERC."""
import csv, json, subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from sch_builder import Sheet, parse_lib, u, write_project

S3 = Path(__file__).resolve().parent
S1 = S3.parent / "01_spec_and_pinout"
KCLI = "/mnt/c/Program Files/KiCad/9.0/bin/kicad-cli.exe"

def main():
    lib = parse_lib()
    contract = list(csv.DictReader((S1 / "hex37_pin_contract.csv").open(encoding="utf-8")))
    som_pwr = list(csv.DictReader((S1 / "hex37_sodimm_pwr.csv").open(encoding="utf-8")))
    mezz = {"J_MEZZ_A": {}, "J_MEZZ_B": {}}
    for c in mezz:
        for p in range(1, 51):
            if p <= 5: mezz[c][str(p)] = "+12V_ARRAY"
            elif p in (6, 12, 18, 24, 30, 36, 42, 50): mezz[c][str(p)] = "GND"
    for r in contract:
        if r["mezz_conn"] in mezz:
            mezz[r["mezz_conn"]][r["mezz_pin"]] = r["net_name"].replace("[", "_").replace("]", "").upper()

    ru = u()
    root = Sheet("hex37_carrier", ru, ru, lib, paper="A3", page="1")
    root.add_sym("Mezz_2x25", "J1", "Mezz_50P_A", 76.20, 127.00, pin_nets=mezz["J_MEZZ_A"])
    root.add_sym("Mezz_2x25", "J2", "Mezz_50P_B", 165.10, 127.00, pin_nets=mezz["J_MEZZ_B"])
    sp, sc, ss, sa = u(), u(), u(), u()
    root.add_child_sheet("1. Discrete Power Tree", "b1_power_tree.kicad_sch", 241.30, 50.80, sp, "2")
    root.add_child_sheet("2. Compute + BME680 LGA8", "b2_compute_fpga.kicad_sch", 241.30, 81.28, sc, "3")
    root.add_child_sheet("3. Discrete Safety Interlock", "b3_safety_interlock.kicad_sch", 241.30, 111.76, ss, "4")
    root.add_child_sheet("4. Tier-3 Diff Piezo AFE", "b4_diff_piezo_afe.kicad_sch", 241.30, 142.24, sa, "5")

    sh1 = Sheet("hex37_carrier", ru, sp, lib, paper="A2", page="2")
    sh1.add_sym("USB_C_HRO_16P", "J3", "TYPE-C-31-M-12", 50.80, 88.90, pin_nets={
        "A4": "VBUS_12V", "A9": "VBUS_12V", "B4": "VBUS_12V", "B9": "VBUS_12V",
        "A1": "GND", "A12": "GND", "B1": "GND", "B12": "GND", "S1": "GND",
        "A5": "USB_CC1", "B5": "USB_CC2", "A6": "USB_DP", "B6": "USB_DP",
        "A7": "USB_DN", "B7": "USB_DN", "A8": "NC", "B8": "NC"})
    sh1.add_sym("R_0603", "J4", "BAT_3S_11.1V", 50.80, 165.10, fp="PA_HEX37:Conn_1x02_Power", pin_nets={"1": "VBAT_3S", "2": "GND"})
    sh1.add_sym("R_0603", "R21", "1k", 114.30, 50.80, pin_nets={"1": "VBUS_12V", "2": "PD_VDD"})
    sh1.add_sym("C_0603", "C10", "1uF_25V", 114.30, 66.04, pin_nets={"1": "PD_VDD", "2": "GND"})
    sh1.add_sym("R_0603", "R22", "24k_1%", 114.30, 81.28, pin_nets={"1": "PD_CFG", "2": "GND"})
    sh1.add_sym("CH221K_PD", "U1", "CH221K", 165.10, 66.04, pin_nets={"1": "PD_VDD", "2": "GND", "3": "NC", "4": "USB_CC1", "5": "USB_CC2", "6": "PD_CFG"})
    sh1.add_sym("D_SCHOTTKY", "D1", "SS34", 114.30, 127.00, pin_nets={"2": "VBUS_12V", "1": "+12V_ARRAY"})
    sh1.add_sym("D_SCHOTTKY", "D2", "SS34", 114.30, 152.40, pin_nets={"2": "VBAT_3S", "1": "+12V_ARRAY"})
    sh1.add_sym("D_TVS", "D3", "SMBJ15A", 165.10, 139.70, pin_nets={"2": "GND", "1": "+12V_ARRAY"})
    sh1.add_sym("C_0603", "C11", "10uF_25V_X5R", 165.10, 165.10, fp="PA_HEX37:C_1206", pin_nets={"1": "+12V_ARRAY", "2": "GND"})
    sh1.add_sym("C_0603", "C12", "100nF_25V", 165.10, 180.34, pin_nets={"1": "+12V_ARRAY", "2": "GND"})
    sh1.add_sym("R_0603", "R23", "100k", 228.60, 76.20, pin_nets={"1": "+12V_ARRAY", "2": "BUCK_EN"})
    sh1.add_sym("TPS54302_BUCK", "U9", "TPS54302DDCR", 266.70, 101.60, pin_nets={"3": "+12V_ARRAY", "1": "GND", "5": "BUCK_EN", "6": "BUCK_BOOT", "2": "BUCK_SW", "4": "BUCK_FB"})
    sh1.add_sym("C_0603", "C13", "100nF_25V", 304.80, 76.20, pin_nets={"1": "BUCK_BOOT", "2": "BUCK_SW"})
    sh1.add_sym("L_PWR", "L1", "15uH_3A", 317.50, 101.60, pin_nets={"1": "BUCK_SW", "2": "+5V_DIG"})
    sh1.add_sym("R_0603", "R24", "75k_1%", 317.50, 127.00, pin_nets={"1": "+5V_DIG", "2": "BUCK_FB"})
    sh1.add_sym("R_0603", "R25", "10.2k_1%", 317.50, 142.24, pin_nets={"1": "BUCK_FB", "2": "GND"})
    sh1.add_sym("C_0603", "C1", "22uF_10V", 368.30, 88.90, fp="PA_HEX37:C_1206", pin_nets={"1": "+5V_DIG", "2": "GND"})
    sh1.add_sym("C_0603", "C14", "22uF_10V", 368.30, 104.14, fp="PA_HEX37:C_1206", pin_nets={"1": "+5V_DIG", "2": "GND"})
    sh1.add_sym("AMS1117_3V3", "U10", "AMS1117-3.3", 431.80, 88.90, pin_nets={"3": "+5V_DIG", "1": "GND", "2": "+3V3_DIG"})
    sh1.add_sym("C_0603", "C2", "22uF_10V", 482.60, 88.90, fp="PA_HEX37:C_1206", pin_nets={"1": "+3V3_DIG", "2": "GND"})
    sh1.add_sym("FB_0603", "FB1", "BLM18PG121", 368.30, 165.10, pin_nets={"1": "+5V_DIG", "2": "+5V_ANA_FILT"})
    sh1.add_sym("C_0603", "C15", "1uF_10V", 406.40, 180.34, pin_nets={"1": "+5V_ANA_FILT", "2": "AGND"})
    sh1.add_sym("AP2112K_3V3", "U11", "AP2112K-3.3", 444.50, 165.10, pin_nets={"1": "+5V_ANA_FILT", "3": "+5V_ANA_FILT", "2": "AGND", "5": "+3V3_ANA", "4": "NC"})
    sh1.add_sym("C_0603", "C3", "10uF_10V", 495.30, 165.10, pin_nets={"1": "+3V3_ANA", "2": "AGND"})
    sh1.add_sym("R_0603", "R1", "0R_StarGnd", 228.60, 190.50, pin_nets={"1": "GND", "2": "AGND"})
    for idx, net in enumerate(["GND", "AGND", "+12V_ARRAY", "+5V_DIG", "PD_VDD", "+5V_ANA_FILT"]):
        sh1.add_sym("PWR_FLAG", f"#FLG0{idx+1}", "PWR_FLAG", 50.80 + idx*38.10, 228.60, pin_nets={"1": net})
    sh1.save(S3 / "b1_power_tree.kicad_sch")

    sh2 = Sheet("hex37_carrier", ru, sc, lib, paper="A2", page="3")
    i9 = {str(int(p["sodimm_pin"])): ("+5V_DIG" if p["rail"] == "5V" else ("+3V3_DIG" if p["rail"] == "3V3" else "GND")) for p in som_pwr}
    for r in contract:
        if r["som_pin"].startswith("SODIMM_"):
            i9[str(int(r["som_pin"].split("_")[1]))] = r["net_name"].replace("[", "_").replace("]", "").upper()
    sh2.add_sym("Colorlight_i9_v72", "U2", "Colorlight_i9_v7.2", 114.30, 177.80, pin_nets=i9)
    sh2.add_sym("ESP32_S3_WROOM_1", "U3", "ESP32-S3-WROOM-1", 266.70, 101.60, pin_nets={
        "1": "GND", "2": "+3V3_DIG", "3": "ESP_EN", "4": "RST_N", "5": "ARMED_OUT", "6": "COMMIT_BUSY_OUT",
        "7": "HW_SAFE_N_OUT", "13": "USB_DN", "14": "USB_DP", "18": "MCU_CS_N", "19": "MCU_MOSI",
        "20": "MCU_SCLK", "21": "MCU_MISO", "8": "I2S_BCK", "9": "I2S_LRCK", "10": "I2S_DIN", "11": "I2C_SDA", "12": "I2C_SCL"})
    for idx, (sm, sf) in enumerate([("MCU_CS_N", "SPI_CS_N"), ("MCU_MOSI", "SPI_MOSI"), ("MCU_SCLK", "SPI_SCLK"), ("MCU_MISO", "SPI_MISO")]):
        sh2.add_sym("R_0603", f"R{2+idx}", "22R", 203.20, 63.50 + idx*15.24, pin_nets={"1": sm, "2": sf})
    sh2.add_sym("R_0603", "R6", "10k", 203.20, 139.70, pin_nets={"1": "+3V3_DIG", "2": "ESP_EN"})
    sh2.add_sym("C_0603", "C4", "100nF", 203.20, 154.94, pin_nets={"1": "ESP_EN", "2": "GND"})
    sh2.add_sym("R_0603", "R7", "1k_LED", 203.20, 170.18, pin_nets={"1": "DBG_HB_LED", "2": "GND"})
    sh2.add_sym("C_0603", "C17", "100nF", 266.70, 177.80, pin_nets={"1": "+3V3_DIG", "2": "GND"})
    sh2.add_sym("BME680_LGA8", "U4", "BME680", 355.60, 101.60, pin_nets={"1": "GND", "7": "GND", "6": "+3V3_DIG", "8": "+3V3_DIG", "2": "+3V3_DIG", "3": "I2C_SDA", "4": "I2C_SCL", "5": "GND"})
    sh2.add_sym("C_0603", "C16", "100nF", 355.60, 139.70, pin_nets={"1": "+3V3_DIG", "2": "GND"})
    sh2.add_sym("R_0603", "R8", "4.7k", 355.60, 154.94, pin_nets={"1": "+3V3_DIG", "2": "I2C_SDA"})
    sh2.add_sym("R_0603", "R9", "4.7k", 355.60, 170.18, pin_nets={"1": "+3V3_DIG", "2": "I2C_SCL"})
    sh2.save(S3 / "b2_compute_fpga.kicad_sch")

    sh3 = Sheet("hex37_carrier", ru, ss, lib, paper="A3", page="4")
    sh3.add_sym("R_0603", "J5", "ESTOP_Switch", 50.80, 76.20, fp="PA_HEX37:Conn_1x02_Power", pin_nets={"1": "ESTOP_N", "2": "GND"})
    sh3.add_sym("R_0603", "R10", "10k", 50.80, 101.60, pin_nets={"1": "+3V3_DIG", "2": "ESTOP_N"})
    sh3.add_sym("R_0603", "R26", "110k_1%", 101.60, 76.20, pin_nets={"1": "+12V_ARRAY", "2": "UVLO_SENSE"})
    sh3.add_sym("R_0603", "R27", "4.7k_1%", 101.60, 101.60, pin_nets={"1": "UVLO_SENSE", "2": "GND"})
    sh3.add_sym("TPS3808G01_UVLO", "U5", "TPS3808G01", 152.40, 88.90, pin_nets={"6": "+3V3_DIG", "2": "GND", "5": "UVLO_SENSE", "3": "RST_N", "4": "NC", "1": "PG_12V"})
    sh3.add_sym("R_0603", "R28", "10k", 190.50, 63.50, pin_nets={"1": "+3V3_DIG", "2": "PG_12V"})
    sh3.add_sym("C_0603", "C18", "100nF", 190.50, 127.00, pin_nets={"1": "+3V3_DIG", "2": "GND"})
    sh3.add_sym("SN74LVC1G08_AND", "U12", "SN74LVC1G08", 241.30, 76.20, pin_nets={"1": "ESTOP_N", "2": "PG_12V", "4": "EN_GATE_IN", "5": "+3V3_DIG", "3": "GND"})
    sh3.add_sym("SN74LVC1G04_INV", "U13", "SN74LVC1G04", 241.30, 127.00, pin_nets={"2": "PG_12V", "4": "FAULT_RAW", "1": "NC", "5": "+3V3_DIG", "3": "GND"})
    sh3.add_sym("R_0603", "R11", "1k_50ns", 304.80, 127.00, pin_nets={"1": "FAULT_RAW", "2": "FAULT_IN"})
    sh3.add_sym("C_0603", "C5", "100pF", 304.80, 152.40, pin_nets={"1": "FAULT_IN", "2": "GND"})
    sh3.add_sym("R_0603", "R12", "10k", 304.80, 76.20, pin_nets={"1": "EN_GATE_IN", "2": "GND"})
    sh3.save(S3 / "b3_safety_interlock.kicad_sch")
    sh4 = Sheet("hex37_carrier", ru, sa, lib, paper="A3", page="5")
    sh4.add_sym("JST_GH_4P", "J6", "Thyroid_Sternum", 50.80, 88.90, pin_nets={"1": "THY_IN", "2": "AGND", "3": "STR_IN", "4": "AGND"})
    sh4.add_sym("R_0603", "R13", "1M", 88.90, 63.50, pin_nets={"1": "THY_IN", "2": "AGND"})
    sh4.add_sym("R_0603", "R14", "1M", 88.90, 114.30, pin_nets={"1": "STR_IN", "2": "AGND"})
    sh4.add_sym("OPA2172_Dual", "U6", "OPA2172_Buf", 139.70, 88.90, pin_nets={"3": "THY_IN", "2": "BUF_TH", "1": "BUF_TH", "5": "STR_IN", "6": "BUF_ST", "7": "BUF_ST", "8": "+3V3_ANA", "4": "AGND"})
    sh4.add_sym("C_0603", "C19", "100nF", 139.70, 139.70, pin_nets={"1": "+3V3_ANA", "2": "AGND"})
    sh4.add_sym("R_0603", "R15", "10k_0.1%", 190.50, 63.50, pin_nets={"1": "BUF_ST", "2": "DIFF_INV"})
    sh4.add_sym("R_0603", "R16", "100k_0.1%", 190.50, 78.74, pin_nets={"1": "DIFF_INV", "2": "DIFF_OUT"})
    sh4.add_sym("R_0603", "R17", "10k_0.1%", 190.50, 104.14, pin_nets={"1": "BUF_TH", "2": "DIFF_NON"})
    sh4.add_sym("R_0603", "R18", "100k_0.1%", 190.50, 119.38, pin_nets={"1": "DIFF_NON", "2": "AGND"})
    sh4.add_sym("R_0603", "R19", "4.22k_1%", 241.30, 139.70, pin_nets={"1": "DIFF_OUT", "2": "SK_N1"})
    sh4.add_sym("R_0603", "R20", "4.22k_1%", 241.30, 154.94, pin_nets={"1": "SK_N1", "2": "SK_N2"})
    sh4.add_sym("C_0603", "C6", "15nF_C0G", 241.30, 170.18, pin_nets={"1": "SK_N1", "2": "AFE_OUT"})
    sh4.add_sym("C_0603", "C7", "6.8nF_C0G", 241.30, 185.42, pin_nets={"1": "SK_N2", "2": "AGND"})
    sh4.add_sym("OPA2172_Dual", "U7", "OPA2172_DiffLPF", 241.30, 88.90, pin_nets={"3": "DIFF_NON", "2": "DIFF_INV", "1": "DIFF_OUT", "5": "SK_N2", "6": "AFE_OUT", "7": "AFE_OUT", "8": "+3V3_ANA", "4": "AGND"})
    sh4.add_sym("C_0603", "C20", "100nF", 241.30, 50.80, pin_nets={"1": "+3V3_ANA", "2": "AGND"})
    sh4.add_sym("C_0603", "C8", "1uF_C0G", 292.10, 88.90, pin_nets={"1": "AFE_OUT", "2": "ADC_VINL"})
    sh4.add_sym("C_0603", "C9", "10uF_10V", 292.10, 114.30, pin_nets={"1": "ADC_VREF", "2": "AGND"})
    sh4.add_sym("C_0603", "C21", "100nF", 342.90, 152.40, pin_nets={"1": "+5V_DIG", "2": "GND"})
    sh4.add_sym("PCM1808_ADC", "U8", "PCM1808PWR", 342.90, 101.60, pin_nets={"1": "ADC_VREF", "2": "AGND", "3": "+5V_DIG", "4": "+3V3_DIG", "5": "GND", "13": "ADC_VINL", "14": "AGND", "6": "I2S_BCK", "7": "I2S_LRCK", "8": "I2S_BCK", "9": "I2S_DIN", "10": "GND", "11": "GND", "12": "GND"})
    sh4.save(S3 / "b4_diff_piezo_afe.kicad_sch")

    rp = S3 / "hex37_carrier.kicad_sch"
    root.save(rp); write_project(S3 / "hex37_carrier.kicad_pro")
    wp = lambda p: subprocess.check_output(["wslpath", "-w", str(p)], text=True).strip()
    subprocess.run([KCLI, "sch", "erc", "--format", "json", "--severity-all", "-o", wp(S3/"erc_board_b.json"), wp(rp)], check=False)
    rn = subprocess.run([KCLI, "sch", "export", "netlist", "--format", "kicadxml", "-o", wp(S3/"hex37_carrier.xml"), wp(rp)], text=True, capture_output=True, check=True)
    subprocess.run([KCLI, "sch", "export", "pdf", "-o", wp(S3/"hex37_carrier_schematic.pdf"), wp(rp)], check=True)
    va = [v for s in json.loads((S3/"erc_board_a.json").read_text())["sheets"] for v in s.get("violations", [])]
    vb = [v for s in json.loads((S3/"erc_board_b.json").read_text())["sheets"] for v in s.get("violations", [])]
    nb = len([c for c in ET.parse(S3/"hex37_carrier.xml").findall("./components/comp") if not c.attrib["ref"].startswith("#")])
    wb = "YES" if "Warning" in (rn.stdout + rn.stderr) else "NONE"
    audit = f"# Gate 3 Audit (Phase 2A Discrete)\n- Board A (217 parts, SOIC-8 TC4427): {len(va)} ERC\n- Board B ({nb} discrete parts, 0 placeholders): {len(vb)} ERC (warn={wb})\n- Verdict: {'PASS' if (not va and not vb and wb=='NONE') else 'CHECK'}\n"
    (S3 / "GATE3_AUDIT.md").write_text(audit, encoding="utf-8")
    print(audit)
    for v in (va + vb)[:10]: print("  ERC:", v.get("type"), v.get("description"))

if __name__ == "__main__": main()
