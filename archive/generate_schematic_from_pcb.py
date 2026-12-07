import os
import sys
import re
import json
import uuid
import shutil
from datetime import datetime
import pcbnew

# =============================================================================
# PHONIC AEGIS — PCB-to-Schematic Generator & Parity Linker (KiCad 7 / 8 / 9)
# Reads all footprints, values, FPIDs, pads, and nets from the active .kicad_pcb,
# writes a fully wired, block-organized <board_name>.kicad_sch, and links every
# PCB footprint UUID path for 0 [extra_footprint] / 0 parity warnings in DRC.
# =============================================================================

GRID = 2.54  # 100 mil standard KiCad schematic grid (mm)
PIN_LEN = 2.54
STUB_LEN = 5.08


def snap(val):
    return round(round(float(val) / GRID) * GRID, 4)


def fmt(val):
    s = f"{float(val):.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def esc(text):
    return str(text).replace("\\", "\\\\").replace('"', '\\"').replace("\r", " ").replace("\n", " ")


def nat_pin_key(pin_num):
    m = re.fullmatch(r"(\d+)", pin_num)
    if m:
        return (0, int(m.group(1)), pin_num)
    m2 = re.fullmatch(r"([A-Za-z]+)(\d+)", pin_num)
    if m2:
        return (1, m2.group(1), int(m2.group(2)))
    return (2, pin_num, 0)


def get_fp_fpid_str(fp):
    try:
        fpid = fp.GetFPID()
        lib = str(fpid.GetLibNickname())
        item = str(fpid.GetLibItemName())
        if lib and item:
            return f"{lib}:{item}"
        return item or lib
    except Exception:
        if hasattr(fp, "GetFPIDAsString"):
            return str(fp.GetFPIDAsString())
        return ""


def link_footprint_to_symbol(fp, sym_uuid, sch_basename):
    """Links PCB footprint to the root-sheet schematic symbol UUID for DRC parity."""
    fp.SetPath(pcbnew.KIID_PATH("/" + sym_uuid))
    for key, val in (("Sheetname", "/"), ("Sheetfile", sch_basename)):
        try:
            if hasattr(fp, "SetProperty"):
                fp.SetProperty(key, val)
            elif hasattr(fp, "SetField"):
                fp.SetField(key, val)
        except Exception:
            pass


def extract_components(board):
    """Extracts all footprints, exact values, FPIDs, and deduplicated electrical pins."""
    comps = {}
    for fp in board.GetFootprints():
        ref = fp.GetReference().strip()
        val = fp.GetValue()
        fpid = get_fp_fpid_str(fp)

        pin_map = {}
        for pad in fp.Pads():
            pnum = pad.GetNumber().strip()
            nc = pad.GetNetCode()
            net_name = pad.GetNetname() if nc != 0 else ""
            # Skip mechanical / NPTH pads with no pin number and no net
            if not pnum and not net_name:
                continue
            if not pnum:
                pnum = "MP"
            if pnum not in pin_map:
                pin_map[pnum] = net_name
            elif not pin_map[pnum] and net_name:
                pin_map[pnum] = net_name

        pins = [(pnum, pin_map[pnum]) for pnum in sorted(pin_map.keys(), key=nat_pin_key)]
        comps[ref] = {
            "ref": ref,
            "value": val,
            "fpid": fpid,
            "pins": pins,
            "fp": fp,
            "uuid": str(uuid.uuid4()),
        }
    return comps


def clean_pin_display_name(pnum, net_name, is_two_pin):
    if is_two_pin:
        return "~"
    if not net_name:
        return f"NC_{pnum}"
    lbl = net_name.lstrip("/")
    if len(lbl) > 14:
        lbl = lbl[:14]
    return lbl


