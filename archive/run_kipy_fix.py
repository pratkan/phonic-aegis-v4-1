import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

PRJ_DIR = Path(r"D:\CORTICAL EXOSLEEVE\CORTICAL EXOSLEEVE\phonic_aegis_v4_1")
SCH_PATH = PRJ_DIR / "phonic_aegis_v4_1.kicad_sch"
PCB_PATH = PRJ_DIR / "phonic_aegis_v4_1.kicad_pcb"

# PCB silkscreen Reference offsets (dx_mm, dy_mm) from each footprint's origin
# Clears all 12 [silk_overlap] warnings on U_DRV1..4, J_PWR1, and U_AFE1
PCB_REF_OFFSETS_MM = {
    "U_DRV1": (0.0, -4.8),
    "U_DRV2": (0.0, -4.8),
    "U_DRV3": (0.0, -4.8),
    "U_DRV4": (0.0, -4.8),
    "J_PWR1": (0.0, -5.2),
    "U_AFE1": (0.0, -3.2),
}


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


def fix_schematic_erc(sch_path: Path):
    text = sch_path.read_text(encoding="utf-8")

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

    exact_tips = {}
    for idx, (cx, cy) in sorted(rdmp_centers.items()):
        matched = [
            (min(x1, x2), max(x1, x2), y1)
            for (x1, y1), (x2, y2) in wires
            if abs(y1 - cy) < 0.05 and abs(y2 - cy) < 0.05 and cx - 0.1 <= min(x1, x2) and max(x1, x2) <= cx + 15.0
        ]
        if len(matched) != 1:
            raise RuntimeError(f"CH{idx} (R_DMP{idx+1}): expected 1 stub wire, found {matched}")
        exact_tips[idx] = (matched[0][1], matched[0][2])

    shutil.copy2(sch_path, sch_path.with_suffix(".kicad_sch.kipy_bak"))

    removals = []
    for kind in ("label", "global_label"):
        for start, end, blk in find_sexpr_blocks(text, kind):
            if re.match(rf'\({kind}\s+"LC_DMP_[0-7]"', blk):
                removals.append((start, end))
    for start, end in sorted(removals, reverse=True):
        text = text[:start] + text[end:]

    additions = []
    for idx in range(8):
        tx, ty = exact_tips[idx]
        additions.append(f'\t(no_connect (at {tx:g} {ty:g}) (uuid "{uuid.uuid4()}"))')
        additions.append(
            f'\t(text "LC_DMP_{idx}"\n'
            f'\t\t(exclude_from_sim no)\n'
            f'\t\t(at {tx + 1.27:g} {ty:g} 0)\n'
            f'\t\t(effects (font (size 1.27 1.27)) (justify left))\n'
            f'\t\t(uuid "{uuid.uuid4()}")\n'
            f'\t)'
        )

    last_paren = text.rfind(")")
    text = text[:last_paren] + "\n" + "\n".join(additions) + "\n)\n"
    sch_path.write_text(text, encoding="utf-8")
    print(f"[SCH] Terminated all 8 R_DMP stub endpoints in {sch_path.name}")


def fix_pcb_silk_via_kipy(pcb_path: Path):
    try:
        from kipy import KiCad
        from kipy.geometry import Vector2
        from kipy.util.units import from_mm, to_mm

        kicad = KiCad()
        board = kicad.get_board()
        print(f"[PCB/IPC] Connected to KiCad {kicad.get_version()} -> {board.name}")

        commit = board.begin_commit()
        moved = 0
        for fp in board.get_footprints():
            ref_field = fp.reference_field
            ref_name = ref_field.text.value
            if ref_name not in PCB_REF_OFFSETS_MM:
                continue

            dx_mm, dy_mm = PCB_REF_OFFSETS_MM[ref_name]
            fp_pos = fp.position
            new_pos = Vector2.from_xy(fp_pos.x + from_mm(dx_mm), fp_pos.y + from_mm(dy_mm))
            ref_field.position = new_pos
            board.update_items([fp])
            moved += 1
            print(f"[PCB/IPC] Moved {ref_name:7s} -> ({to_mm(new_pos.x):.2f}, {to_mm(new_pos.y):.2f}) mm")

        board.push_commit(commit, "Fix silkscreen reference overlaps via kipy")
        board.save()
        print(f"[PCB/IPC] Saved board ({moved} reference fields updated).")
        return
    except Exception as exc:
        print(f"[PCB/IPC] IPC unavailable ({exc}); applying direct S-expression fallback...")

    # Direct S-expression fallback when PCB Editor IPC server is not running
    text = pcb_path.read_text(encoding="utf-8")
    shutil.copy2(pcb_path, pcb_path.with_suffix(".kicad_pcb.kipy_bak"))

    updates = []
    for start, end, blk in find_sexpr_blocks(text, "footprint"):
        ref_m = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', blk)
        if not ref_m or ref_m.group(1) not in PCB_REF_OFFSETS_MM:
            continue
        ref_name = ref_m.group(1)
        dx_mm, dy_mm = PCB_REF_OFFSETS_MM[ref_name]

        new_blk, n = re.subn(
            r'(\(property\s+"Reference"\s+"' + re.escape(ref_name) + r'"\s*\(at\s+)(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)',
            lambda m: f"{m.group(1)}{dx_mm:g} {dy_mm:g}",
            blk,
            count=1,
        )
        if n:
            updates.append((start, end, new_blk))
            print(f"[PCB/FILE] Moved {ref_name:7s} relative offset -> ({dx_mm:g}, {dy_mm:g}) mm")

    for start, end, new_blk in reversed(updates):
        text = text[:start] + new_blk + text[end:]
    pcb_path.write_text(text, encoding="utf-8")
    print(f"[PCB/FILE] Saved {pcb_path.name} ({len(updates)} reference fields updated).")


def verify_cli():
    kicad_cli = shutil.which("kicad-cli") or r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe"
    if not Path(kicad_cli).exists():
        print("[VERIFY] kicad-cli not found; run ERC and DRC inside KiCad.")
        return

    erc_rpt = PRJ_DIR / "ERC_FINAL.rpt"
    drc_rpt = PRJ_DIR / "DRC_FINAL.rpt"

    subprocess.run([kicad_cli, "sch", "erc", "-o", str(erc_rpt), str(SCH_PATH)], check=False)
    subprocess.run([kicad_cli, "pcb", "drc", "--severity-all", "-o", str(drc_rpt), str(PCB_PATH)], check=False)

    print("\n--- ERC SUMMARY ---")
    for line in erc_rpt.read_text(encoding="utf-8").splitlines():
        if line.strip():
            print(line)

    print("\n--- DRC SUMMARY ---")
    for line in drc_rpt.read_text(encoding="utf-8").splitlines():
        if line.startswith("** ") or line.startswith("["):
            print(line)


if __name__ == "__main__":
    fix_schematic_erc(SCH_PATH)
    fix_pcb_silk_via_kipy(PCB_PATH)
    verify_cli()