#!/usr/bin/env python3
"""Reusable KiCad 9.0 S-expression schematic builder with exact symbol-pin coordinate extraction."""
import json, re, uuid
from pathlib import Path

LIB_PATH = Path(__file__).resolve().parent.parent / "02_kicad_libs/phonic_aegis_hex37.kicad_sym"

PWR_FLAG_SYM = """  (symbol "PWR_FLAG" (power) (exclude_from_sim no) (in_bom no) (on_board no)
    (property "Reference" "#FLG" (at 0 2.54 0) (effects (font (size 1.0 1.0)) (hide yes)))
    (property "Value" "PWR_FLAG" (at 0 -2.54 0) (effects (font (size 1.0 1.0))))
    (property "Footprint" "" (at 0 0 0) (effects (font (size 1.0 1.0)) (hide yes)))
    (symbol "PWR_FLAG_0_1"
      (rectangle (start -1.27 1.27) (end 1.27 -1.27) (stroke (width 0.254) (type default)) (fill (type none))))
    (symbol "PWR_FLAG_1_1"
      (pin power_out line (at 0 0 90) (length 0) (name "pwr" (effects (font (size 0.8 0.8)) (hide yes))) (number "1" (effects (font (size 0.8 0.8)) (hide yes)))))
  )"""

def ensure_pwr_flag():
    txt = LIB_PATH.read_text(encoding="utf-8")
    if '(symbol "PWR_FLAG"' not in txt:
        idx = txt.rfind(")")
        LIB_PATH.write_text(txt[:idx] + PWR_FLAG_SYM + "\n)\n", encoding="utf-8")

def parse_lib():
    """Return dict[name] -> (raw_block_prefixed, dict[pin_num] -> (px, py, ang, pname, ptype))."""
    ensure_pwr_flag()
    txt = LIB_PATH.read_text(encoding="utf-8")
    blocks, pos = {}, 0
    while True:
        m = re.search(r'\n  \(symbol "([^"]+)"', txt[pos:])
        if not m: break
        start = pos + m.start() + 1
        depth, i = 0, start
        while i < len(txt):
            if txt[i] == "(": depth += 1
            elif txt[i] == ")":
                depth -= 1
                if depth == 0: break
            i += 1
        raw = txt[start:i+1]
        name = m.group(1)
        pref = raw.replace(f'(symbol "{name}"', f'(symbol "PA_HEX37:{name}"', 1)
        pins = {}
        for pm in re.finditer(
            r'\(pin (\S+) line \(at ([-\d.]+) ([-\d.]+) ([-\d.]+)\).*?\(name "([^"]+)".*?\(number "([^"]+)"', raw):
            pt, px, py, ang, pn, num = pm.groups()
            pins[num] = (float(px), float(py), int(float(ang)), pn, pt)
        blocks[name] = (pref, pins)
        pos = i + 1
    return blocks

def u() -> str: return str(uuid.uuid4())

