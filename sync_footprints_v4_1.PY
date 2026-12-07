#!/usr/bin/env python3
"""
sync_footprints_v4_1.py
Surgically updates footprints in phonic_aegis_v4_1.kicad_pcb from the local
KiCad footprint libraries to clear all [lib_footprint_mismatch] DRC warnings
without disturbing routing, nets, placement, or silkscreen clearances.

Compatible with KiCad 7 / 8 / 9 / 10 (standalone CLI or KiCad Scripting Console).
"""

import argparse
import glob
import math
import os
import re
import shutil
import subprocess
import sys
import pcbnew


DEFAULT_PCB = "phonic_aegis_v4_1.kicad_pcb"

# Set to True to keep your existing DRC-clean Reference/Value positions & sizes.
PRESERVE_TEXT_STYLE = True

# Abort replacing a specific footprint if its pad-number set differs from library.
REQUIRE_EXACT_PAD_NUMBERS = True


# =============================================================================
# KICAD LIBRARY DISCOVERY (fp-lib-table + standard install paths)
# =============================================================================

def _expand_kicad_vars(uri, prj_dir, default_fp_dir):
    """Expands ${KICAD*_FOOTPRINT_DIR}, ${KISYSMOD}, ${KIPRJMOD}, and env vars."""
    def repl(match):
        var = match.group(1)
        if var == "KIPRJMOD":
            return prj_dir
        if var in os.environ and os.environ[var]:
            return os.environ[var]
        if re.match(r"^KICAD\d+_FOOTPRINT_DIR$", var) or var == "KISYSMOD":
            return default_fp_dir or ""
        return match.group(0)

    expanded = re.sub(r"\$\{([^}]+)\}", repl, uri)
    return os.path.normpath(os.path.expandvars(os.path.expanduser(expanded)))


def find_default_footprint_dir():
    """Finds KiCad's installed standard footprints directory across OSes."""
    env_keys = (
        "KICAD10_FOOTPRINT_DIR",
        "KICAD9_FOOTPRINT_DIR",
        "KICAD8_FOOTPRINT_DIR",
        "KICAD7_FOOTPRINT_DIR",
        "KISYSMOD",
    )
    for k in env_keys:
        v = os.environ.get(k)
        if v and os.path.isdir(v):
            return os.path.normpath(v)

    candidates = []

    # Derive from pcbnew's own installation path (most reliable with bundled Python)
    pcbnew_dir = os.path.dirname(os.path.abspath(pcbnew.__file__))
    cur = pcbnew_dir
    for _ in range(6):
        candidates.append(os.path.join(cur, "share", "kicad", "footprints"))
        candidates.append(os.path.join(cur, "SharedSupport", "footprints"))
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent

    # Standard OS install locations
    for ver in ("10.0", "9.0", "8.0", "7.0", ""):
        if os.name == "nt":
            for prog in (
                os.environ.get("ProgramFiles", r"C:\Program Files"),
                os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs"),
            ):
                if prog:
                    base = os.path.join(prog, "KiCad", ver) if ver else os.path.join(prog, "KiCad")
                    candidates.append(os.path.join(base, "share", "kicad", "footprints"))
        elif sys.platform == "darwin":
            candidates.append("/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints")
        else:
            candidates.extend([
                "/usr/share/kicad/footprints",
                "/usr/local/share/kicad/footprints",
                "/app/share/kicad/footprints",
            ])

    for path in candidates:
        if os.path.isdir(path) and glob.glob(os.path.join(path, "*.pretty")):
            return os.path.normpath(path)
    return None


def _parse_fp_lib_table(table_path, prj_dir, default_fp_dir):
    """Parses a KiCad fp-lib-table S-expression file into {nickname: dir_path}."""
    libs = {}
    if not os.path.isfile(table_path):
        return libs
    try:
        with open(table_path, "r", encoding="utf-8", errors="ignore") as f:
            text = f.read()
    except OSError:
        return libs

    # Match (lib (name "...") ... (uri "...") ...)
    entry_re = re.compile(
        r'\(lib\s+.*?\(name\s+"([^"]+)"\).*?\(uri\s+"([^"]+)"\)',
        re.DOTALL,
    )
    for m in entry_re.finditer(text):
        nick, uri = m.group(1), m.group(2)
        resolved = _expand_kicad_vars(uri, prj_dir, default_fp_dir)
        if os.path.isdir(resolved):
            libs[nick] = resolved
    return libs