def build_symbol_geometry(comp):
    """
    Computes grid-aligned symbol-space (+Y UP) geometry for one component.
    Returns dict with sym_name, half_w, y_top, y_bot, pin_defs.
    """
    ref = comp["ref"]
    pins = comp["pins"]
    n_pins = len(pins)
    safe_sym = re.sub(r"[^A-Za-z0-9_]", "_", ref)
    sym_name = f"SYM_{safe_sym}"

    if n_pins <= 2:
        left_pins = pins[:1]
        right_pins = pins[1:2]
        half_w = 5.08
        is_two_pin = True
    elif ref == "J_MCU_L":
        left_pins = pins
        right_pins = []
        half_w = 10.16
        is_two_pin = False
    elif ref == "J_MCU_R":
        left_pins = []
        right_pins = pins
        half_w = 10.16
        is_two_pin = False
    elif ref.startswith("J_"):
        left_pins = []
        right_pins = pins
        half_w = 10.16
        is_two_pin = False
    else:
        split = (n_pins + 1) // 2
        left_pins = pins[:split]
        right_pins = pins[split:]
        half_w = 15.24
        is_two_pin = False

    n_rows = max(1, len(left_pins), len(right_pins))
    top_y = ((n_rows - 1) // 2) * GRID
    bot_y = top_y - (n_rows - 1) * GRID
    y_top = top_y + GRID
    y_bot = bot_y - GRID

    pin_defs = []
    for idx, (pnum, net_name) in enumerate(left_pins):
        py = round(top_y - idx * GRID, 4)
        px = round(-(half_w + PIN_LEN), 4)
        pin_defs.append({
            "num": pnum,
            "net": net_name,
            "name": clean_pin_display_name(pnum, net_name, is_two_pin),
            "side": "L",
            "px": px,
            "py": py,
            "angle": 0,
        })

    for idx, (pnum, net_name) in enumerate(right_pins):
        py = round(top_y - idx * GRID, 4)
        px = round(half_w + PIN_LEN, 4)
        pin_defs.append({
            "num": pnum,
            "net": net_name,
            "name": clean_pin_display_name(pnum, net_name, is_two_pin),
            "side": "R",
            "px": px,
            "py": py,
            "angle": 180,
        })

    return {
        "sym_name": sym_name,
        "lib_id": f"PhonicAegis:{sym_name}",
        "half_w": half_w,
        "y_top": y_top,
        "y_bot": y_bot,
        "is_two_pin": is_two_pin,
        "pin_defs": pin_defs,
    }


def plan_schematic_layout(comps):
    """
    Assigns grid-aligned (x, y) sheet coordinates on an A1 landscape sheet
    (841 x 594 mm) organized into 5 clear functional blocks with zero overlap.
    """
    pos = {}
    frames = []

    def put(ref, x, y):
        if ref in comps and ref not in pos:
            pos[ref] = (snap(x), snap(y))

    # -------------------------------------------------------------------------
    # BLOCK 1: 4x8 Ultrasonic Phased Array (TCT1..TCT32)
    # -------------------------------------------------------------------------
    frames.append(("BLOCK 1: 4x8 ULTRASONIC PHASED ARRAY (40 kHz)", 25.4, 30.48, 528.32, 144.78))
    for r in range(4):
        for c in range(8):
            ref = f"TCT{r * 8 + c + 1}"
            put(ref, 63.50 + c * 60.96, 53.34 + r * 25.40)

    # -------------------------------------------------------------------------
    # BLOCK 2: 8-Channel Gate Drivers, Blocking Caps & LC Damping
    # -------------------------------------------------------------------------
    frames.append(("BLOCK 2: 8-CHANNEL GATE DRIVERS & LC DAMPING", 25.4, 154.94, 528.32, 330.20))
    for idx in range(1, 5):
        ch_a = (idx - 1) * 2
        ch_b = ch_a + 1
        bx = 63.50 + (idx - 1) * 121.92
        put(f"R_DMP{ch_a}", bx, 175.26)
        put(f"R_DMP{ch_b}", bx + 60.96, 175.26)
        put(f"C_BLK{ch_a}", bx, 200.66)
        put(f"C_BLK{ch_b}", bx + 60.96, 200.66)
        put(f"CB_DRV{idx}", bx, 236.22)
        put(f"CH_DRV{idx}", bx, 261.62)
        put(f"U_DRV{idx}", bx + 60.96, 248.92)
        put(f"R_PWM{ch_a}", bx, 304.80)
        put(f"R_PWM{ch_b}", bx + 60.96, 304.80)

    # -------------------------------------------------------------------------
    # BLOCK 3: Power Supply (12V Input & 5V Buck Stage)
    # -------------------------------------------------------------------------
    frames.append(("BLOCK 3: POWER SUPPLY (12V / 5V)", 25.4, 342.90, 312.42, 533.40))
    put("J_PWR", 96.52, 381.00)
    put("CB_PWR12", 96.52, 444.50)
    put("CH_PWR12", 96.52, 482.60)
    put("U_BUCK", 228.60, 393.70)
    put("CB_PWR5", 228.60, 457.20)
    put("CH_PWR5", 228.60, 495.30)

    # -------------------------------------------------------------------------
    # BLOCK 4: MCU Headers, I2S Termination & Audio Codec / Amp
    # -------------------------------------------------------------------------
    frames.append(("BLOCK 4: MCU DEVKIT HEADERS, I2S & AUDIO", 543.56, 30.48, 817.88, 330.20))
    put("J_MCU_L", 640.08, 109.22)
    put("J_MCU_R", 716.28, 109.22)

    put("CB_MCU33", 589.28, 198.12)
    put("CH_MCU33", 652.78, 198.12)
    put("R_MCLK", 716.28, 198.12)
    put("R_BCLK", 622.30, 223.52)
    put("R_LRCK", 716.28, 223.52)

    put("U_PCM1808", 614.68, 279.40)
    put("U_MAX98357A", 746.76, 279.40)

    # -------------------------------------------------------------------------
    # BLOCK 5: Environmental Sensor & Isolated Analog Front-End (AFE)
    # -------------------------------------------------------------------------
    frames.append(("BLOCK 5: ENVIRONMENTAL SENSOR & ANALOG FRONT-END (AFE)", 327.66, 342.90, 817.88, 533.40))
    for i, ref in enumerate(("U_BME680", "R_PU1", "R_PU2", "J_PIEZO", "J_AMB_MIC")):
        put(ref, 386.08 + i * 91.44, 378.46)

    for i, ref in enumerate(("CB_AFE", "CH_AFE", "R_B1", "R_B2", "C_HP1", "C_HP2")):
        put(ref, 373.38 + i * 76.20, 434.34)

    for i, ref in enumerate(("R_FB1", "R_FB2", "U_AFE", "R_IN1", "R_IN2")):
        put(ref, 386.08 + i * 91.44, 492.76)

    # Fallback placement for any unexpected additional footprints
    extras = sorted(r for r in comps.keys() if r not in pos)
    for idx, ref in enumerate(extras):
        col = idx % 6
        row = idx // 6
        put(ref, 63.50 + col * 81.28, 551.18 + row * 25.40)

    return pos, frames


def render_lib_symbol(comp, geom):
    ref_prefix = re.match(r"([A-Za-z_]+)", comp["ref"])
    ref_prefix = ref_prefix.group(1) if ref_prefix else "U"
    sym_name = geom["sym_name"]
    lib_id = geom["lib_id"]
    hw = geom["half_w"]
    yt = geom["y_top"]
    yb = geom["y_bot"]
    hide_names = " (hide yes)" if geom["is_two_pin"] else ""

    lines = [
        f'    (symbol "{esc(lib_id)}"',
        f'      (pin_names (offset 1.016){hide_names})',
        '      (exclude_from_sim no)',
        '      (in_bom yes)',
        '      (on_board yes)',
        f'      (property "Reference" "{esc(ref_prefix)}" (at 0 {fmt(yt + 1.905)} 0)',
        '        (effects (font (size 1.27 1.27)))',
        '      )',
        f'      (property "Value" "{esc(comp["value"] or comp["ref"])}" (at 0 {fmt(yb - 1.905)} 0)',
        '        (effects (font (size 1.27 1.27)))',
        '      )',
        '      (property "Footprint" "" (at 0 0 0)',
        '        (effects (font (size 1.27 1.27)) (hide yes))',
        '      )',
        '      (property "Datasheet" "~" (at 0 0 0)',
        '        (effects (font (size 1.27 1.27)) (hide yes))',
        '      )',
        f'      (symbol "{esc(sym_name)}_0_1"',
        f'        (rectangle (start {fmt(-hw)} {fmt(yt)}) (end {fmt(hw)} {fmt(yb)})',
        '          (stroke (width 0.254) (type default))',
        '          (fill (type background))',
        '        )',
        '      )',
        f'      (symbol "{esc(sym_name)}_1_1"',
    ]

    for p in geom["pin_defs"]:
        lines.extend([
            f'        (pin passive line (at {fmt(p["px"])} {fmt(p["py"])} {p["angle"]}) (length {fmt(PIN_LEN)})',
            f'          (name "{esc(p["name"])}" (effects (font (size 1.016 1.016))))',
            f'          (number "{esc(p["num"])}" (effects (font (size 1.016 1.016))))',
            '        )',
        ])

    lines.extend([
        '      )',
        '    )',
    ])
    return "\n".join(lines)


def render_placed_symbol_and_wiring(comp, geom, sx, sy, root_uuid, proj_name):
    yt = geom["y_top"]
    yb = geom["y_bot"]

    # Convert symbol-space (+Y up) label offsets to sheet-space (+Y down)
    ref_y = sy - (yt + 1.905)
    val_y = sy - (yb - 1.905)

    sym_lines = [
        '  (symbol',
        f'    (lib_id "{esc(geom["lib_id"])}")',
        f'    (at {fmt(sx)} {fmt(sy)} 0)',
        '    (unit 1)',
        '    (exclude_from_sim no)',
        '    (in_bom yes)',
        '    (on_board yes)',
        '    (dnp no)',
        f'    (uuid "{comp["uuid"]}")',
        f'    (property "Reference" "{esc(comp["ref"])}" (at {fmt(sx)} {fmt(ref_y)} 0)',
        '      (effects (font (size 1.27 1.27)))',
        '    )',
        f'    (property "Value" "{esc(comp["value"])}" (at {fmt(sx)} {fmt(val_y)} 0)',
        '      (effects (font (size 1.27 1.27)))',
        '    )',
        f'    (property "Footprint" "{esc(comp["fpid"])}" (at {fmt(sx)} {fmt(sy)} 0)',
        '      (effects (font (size 1.27 1.27)) (hide yes))',
        '    )',
        f'    (property "Datasheet" "~" (at {fmt(sx)} {fmt(sy)} 0)',
        '      (effects (font (size 1.27 1.27)) (hide yes))',
        '    )',
    ]

    for p in geom["pin_defs"]:
        sym_lines.append(f'    (pin "{esc(p["num"])}" (uuid "{uuid.uuid4()}"))')

    sym_lines.extend([
        '    (instances',
        f'      (project "{esc(proj_name)}"',
        f'        (path "/{root_uuid}"',
        f'          (reference "{esc(comp["ref"])}")',
        '          (unit 1)',
        '        )',
        '      )',
        '    )',
        '  )',
    ])

    wire_lines = []
    label_lines = []
    nc_lines = []

    for p in geom["pin_defs"]:
        tip_x = round(sx + p["px"], 4)
        tip_y = round(sy - p["py"], 4)
        net = p["net"]

        if not net or net.startswith("unconnected-"):
            nc_lines.append(f'  (no_connect (at {fmt(tip_x)} {fmt(tip_y)}) (uuid "{uuid.uuid4()}"))')
            continue

        if p["side"] == "L":
            end_x = round(tip_x - STUB_LEN, 4)
            g_angle = 180
            justify = "right"
        else:
            end_x = round(tip_x + STUB_LEN, 4)
            g_angle = 0
            justify = "left"

        wire_lines.extend([
            f'  (wire (pts (xy {fmt(tip_x)} {fmt(tip_y)}) (xy {fmt(end_x)} {fmt(tip_y)}))',
            '    (stroke (width 0) (type default))',
            f'    (uuid "{uuid.uuid4()}")',
            '  )',
        ])

        # Root-sheet local label produces "/NET"; global_label produces "NET" verbatim.
        if net.startswith("/") and "/" not in net[1:]:
            local_name = net[1:]
            label_lines.extend([
                f'  (label "{esc(local_name)}" (at {fmt(end_x)} {fmt(tip_y)} 0) (fields_autoplaced yes)',
                f'    (effects (font (size 1.016 1.016)) (justify {justify} bottom))',
                f'    (uuid "{uuid.uuid4()}")',
                '  )',
            ])
        else:
            label_lines.extend([
                f'  (global_label "{esc(net)}" (shape bidirectional) (at {fmt(end_x)} {fmt(tip_y)} {g_angle}) (fields_autoplaced yes)',
                f'    (effects (font (size 1.016 1.016)) (justify {justify}))',
                f'    (uuid "{uuid.uuid4()}")',
                f'    (property "Intersheetrefs" "${{INTERSHEET_REFS}}" (at {fmt(end_x)} {fmt(tip_y)} 0)',
                '      (effects (font (size 1.27 1.27)) (hide yes))',
                '    )',
                '  )',
            ])

    return "\n".join(sym_lines), wire_lines, label_lines, nc_lines


def render_section_frames(frames):
    out = []
    for title, x0, y0, x1, y1 in frames:
        out.extend([
            f'  (rectangle (start {fmt(x0)} {fmt(y0)}) (end {fmt(x1)} {fmt(y1)})',
            '    (stroke (width 0.254) (type dash) (color 70 110 175 1))',
            '    (fill (type none))',
            f'    (uuid "{uuid.uuid4()}")',
            '  )',
            f'  (text "{esc(title)}" (exclude_from_sim no) (at {fmt(x0 + 2.54)} {fmt(y0 - 1.27)} 0)',
            '    (effects (font (size 3.048 3.048) bold) (justify left bottom))',
            f'    (uuid "{uuid.uuid4()}")',
            '  )',
        ])
    return out


def ensure_project_file(board_dir, proj_name):
    """Creates a minimal .kicad_pro ONLY if none exists (preserves existing DRC rules)."""
    pro_path = os.path.join(board_dir, f"{proj_name}.kicad_pro")
    if os.path.exists(pro_path):
        print(f"[Project] Existing project file preserved: {pro_path}")
        return

    other_pros = [f for f in os.listdir(board_dir) if f.endswith(".kicad_pro")]
    if other_pros:
        print(
            f"[Project WARNING] Found different .kicad_pro file(s): {other_pros}. "
            f"KiCad requires <name>.kicad_pro, <name>.kicad_sch, and <name>.kicad_pcb "
            f"to share the exact same base name ('{proj_name}')."
        )

    minimal_pro = {
        "meta": {"filename": f"{proj_name}.kicad_pro", "version": 1},
        "schematic": {"legacy_lib_dir": "", "legacy_lib_list": []},
        "sheets": [],
    }
    with open(pro_path, "w", encoding="utf-8") as f:
        json.dump(minimal_pro, f, indent=2)
    print(f"[Project] Created minimal project file: {pro_path}")


def generate_schematic_from_board(board):
    pcb_path = board.GetFileName()
    if not pcb_path:
        raise RuntimeError("Board has no filename. Save the .kicad_pcb first, then re-run.")

    board_dir = os.path.dirname(os.path.abspath(pcb_path))
    proj_name = os.path.splitext(os.path.basename(pcb_path))[0]
    sch_basename = f"{proj_name}.kicad_sch"
    sch_path = os.path.join(board_dir, sch_basename)

    comps = extract_components(board)
    pos_map, frames = plan_schematic_layout(comps)
    root_uuid = str(uuid.uuid4())

    lib_blocks = []
    sym_blocks = []
    all_wires = []
    all_labels = []
    all_ncs = []
    total_pins = 0
    unique_nets = set()

    for ref in sorted(comps.keys()):
        comp = comps[ref]
        geom = build_symbol_geometry(comp)
        sx, sy = pos_map[ref]

        # Link PCB footprint UUID path & sheet metadata to this symbol
        link_footprint_to_symbol(comp["fp"], comp["uuid"], sch_basename)

        lib_blocks.append(render_lib_symbol(comp, geom))
        sym_txt, wires, labels, ncs = render_placed_symbol_and_wiring(
            comp, geom, sx, sy, root_uuid, proj_name
        )
        sym_blocks.append(sym_txt)
        all_wires.extend(wires)
        all_labels.extend(labels)
        all_ncs.extend(ncs)

        total_pins += len(geom["pin_defs"])
        for p in geom["pin_defs"]:
            if p["net"]:
                unique_nets.add(p["net"])

    today = datetime.now().strftime("%Y-%m-%d")
    sch_sections = [
        "(kicad_sch",
        "  (version 20231120)",
        '  (generator "phonic_aegis_pcb2sch")',
        '  (generator_version "1.0")',
        f'  (uuid "{root_uuid}")',
        '  (paper "A1")',
        "  (title_block",
        f'    (title "{esc(proj_name)}")',
        f'    (date "{today}")',
        '    (rev "v4.5")',
        '    (comment 1 "Auto-generated from routed PCB for 100% Schematic-PCB Parity")',
        "  )",
        "  (lib_symbols",
        "\n".join(lib_blocks),
        "  )",
    ]
    sch_sections.extend(render_section_frames(frames))
    sch_sections.extend(all_wires)
    sch_sections.extend(all_labels)
    sch_sections.extend(all_ncs)
    sch_sections.extend(sym_blocks)
    sch_sections.extend([
        "  (sheet_instances",
        '    (path "/"',
        '      (page "1")',
        "    )",
        "  )",
        ")",
    ])

    if os.path.exists(sch_path):
        bak_path = sch_path + ".bak"
        shutil.copy2(sch_path, bak_path)
        print(f"[Backup] Saved previous schematic to: {bak_path}")

    with open(sch_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(sch_sections) + "\n")

    ensure_project_file(board_dir, proj_name)

    print(
        f"[Schematic] Generated {sch_path}\n"
        f"            Symbols linked: {len(comps)} | Electrical pins: {total_pins} | "
        f"Unique nets: {len(unique_nets)}"
    )
    return sch_path


def main():
    board = None
    try:
        board = pcbnew.GetBoard()
    except Exception:
        board = None

    if board is not None and board.GetFileName():
        sch_path = generate_schematic_from_board(board)
        try:
            pcbnew.Refresh()
        except Exception:
            pass
        print(
            "[GUI] Done!\n"
            "  1. Press Ctrl+S in PCB Editor to save the linked footprint UUIDs.\n"
            f"  2. Open '{os.path.basename(sch_path)}' in Schematic Editor and press Ctrl+S.\n"
            "  3. Re-run DRC in PCB Editor (with Schematic Parity enabled) -> 0 errors, 0 warnings."
        )
        return

    # Standalone CLI mode: python generate_schematic_from_pcb.py phonic_aegis_v4_1.kicad_pcb
    if len(sys.argv) < 2:
        print("Usage: python generate_schematic_from_pcb.py <board.kicad_pcb>")
        sys.exit(1)

    in_path = os.path.abspath(sys.argv[1])
    board = pcbnew.LoadBoard(in_path)
    generate_schematic_from_board(board)
    pcbnew.SaveBoard(in_path, board)
    print(f"[CLI] Saved UUID-linked PCB to: {in_path}")


if __name__ in ("__main__", "builtins"):
    main()