class Sheet:
    def __init__(self, proj: str, root_uuid: str, sheet_uuid: str, lib: dict, paper="A3", page="1"):
        self.proj, self.root_u, self.sheet_u, self.lib = proj, root_uuid, sheet_uuid, lib
        self.paper, self.page = paper, page
        self.path = f"/{root_uuid}" if sheet_uuid == root_uuid else f"/{root_uuid}/{sheet_uuid}"
        self.used_syms, self.items = set(), []

    def add_sym(self, name: str, ref: str, val: str, x: float, y: float, fp: str = None, pin_nets: dict = None):
        self.used_syms.add(name)
        raw, pins = self.lib[name]
        if fp is None:
            fm = re.search(r'\(property "Footprint" "([^"]*)"', raw)
            fp = fm.group(1) if fm else ""
        in_bom = "no" if name == "PWR_FLAG" else "yes"
        on_brd = "no" if name == "PWR_FLAG" else "yes"
        lines = [
            f'  (symbol (lib_id "PA_HEX37:{name}") (at {x:.2f} {y:.2f} 0) (unit 1)',
            f'    (exclude_from_sim no) (in_bom {in_bom}) (on_board {on_brd}) (dnp no) (uuid "{u()}")',
            f'    (property "Reference" "{ref}" (at {x:.2f} {y-4.0:.2f} 0) (effects (font (size 1.0 1.0))))',
            f'    (property "Value" "{val}" (at {x:.2f} {y+4.0:.2f} 0) (effects (font (size 1.0 1.0))))',
            f'    (property "Footprint" "{fp}" (at {x:.2f} {y+6.0:.2f} 0) (effects (font (size 0.8 0.8)) (hide yes)))',
        ]
        for num in pins:
            lines.append(f'    (pin "{num}" (uuid "{u()}"))')
        lines.append(f'    (instances (project "{self.proj}" (path "{self.path}" (reference "{ref}") (unit 1))))\n  )')
        self.items.append("\n".join(lines))

        if pin_nets:
            for num, (px, py, ang, _, _) in pins.items():
                sx, sy = round(x + px, 2), round(y - py, 2) # KiCad sym Y-up -> sch Y-down
                net = pin_nets.get(num)
                if net is None or net == "NC":
                    self.items.append(f'  (no_connect (at {sx:.2f} {sy:.2f}) (uuid "{u()}"))')
                else:
                    if name == "PWR_FLAG":
                        self.add_glabel(net, sx, sy, 0)
                    else:
                        dx = -5.08 if ang == 0 else 5.08
                        self.add_wire(sx, sy, round(sx + dx, 2), sy)
                        self.add_glabel(net, round(sx + dx, 2), sy, 180 if dx < 0 else 0)

    def add_wire(self, x1, y1, x2, y2):
        self.items.append(f'  (wire (pts (xy {x1:.2f} {y1:.2f}) (xy {x2:.2f} {y2:.2f})) (stroke (width 0) (type default)) (uuid "{u()}"))')

    def add_glabel(self, name: str, x: float, y: float, ang: int):
        just = "right" if ang == 180 else "left"
        self.items.append(
            f'  (global_label "{name}" (shape bidirectional) (at {x:.2f} {y:.2f} {ang}) (fields_autoplaced yes)\n'
            f'    (effects (font (size 0.9 0.9)) (justify {just})) (uuid "{u()}"))')

    def add_child_sheet(self, title: str, fname: str, x: float, y: float, suuid: str, page: str):
        self.items.append(
            f'  (sheet (at {x:.2f} {y:.2f}) (size 55.88 17.78) (fields_autoplaced yes)\n'
            f'    (stroke (width 0.1524) (type solid)) (fill (color 0 0 0 0.0000)) (uuid "{suuid}")\n'
            f'    (property "Sheetname" "{title}" (at {x:.2f} {y-1.27:.2f} 0) (effects (font (size 1.27 1.27)) (justify left bottom)))\n'
            f'    (property "Sheetfile" "{fname}" (at {x:.2f} {y+19.05:.2f} 0) (effects (font (size 1.1 1.1)) (justify left top)))\n'
            f'    (instances (project "{self.proj}" (path "{self.path}" (page "{page}"))))\n  )')

    def save(self, out_path: Path):
        lsym = "\n".join(self.lib[n][0] for n in sorted(self.used_syms))
        txt = (f'(kicad_sch\n  (version 20250114)\n  (generator "pa_hex37")\n  (generator_version "1.0")\n'
               f'  (uuid "{self.sheet_u}")\n  (paper "{self.paper}")\n  (lib_symbols\n{lsym}\n  )\n'
               + "\n".join(self.items) +
               f'\n  (sheet_instances (path "/" (page "{self.page}")))\n)\n')
        out_path.write_text(txt, encoding="utf-8")

def write_project(path: Path):
    pro = {"meta": {"filename": path.name, "version": 1}, "erc": {"rule_severities": {"pin_not_driven": "error"}}}
    path.write_text(json.dumps(pro, indent=2), encoding="utf-8")