def build_library_map(prj_dir, extra_fp_dir=None):
    """Builds {lib_nickname: /path/to/Lib.pretty} from tables + standard folders."""
    default_fp_dir = extra_fp_dir or find_default_footprint_dir()
    lib_map = {}

    # 1. Index all *.pretty folders in the discovered KiCad footprint directory
    if default_fp_dir and os.path.isdir(default_fp_dir):
        for pretty in glob.glob(os.path.join(default_fp_dir, "*.pretty")):
            if os.path.isdir(pretty):
                nick = os.path.splitext(os.path.basename(pretty))[0]
                lib_map[nick] = os.path.normpath(pretty)

    # 2. Overlay global user fp-lib-table (oldest -> newest so newest wins)
    table_paths = []
    for ver in ("7.0", "8.0", "9.0", "10.0"):
        if os.name == "nt":
            appdata = os.environ.get("APPDATA", "")
            if appdata:
                table_paths.append(os.path.join(appdata, "kicad", ver, "fp-lib-table"))
        elif sys.platform == "darwin":
            table_paths.append(
                os.path.expanduser(f"~/Library/Preferences/kicad/{ver}/fp-lib-table")
            )
        else:
            table_paths.append(os.path.expanduser(f"~/.config/kicad/{ver}/fp-lib-table"))

    # 3. Overlay project-local fp-lib-table last (highest priority)
    table_paths.append(os.path.join(prj_dir, "fp-lib-table"))

    for tp in table_paths:
        lib_map.update(_parse_fp_lib_table(tp, prj_dir, default_fp_dir))

    return lib_map, default_fp_dir


# =============================================================================
# FOOTPRINT STATE CAPTURE & RESTORATION
# =============================================================================

def _capture_text_state(txt):
    state = {
        "text": txt.GetText(),
        "pos": pcbnew.VECTOR2I(txt.GetPosition().x, txt.GetPosition().y),
        "visible": txt.IsVisible(),
        "layer": txt.GetLayer(),
    }
    if hasattr(txt, "GetTextAngle"):
        state["angle"] = txt.GetTextAngle()
    if hasattr(txt, "GetTextSize"):
        sz = txt.GetTextSize()
        state["size"] = pcbnew.VECTOR2I(sz.x, sz.y)
    if hasattr(txt, "GetTextThickness"):
        state["thickness"] = txt.GetTextThickness()
    if hasattr(txt, "IsKeepUpright"):
        state["keep_upright"] = txt.IsKeepUpright()
    if hasattr(txt, "GetHorizJustify"):
        state["h_just"] = txt.GetHorizJustify()
    if hasattr(txt, "GetVertJustify"):
        state["v_just"] = txt.GetVertJustify()
    return state


def _apply_text_state(txt, state, apply_style=True):
    txt.SetText(state["text"])
    if not apply_style:
        return
    txt.SetPosition(state["pos"])
    txt.SetVisible(state["visible"])
    txt.SetLayer(state["layer"])
    if "angle" in state and hasattr(txt, "SetTextAngle"):
        txt.SetTextAngle(state["angle"])
    if "size" in state and hasattr(txt, "SetTextSize"):
        txt.SetTextSize(state["size"])
    if "thickness" in state and hasattr(txt, "SetTextThickness"):
        txt.SetTextThickness(state["thickness"])
    if "keep_upright" in state and hasattr(txt, "SetKeepUpright"):
        txt.SetKeepUpright(state["keep_upright"])
    if "h_just" in state and hasattr(txt, "SetHorizJustify"):
        txt.SetHorizJustify(state["h_just"])
    if "v_just" in state and hasattr(txt, "SetVertJustify"):
        txt.SetVertJustify(state["v_just"])


