#!/usr/bin/env python3
"""
Phonic Aegis — Automated Silicon-Contract CI Gate (ESP32-S3-DevKitC-1 v1.1)
Parses physical .kicad_pcb header pads against official Espressif hardware limits.
Exits non-zero on any FATAL hardware, power, strapping, or closed-loop defect.
"""
import argparse
import json
import re
import sys
from pathlib import Path

# Official Espressif ESP32-S3-DevKitC-1 v1.1 Header Contract (J1 = Left, J3 = Right)
DEVKITC1_CONTRACT = {
    "J_MCU_L1": {
        "1":  {"pin": "3V3",    "role": "PWR_3V3"},
        "2":  {"pin": "3V3",    "role": "PWR_3V3"},
        "3":  {"pin": "RST",    "role": "EN_3V3"},
        "4":  {"pin": "GPIO4",  "role": "GPIO", "adc": "ADC1_CH3"},
        "5":  {"pin": "GPIO5",  "role": "GPIO", "adc": "ADC1_CH4"},
        "6":  {"pin": "GPIO6",  "role": "GPIO", "adc": "ADC1_CH5"},
        "7":  {"pin": "GPIO7",  "role": "GPIO", "adc": "ADC1_CH6"},
        "8":  {"pin": "GPIO15", "role": "GPIO", "adc": "ADC2_CH4"},
        "9":  {"pin": "GPIO16", "role": "GPIO", "adc": "ADC2_CH5"},
        "10": {"pin": "GPIO17", "role": "GPIO", "adc": "ADC2_CH6"},
        "11": {"pin": "GPIO18", "role": "GPIO", "adc": "ADC2_CH7"},
        "12": {"pin": "GPIO8",  "role": "GPIO", "adc": "ADC1_CH7"},
        "13": {"pin": "GPIO3",  "role": "GPIO", "adc": "ADC1_CH2", "flags": ["STRAPPING"]},
        "14": {"pin": "GPIO46", "role": "GPIO", "flags": ["STRAPPING"]},
        "15": {"pin": "GPIO9",  "role": "GPIO", "adc": "ADC1_CH8"},
        "16": {"pin": "GPIO10", "role": "GPIO", "adc": "ADC1_CH9"},
        "17": {"pin": "GPIO11", "role": "GPIO", "adc": "ADC2_CH0"},
        "18": {"pin": "GPIO12", "role": "GPIO", "adc": "ADC2_CH1"},
        "19": {"pin": "GPIO13", "role": "GPIO", "adc": "ADC2_CH2"},
        "20": {"pin": "GPIO14", "role": "GPIO", "adc": "ADC2_CH3"},
        "21": {"pin": "5V",     "role": "PWR_5V"},
        "22": {"pin": "GND",    "role": "GND"},
    },
    "J_MCU_R1": {
        "1":  {"pin": "GND",    "role": "GND"},
        "2":  {"pin": "GPIO43", "role": "GPIO", "flags": ["UART0_TX"]},
        "3":  {"pin": "GPIO44", "role": "GPIO", "flags": ["UART0_RX"]},
        "4":  {"pin": "GPIO1",  "role": "GPIO", "adc": "ADC1_CH0"},
        "5":  {"pin": "GPIO2",  "role": "GPIO", "adc": "ADC1_CH1"},
        "6":  {"pin": "GPIO42", "role": "GPIO"},
        "7":  {"pin": "GPIO41", "role": "GPIO"},
        "8":  {"pin": "GPIO40", "role": "GPIO"},
        "9":  {"pin": "GPIO39", "role": "GPIO"},
        "10": {"pin": "GPIO38", "role": "GPIO", "flags": ["RGB_LED_V1_1"]},
        "11": {"pin": "GPIO37", "role": "GPIO", "flags": ["OCTAL_PSRAM"]},
        "12": {"pin": "GPIO36", "role": "GPIO", "flags": ["OCTAL_PSRAM"]},
        "13": {"pin": "GPIO35", "role": "GPIO", "flags": ["OCTAL_PSRAM"]},
        "14": {"pin": "GPIO0",  "role": "GPIO", "flags": ["STRAPPING"]},
        "15": {"pin": "GPIO45", "role": "GPIO", "flags": ["STRAPPING"]},
        "16": {"pin": "GPIO48", "role": "GPIO", "flags": ["RGB_LED_V1_0"]},
        "17": {"pin": "GPIO47", "role": "GPIO"},
        "18": {"pin": "GPIO21", "role": "GPIO"},
        "19": {"pin": "GPIO20", "role": "GPIO", "flags": ["USB_DP"]},
        "20": {"pin": "GPIO19", "role": "GPIO", "flags": ["USB_DM"]},
        "21": {"pin": "GND",    "role": "GND"},
        "22": {"pin": "GND",    "role": "GND"},
    },
}


def is_unconnected(net_name: str) -> bool:
    u = net_name.strip().upper()
    return (not u) or u.startswith("UNCONNECTED-") or u == "NC"


def parse_mcu_headers(pcb_path: Path) -> dict:
    text = pcb_path.read_text(encoding="utf-8", errors="ignore")
    headers = {}
    for blk in text.split("(footprint ")[1:]:
        ref_m = re.search(r'(?:property "Reference"|fp_text reference)\s+"?([^"\s)]+)', blk)
        if not ref_m or ref_m.group(1) not in DEVKITC1_CONTRACT:
            continue
        ref = ref_m.group(1)
        pads = {}
        for pad_blk in blk.split("(pad ")[1:]:
            pn_m = re.match(r'"?([^"\s]+)', pad_blk)
            net_m = re.search(r'\(net\s+\d+\s+"([^"]*)"\)', pad_blk)
            if pn_m:
                pads[pn_m.group(1)] = net_m.group(1) if net_m else ""
        headers[ref] = pads
    return headers


