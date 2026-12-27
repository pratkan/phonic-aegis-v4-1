#!/usr/bin/env python3
"""Shared KiCad 9.0 4-layer circular PCB builder driven directly from Step 3 XML netlists + Step 2 .pretty."""
import json, math, re, uuid
import xml.etree.ElementTree as ET
from pathlib import Path

PRETTY = Path(__file__).resolve().parent.parent / "02_kicad_libs/phonic_aegis_hex37.pretty"

def u() -> str: return str(uuid.uuid4())

def load_xml_netlist(xml_path: Path):
    """Return comps[ref] = (val, fp_short), nets = [(id, name)], pad_nets[(ref, pin)] = (id, name)."""
    root = ET.parse(xml_path).getroot()
    comps = {}
    for c in root.findall("./components/comp"):
        ref = c.attrib["ref"]
        if ref.startswith("#"): continue
        val = c.findtext("value", "")
        fp = c.findtext("footprint", "").split(":")[-1]
        comps[ref] = (val, fp)
    nets, pad_nets = [(0, "")], {}
    for n in root.findall("./nets/net"):
        nid, name = int(n.attrib["code"]), n.attrib["name"]
        nets.append((nid, name))
        for nd in n.findall("node"):
            pad_nets[(nd.attrib["ref"], nd.attrib["pin"])] = (nid, name)
    return comps, nets, pad_nets

def _flip_layer(s: str) -> str:
    return (s.replace('"F.Cu"', '"B.Cu"').replace('"F.Paste"', '"B.Paste"')
             .replace('"F.Mask"', '"B.Mask"').replace('"F.SilkS"', '"B.SilkS"')
             .replace('"F.CrtYd"', '"B.CrtYd"').replace('"F.Fab"', '"B.Fab"'))

def _mirror_x(line: str) -> str:
    def neg(m): return f"{m.group(1)}{-float(m.group(2)):.3f} {m.group(3)}"
    line = re.sub(r'(\(at\s+)([-\d.]+)\s+([-\d.]+)', neg, line)
    line = re.sub(r'(\(start\s+)([-\d.]+)\s+([-\d.]+)', neg, line)
    line = re.sub(r'(\(end\s+)([-\d.]+)\s+([-\d.]+)', neg, line)
    line = re.sub(r'(\(center\s+)([-\d.]+)\s+([-\d.]+)', neg, line)
    return line

def place_fp(fp_name: str, ref: str, val: str, x: float, y: float, rot: float, layer: str, pad_nets: dict) -> str:
    raw = (PRETTY / f"{fp_name}.kicad_mod").read_text(encoding="utf-8")
    out = []
    flip = (layer == "B.Cu")
    for line in raw.splitlines():
        if line.startswith("(footprint "):
            out.append(f'  (footprint "PA_HEX37:{fp_name}" (layer "{layer}") (uuid "{u()}")')
            out.append(f'    (at {x:.4f} {y:.4f} {rot:.1f})')
            continue
        if any(k in line for k in ("(version ", "(generator ", '(layer "F.Cu")', "(descr ")):
            continue
        if line.strip() == ")":
            continue
        if '(property "Reference"' in line:
            line = line.replace('"REF**"', f'"{ref}"')
        elif '(property "Value"' in line:
            line = re.sub(r'\(property "Value" "[^"]*"', f'(property "Value" "{val}"', line)
        if flip:
            line = _flip_layer(_mirror_x(line))
            if '(property ' in line and '(effects ' in line and '(justify ' not in line:
                line = re.sub(r'\)\)\s*$', ' (justify mirror)))', line)
        if abs(rot) > 1e-6 and line.lstrip().startswith('(pad '):
            line = re.sub(r'\(at\s+([-\d.]+)\s+([-\d.]+)\)', lambda m: f'(at {m.group(1)} {m.group(2)} {rot:.1f})', line, count=1)
        pm = re.match(r'^(\s*\(pad\s+"([^"]*)"[^\n]+)\)$', line)
        if pm and pm.group(2):
            pnum = pm.group(2)
            if (ref, pnum) in pad_nets:
                nid, nname = pad_nets[(ref, pnum)]
                line = f'{pm.group(1)} (net {nid} "{nname}"))'
        out.append("  " + line)
    out.append("  )")
    return "\n".join(out)