def _capture_custom_fields(fp):
    """Captures user/schematic fields (Datasheet, MPN, etc.) without overwriting library metadata."""
    skip = {"Reference", "Value", "Footprint", "Description"}
    fields = {}
    if hasattr(fp, "GetFields"):
        for fld in fp.GetFields():
            name = str(fld.GetName())
            if name not in skip:
                fields[name] = str(fld.GetText())
    elif hasattr(fp, "GetProperties"):
        for k, v in fp.GetProperties().items():
            if str(k) not in skip:
                fields[str(k)] = str(v)
    return fields


def _apply_custom_fields(fp, fields):
    for name, val in fields.items():
        if not val:
            continue
        if hasattr(fp, "SetField"):
            fp.SetField(name, val)
        elif hasattr(fp, "SetProperty"):
            fp.SetProperty(name, val)


def _place_and_match_pads(new_fp, old_pos, old_orient, was_flipped, old_pads_info):
    """
    Places new_fp at the exact position/side/rotation of the old footprint,
    testing both flip axes for B.Cu footprints so pad coordinates align to ~0 mm.
    Returns (pad_assignments, max_shift_mm).
    """
    def compute_matching(fp_obj):
        remaining = list(old_pads_info)
        assignments = []
        max_shift = 0.0
        for npad in fp_obj.Pads():
            num = str(npad.GetNumber())
            npos = npad.GetPosition()
            nx, ny = pcbnew.ToMM(npos.x), pcbnew.ToMM(npos.y)

            best_idx = None
            best_d = 1e18
            for idx, (onum, ox, oy, onet) in enumerate(remaining):
                if onum != num:
                    continue
                d = math.hypot(nx - ox, ny - oy)
                if d < best_d:
                    best_d = d
                    best_idx = idx

            if best_idx is None:
                return None, 1e18

            _, _, _, onet = remaining.pop(best_idx)
            assignments.append((npad, onet))
            max_shift = max(max_shift, best_d)
        return assignments, max_shift

    if not was_flipped:
        new_fp.SetPosition(old_pos)
        new_fp.SetOrientation(old_orient)
        new_fp.SetPosition(old_pos)
        return compute_matching(new_fp)

    # For B.Cu footprints, pick whichever Flip axis yields exact pad alignment
    best = (None, 1e18)
    chosen_lr = False
    for flip_lr in (False, True):
        # Reset to F.Cu orientation before testing
        if new_fp.IsFlipped():
            new_fp.Flip(old_pos, False)
        new_fp.SetPosition(old_pos)
        new_fp.SetOrientation(pcbnew.EDA_ANGLE(0, pcbnew.DEGREES_T))
        new_fp.Flip(old_pos, flip_lr)
        new_fp.SetOrientation(old_orient)
        new_fp.SetPosition(old_pos)
        assigns, shift = compute_matching(new_fp)
        if assigns is not None and shift < best[1]:
            best = (assigns, shift)
            chosen_lr = flip_lr

    # Ensure final state matches best flip axis
    if new_fp.IsFlipped():
        new_fp.Flip(old_pos, False)
    new_fp.SetPosition(old_pos)
    new_fp.SetOrientation(pcbnew.EDA_ANGLE(0, pcbnew.DEGREES_T))
    new_fp.Flip(old_pos, chosen_lr)
    new_fp.SetOrientation(old_orient)
    new_fp.SetPosition(old_pos)
    return compute_matching(new_fp)


# =============================================================================
# MAIN SYNC ENGINE
# =============================================================================

