import re
import shutil
import subprocess
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

PRJ_DIR = Path(__file__).resolve().parent.parent
SCH_PATH = PRJ_DIR / "phonic_aegis_v4_1.kicad_sch"
NETLIST_XML = PRJ_DIR / "verification" / "results" / "netlist.xml"


def find_sexpr_blocks(text, head):
    blocks = []
    for m in re.finditer(rf"\({re.escape(head)}\b", text):
        start = m.start()
        depth, in_str, esc = 0, False, False
        i = start
        while i < len(text):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        blocks.append((start, i + 1, text[start:i + 1]))
                        break
            i += 1
    return blocks


def verify_target_nets():
    root = ET.parse(NETLIST_XML).getroot()
    nets = {n.attrib["name"]: [x.attrib["ref"] for x in n.findall("node")] for n in root.findall(".//nets/net")}
    for ch in range(8):
        net_name = f"HV_40KHZ_CH{ch}"
        if net_name not in nets:
            raise RuntimeError(f"Expected net '{net_name}' not found in netlist.xml")
        print(f"[CHECK] {net_name} drives -> {nets[net_name]}")


def close_rdmp_to_hv_bus():
    verify_target_nets()
    text = SCH_PATH.read_text(encoding="utf-8")
    shutil.copy2(SCH_PATH, SCH_PATH.with_suffix(".kicad_sch.pre_hv_bak"))

    rdmp_centers = {}
    for _, _, blk in find_sexpr_blocks(text, "symbol"):
        ref_m = re.search(r'\(property\s+"Reference"\s+"R_DMP([1-8])"', blk)
        at_m = re.search(r'\(at\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)', blk)
        if ref_m and at_m:
            rdmp_centers[int(ref_m.group(1)) - 1] = (float(at_m.group(1)), float(at_m.group(2)))

    if len(rdmp_centers) != 8:
        raise RuntimeError(f"Expected 8 R_DMP1..8 symbols, found {len(rdmp_centers)}")

    wires = []
    for _, _, blk in find_sexpr_blocks(text, "wire"):
        pts = [(float(x), float(y)) for x, y in re.findall(r'\(xy\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\)', blk)]
        if len(pts) == 2:
            wires.append((pts[0], pts[1]))

    stub_tips = {}
    for idx, (cx, cy) in sorted(rdmp_centers.items()):
        matched = [
            (min(x1, x2), max(x1, x2), y1)
            for (x1, y1), (x2, y2) in wires
            if abs(y1 - cy) < 0.05 and abs(y2 - cy) < 0.05 and cx - 0.1 <= min(x1, x2) and max(x1, x2) <= cx + 15.0
        ]
        if len(matched) != 1:
            raise RuntimeError(f"R_DMP{idx+1}: expected 1 right-side stub wire, found {matched}")
        stub_tips[idx] = (matched[0][1], matched[0][2])

    # Remove no_connect markers on those 8 stub tips and remove LC_DMP_0..7 text notes
    removals = []
    for start, end, blk in find_sexpr_blocks(text, "no_connect"):
        at_m = re.search(r'\(at\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)', blk)
        if at_m:
            nx, ny = float(at_m.group(1)), float(at_m.group(2))
            if any(abs(nx - tx) < 0.05 and abs(ny - ty) < 0.05 for tx, ty in stub_tips.values()):
                removals.append((start, end))

    for start, end, blk in find_sexpr_blocks(text, "text"):
        if re.match(r'\(text\s+"LC_DMP_[0-7]"', blk):
            removals.append((start, end))

    for start, end in sorted(removals, reverse=True):
        text = text[:start] + text[end:]

    # Attach HV_40KHZ_CH0..7 net labels directly onto the R_DMP1..8 Pin 2 wire tips
    labels = []
    for idx in range(8):
        tx, ty = stub_tips[idx]
        net_name = f"HV_40KHZ_CH{idx}"
        labels.append(
            f'\t(label "{net_name}"\n'
            f'\t\t(at {tx:g} {ty:g} 0)\n'
            f'\t\t(effects\n'
            f'\t\t\t(font\n'
            f'\t\t\t\t(size 1.27 1.27)\n'
            f'\t\t\t)\n'
            f'\t\t\t(justify left bottom)\n'
            f'\t\t)\n'
            f'\t\t(uuid "{uuid.uuid4()}")\n'
            f'\t)'
        )
        print(f"[PATCH] R_DMP{idx+1} Pin 2 ({tx:g}, {ty:g}) -> {net_name}")

    last_paren = text.rfind(")")
    text = text[:last_paren] + "\n" + "\n".join(labels) + "\n)\n"
    SCH_PATH.write_text(text, encoding="utf-8")

    # Run ERC + full verification gate
    cli = shutil.which("kicad-cli") or r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe"
    erc_rpt = PRJ_DIR / "verification" / "results" / "ERC_CLOSED.rpt"
    subprocess.run([cli, "sch", "erc", "--exit-code-violations", "-o", str(erc_rpt), str(SCH_PATH)], check=True)
    print("[ERC  ] 0 Errors, 0 Warnings!")


if __name__ == "__main__":
    close_rdmp_to_hv_bus()