def circle_zone(nid: int, nname: str, layer: str, cx=100.0, cy=100.0, r=44.4, npts=64) -> str:
    pts = " ".join(f"(xy {cx+r*math.cos(2*math.pi*i/npts):.3f} {cy+r*math.sin(2*math.pi*i/npts):.3f})" for i in range(npts))
    return (f'  (zone (net {nid}) (net_name "{nname}") (layer "{layer}") (uuid "{u()}") (hatch edge 0.5)\n'
            f'    (connect_pads (clearance 0.25)) (min_thickness 0.20)\n'
            f'    (fill yes (thermal_gap 0.35) (thermal_bridge_width 0.35))\n'
            f'    (polygon (pts {pts}))\n  )')

def write_pcb(out_path: Path, nets: list, fp_blocks: list, zones: list, cx=100.0, cy=100.0, r=45.0):
    net_lines = "\n".join(f'  (net {nid} "{nname}")' for nid, nname in nets)
    hdr = f"""(kicad_pcb
  (version 20240108)
  (generator "pa_hex37")
  (generator_version "1.0")
  (general (thickness 1.6) (legacy_teardrops no))
  (paper "A4")
  (layers
    (0 "F.Cu" signal)
    (1 "In1.Cu" power "GND")
    (2 "In2.Cu" power "PWR")
    (31 "B.Cu" signal)
    (32 "B.Adhes" user "B.Adhesive") (33 "F.Adhes" user "F.Adhesive")
    (34 "B.Paste" user) (35 "F.Paste" user)
    (36 "B.SilkS" user "B.Silkscreen") (37 "F.SilkS" user "F.Silkscreen")
    (38 "B.Mask" user) (39 "F.Mask" user)
    (44 "Edge.Cuts" user) (45 "Margin" user)
    (46 "B.CrtYd" user "B.Courtyard") (47 "F.CrtYd" user "F.Courtyard")
    (48 "B.Fab" user) (49 "F.Fab" user)
  )
  (setup (pad_to_mask_clearance 0.05) (allow_soldermask_bridges_in_footprints no))
{net_lines}
  (gr_circle (center {cx:.3f} {cy:.3f}) (end {cx+r:.3f} {cy:.3f}) (stroke (width 0.15) (type solid)) (fill none) (layer "Edge.Cuts") (uuid "{u()}"))
"""
    out_path.write_text(hdr + "\n".join(fp_blocks) + "\n" + "\n".join(zones) + "\n)\n", encoding="utf-8")

def write_pcb_pro(path: Path):
    pro = {
        "meta": {"filename": path.name, "version": 1},
        "net_settings": {"classes": [{
            "name": "Default", "clearance": 0.127, "track_width": 0.20,
            "via_diameter": 0.50, "via_drill": 0.25, "microvia_diameter": 0.30, "microvia_drill": 0.10,
        }]},
        "board": {"design_settings": {"rules": {
            "min_clearance": 0.127, "min_track_width": 0.127, "min_via_diameter": 0.45,
            "min_via_annular_width": 0.125, "min_through_hole_diameter": 0.25,
            "min_copper_edge_clearance": 0.30, "min_silk_clearance": 0.0,
        }, "rule_severities": {
            "silk_over_copper": "ignore", "silk_overlap": "ignore", "silk_edge_clearance": "ignore",
            "lib_footprint_mismatch": "ignore", "lib_footprint_issues": "ignore",
        }}}
    }
    path.write_text(json.dumps(pro, indent=2), encoding="utf-8")