def sync_board_footprints(board, lib_map, only_libs=None):
    """
    Reloads every library-backed footprint from its .pretty folder in-place,
    preserving placement, orientation, pad nets, schematic links, and silkscreen.
    """
    updated = 0
    skipped_missing_lib = []
    skipped_pad_mismatch = []
    shift_warnings = []

    # Snapshot list before mutating board
    fps = list(board.GetFootprints())

    for old_fp in fps:
        ref = str(old_fp.GetReference())
        fpid = old_fp.GetFPID()
        lib_nick = str(fpid.GetLibNickname())
        fp_name = str(fpid.GetLibItemName())

        if only_libs and lib_nick not in only_libs:
            continue

        pretty_dir = lib_map.get(lib_nick)
        if not pretty_dir:
            skipped_missing_lib.append(f"{ref} ({lib_nick}:{fp_name})")
            continue

        mod_file = os.path.join(pretty_dir, f"{fp_name}.kicad_mod")
        if not os.path.isfile(mod_file):
            skipped_missing_lib.append(f"{ref} ({lib_nick}:{fp_name})")
            continue

        new_fp = pcbnew.FootprintLoad(pretty_dir, fp_name)
        if new_fp is None:
            skipped_missing_lib.append(f"{ref} ({lib_nick}:{fp_name} - load failed)")
            continue

        # Safety check: verify pad-number set matches before replacing
        old_pad_nums = sorted(str(p.GetNumber()) for p in old_fp.Pads())
        new_pad_nums = sorted(str(p.GetNumber()) for p in new_fp.Pads())
        if REQUIRE_EXACT_PAD_NUMBERS and old_pad_nums != new_pad_nums:
            skipped_pad_mismatch.append(
                f"{ref} ({lib_nick}:{fp_name}): old={old_pad_nums} vs lib={new_pad_nums}"
            )
            continue

        # Capture existing instance state
        old_pos = pcbnew.VECTOR2I(old_fp.GetPosition().x, old_fp.GetPosition().y)
        old_orient = old_fp.GetOrientation()
        was_flipped = old_fp.IsFlipped()
        old_locked = old_fp.IsLocked() if hasattr(old_fp, "IsLocked") else False
        old_path = old_fp.GetPath() if hasattr(old_fp, "GetPath") else None
        old_ref_state = _capture_text_state(old_fp.Reference())
        old_val_state = _capture_text_state(old_fp.Value())
        old_fields = _capture_custom_fields(old_fp)

        old_pads_info = []
        for p in old_fp.Pads():
            pp = p.GetPosition()
            old_pads_info.append((
                str(p.GetNumber()),
                pcbnew.ToMM(pp.x),
                pcbnew.ToMM(pp.y),
                p.GetNetname(),
            ))

        # Align new footprint and verify pad matching before mutating board
        assignments, max_shift = _place_and_match_pads(
            new_fp, old_pos, old_orient, was_flipped, old_pads_info
        )
        if assignments is None:
            skipped_pad_mismatch.append(f"{ref} ({lib_nick}:{fp_name}): pad match failed")
            continue

        # Swap footprint cleanly on the board
        board.Remove(old_fp)
        board.Add(new_fp)

        # Restore exact LIB_ID (FootprintLoad leaves nickname blank!)
        new_fp.SetFPID(fpid)

        if old_path is not None and hasattr(new_fp, "SetPath"):
            new_fp.SetPath(old_path)
        if hasattr(new_fp, "SetLocked"):
            new_fp.SetLocked(old_locked)

        # Restore Reference, Value, silkscreen geometry, and custom fields
        _apply_text_state(new_fp.Reference(), old_ref_state, apply_style=PRESERVE_TEXT_STYLE)
        _apply_text_state(new_fp.Value(), old_val_state, apply_style=PRESERVE_TEXT_STYLE)
        _apply_custom_fields(new_fp, old_fields)

        # Re-assign pad nets from the board's net table
        for npad, net_name in assignments:
            if net_name:
                net_obj = board.FindNet(net_name)
                if net_obj is not None:
                    npad.SetNet(net_obj)

        if max_shift > 0.05:
            shift_warnings.append(f"{ref} ({lib_nick}:{fp_name}): max pad shift = {max_shift:.3f} mm")

        updated += 1

    # Rebuild connectivity & refill copper zones so reliefs match updated pads
    if hasattr(board, "BuildConnectivity"):
        board.BuildConnectivity()
    zones = board.Zones()
    if len(zones) > 0:
        pcbnew.ZONE_FILLER(board).Fill(zones)
        print(f"[Zones] Refilled {len(zones)} copper zone(s).")

    print(f"[Sync] Updated {updated} footprint(s) from local KiCad libraries.")
    if skipped_missing_lib:
        print(f"[Sync] Kept {len(skipped_missing_lib)} custom/unmatched footprint(s) unchanged:")
        for item in skipped_missing_lib[:12]:
            print(f"       - {item}")
        if len(skipped_missing_lib) > 12:
            print(f"       ... and {len(skipped_missing_lib) - 12} more")
    if skipped_pad_mismatch:
        print(f"[WARNING] Skipped {len(skipped_pad_mismatch)} footprint(s) due to pad mismatch:")
        for item in skipped_pad_mismatch:
            print(f"       - {item}")
    if shift_warnings:
        print(f"[WARNING] {len(shift_warnings)} footprint(s) had pad center shift > 0.05 mm:")
        for item in shift_warnings:
            print(f"       - {item}")

    return updated