def audit_pcb(pcb_path: Path) -> dict:
    headers = parse_mcu_headers(pcb_path)
    findings = []
    adc1_feedback_found = False

    for ref, expected_pins in DEVKITC1_CONTRACT.items():
        if ref not in headers:
            findings.append({
                "severity": "FATAL",
                "code": "MISSING_HEADER",
                "location": ref,
                "net": "N/A",
                "detail": f"Expected MCU socket {ref} not found in {pcb_path.name}.",
            })
            continue

        for pin_num, spec in expected_pins.items():
            net = headers[ref].get(pin_num, "")
            if is_unconnected(net):
                continue

            net_u = net.upper()
            role = spec["role"]
            flags = spec.get("flags", [])
            loc = f"{ref} Pin {pin_num} ({spec['pin']})"

            # 1. Power-rail & 5V overvoltage checks
            if "5V" in net_u and role != "PWR_5V":
                findings.append({
                    "severity": "FATAL",
                    "code": "OVERVOLTAGE_5V_COLLISION",
                    "location": loc,
                    "net": net,
                    "detail": f"5V rail '{net}' routed to {spec['pin']} ({role}). Max rating 3.6V; 5V belongs on J_MCU_L1 Pin 21.",
                })
            elif "3V3" in net_u and role != "PWR_3V3":
                findings.append({
                    "severity": "FATAL",
                    "code": "PWR_3V3_MISMATCH",
                    "location": loc,
                    "net": net,
                    "detail": f"3.3V rail '{net}' routed to non-3V3 pin {spec['pin']} ({role}).",
                })
            elif net_u == "GND" and role != "GND":
                findings.append({
                    "severity": "FATAL",
                    "code": "GND_SHORT",
                    "location": loc,
                    "net": net,
                    "detail": f"GND routed to active pin {spec['pin']} ({role}).",
                })
            elif role in ("PWR_3V3", "PWR_5V", "GND", "EN_3V3") and not any(
                k in net_u for k in ("3V3", "5V", "GND", "RST", "EN")
            ):
                findings.append({
                    "severity": "FATAL",
                    "code": "SIGNAL_ON_POWER_OR_EN",
                    "location": loc,
                    "net": net,
                    "detail": f"Signal '{net}' routed to fixed power/reset pin {spec['pin']}.",
                })

            # 2. Octal SPI Flash/PSRAM bus conflict (N16R8 / N32R16V modules)
            if "OCTAL_PSRAM" in flags:
                findings.append({
                    "severity": "FATAL",
                    "code": "OCTAL_PSRAM_CONFLICT",
                    "location": loc,
                    "net": net,
                    "detail": f"'{net}' uses {spec['pin']}, reserved internally for Octal SPI Flash/PSRAM on N16R8 & N32R16V modules.",
                })

            # 3. Boot strapping pin hazard
            if "STRAPPING" in flags:
                findings.append({
                    "severity": "FATAL",
                    "code": "STRAPPING_PIN_HAZARD",
                    "location": loc,
                    "net": net,
                    "detail": f"'{net}' drives boot-strapping pin {spec['pin']} (risks download-mode lock or 1.8V VDD_SPI mismatch).",
                })

            # 4. Onboard RGB LED contention warning
            if "RGB_LED_V1_1" in flags or "RGB_LED_V1_0" in flags:
                findings.append({
                    "severity": "WARNING",
                    "code": "ONBOARD_RGB_CONTENTION",
                    "location": loc,
                    "net": net,
                    "detail": f"'{net}' shares {spec['pin']} with the onboard WS2812 RGB LED ({flags[0]}).",
                })

            # 5. Track whether closed-loop echo AFE reaches an ADC1 channel
            if spec.get("adc", "").startswith("ADC1") and any(
                k in net_u for k in ("AFE", "ECHO", "PIEZO", "RX_ADC", "SONAR")
            ):
                adc1_feedback_found = True

    if not adc1_feedback_found:
        findings.append({
            "severity": "FATAL",
            "code": "OPEN_CLOSED_LOOP_PATH",
            "location": "J_MCU_L1 / J_MCU_R1 (ADC1_CH0..CH9)",
            "net": "MISSING (AFE_OUT)",
            "detail": "Closed-loop pulse-echo AFE output (U_AFE1 MCP6002) is not routed to any ADC1-capable MCU pin.",
        })

    fatals = [f for f in findings if f["severity"] == "FATAL"]
    warnings = [f for f in findings if f["severity"] == "WARNING"]
    return {
        "board": pcb_path.name,
        "target_mcu": "ESP32-S3-DevKitC-1 v1.1 (N16R8 / N32R16V Octal-PSRAM safe)",
        "status": "FAIL" if fatals else "PASS",
        "fatal_count": len(fatals),
        "warning_count": len(warnings),
        "findings": findings,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pcb", default="phonic_aegis_v4_1.kicad_pcb", type=Path)
    ap.add_argument("--out", default="verification/results/silicon_audit.json", type=Path)
    ap.add_argument("--allow-fail", action="store_true", help="Record baseline errata without non-zero exit")
    args = ap.parse_args()

    report = audit_pcb(args.pcb)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"=== SILICON CONTRACT AUDIT: {report['board']} ({report['status']}) ===")
    print(f"Target: {report['target_mcu']}")
    print(f"Fatal: {report['fatal_count']} | Warnings: {report['warning_count']}")
    for idx, f in enumerate(report["findings"], 1):
        print(f"  [{f['severity']:7}] {idx}. {f['code']} @ {f['location']} | Net: {f['net']}")
        print(f"            -> {f['detail']}")
    print(f"[OK] Saved JSON report -> {args.out}")

    if report["fatal_count"] > 0 and not args.allow_fail:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())