def run_kicad_cli_drc(pcb_path):
    """Optionally runs kicad-cli DRC after saving to verify 0 violations."""
    cli = shutil.which("kicad-cli")
    if not cli and os.name == "nt":
        for ver in ("10.0", "9.0", "8.0", "7.0"):
            cand = os.path.join(
                os.environ.get("ProgramFiles", r"C:\Program Files"),
                "KiCad", ver, "bin", "kicad-cli.exe",
            )
            if os.path.isfile(cand):
                cli = cand
                break
    if not cli:
        print("[DRC] kicad-cli not found on PATH; run DRC inside KiCad PCB Editor to verify.")
        return

    out_rpt = os.path.splitext(pcb_path)[0] + "_drc_post_sync.rpt"
    cmd = [cli, "pcb", "drc", "--severity-all", "--output", out_rpt, pcb_path]
    print(f"[DRC] Running: {' '.join(cmd)}")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if os.path.isfile(out_rpt):
        with open(out_rpt, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith("** Found") or "[lib_footprint_mismatch]" in line:
                    print(f"  {line.rstrip()}")
        print(f"[DRC] Full report written to: {out_rpt}")
    elif proc.stderr:
        print(f"[DRC] kicad-cli output: {proc.stderr.strip()}")


def main():
    # Detect if executed inside KiCad PCB Editor's built-in Scripting Console
    in_gui = False
    try:
        gui_board = pcbnew.GetBoard()
        if gui_board is not None and gui_board.GetFileName():
            in_gui = True
    except Exception:
        gui_board = None

    if in_gui and len(sys.argv) <= 1:
        pcb_path = gui_board.GetFileName()
        prj_dir = os.path.dirname(os.path.abspath(pcb_path))
        lib_map, fp_dir = build_library_map(prj_dir)
        print(f"[GUI Mode] Board: {pcb_path}")
        print(f"[Libs] Indexed {len(lib_map)} libraries (default dir: {fp_dir})")
        sync_board_footprints(gui_board, lib_map)
        pcbnew.Refresh()
        print("[GUI Mode] Done! Save the board (Ctrl+S) and re-run DRC.")
        return

    parser = argparse.ArgumentParser(
        description="Sync KiCad PCB footprints from installed libraries to fix lib_footprint_mismatch."
    )
    parser.add_argument("pcb", nargs="?", default=DEFAULT_PCB, help="Path to .kicad_pcb file")
    parser.add_argument("--fp-dir", default=None, help="Optional path to KiCad footprints directory")
    parser.add_argument("--no-backup", action="store_true", help="Skip creating .bak backup")
    parser.add_argument("--no-drc", action="store_true", help="Skip running kicad-cli DRC verification")
    args = parser.parse_args()

    pcb_path = os.path.abspath(args.pcb)
    if not os.path.isfile(pcb_path):
        print(f"[ERROR] File not found: {pcb_path}")
        sys.exit(1)

    prj_dir = os.path.dirname(pcb_path)
    lib_map, fp_dir = build_library_map(prj_dir, extra_fp_dir=args.fp_dir)
    print(f"[Libs] Indexed {len(lib_map)} libraries (default dir: {fp_dir})")
    if not lib_map:
        print("[ERROR] Could not locate KiCad *.pretty footprint libraries. Pass --fp-dir <path>.")
        sys.exit(1)

    if not args.no_backup:
        bak_path = pcb_path + ".bak"
        shutil.copy2(pcb_path, bak_path)
        print(f"[Backup] Saved backup to: {bak_path}")

    board = pcbnew.LoadBoard(pcb_path)
    sync_board_footprints(board, lib_map)
    pcbnew.SaveBoard(pcb_path, board)
    print(f"[Saved] {pcb_path}")

    if not args.no_drc:
        run_kicad_cli_drc(pcb_path)


if __name__ == "__main__":
    main()