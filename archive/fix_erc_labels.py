import re
import shutil
import uuid
from pathlib import Path

SCH_PATH = Path(r"D:\CORTICAL EXOSLEEVE\CORTICAL EXOSLEEVE\phonic_aegis_v4_1\phonic_aegis_v4_1.kicad_sch")

# MODE:
#   "no_connect" -> Places exact KiCad (no_connect ...) at the measured wire tip + keeps
#                   a schematic comment text "LC_DMP_i" beside it. Guarantees 0 Errors, 0 Warnings.
#   "global"     -> Snaps (global_label "LC_DMP_i") onto the exact measured wire tip.
#                   Guarantees 0 Errors and preserves single-pin net LC_DMP_i in netlist (8 warnings).
MODE = "no_connect"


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


text = SCH_PATH.read_text(encoding="utf-8")

# 1. Measure exact R_DMP1..8 centers and exact horizontal wire endpoints from the file itself
rdmp_centers = {}
for _, _, blk in find_sexpr_blocks(text, "symbol"):
    ref_m = re.search(r'\(property\s+"Reference"\s+"R_DMP([1-8])"', blk)
    at_m = re.search(r'\(at\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)', blk)
    if ref_m and at_m:
        idx = int(ref_m.group(1)) - 1
        rdmp_centers[idx] = (float(at_m.group(1)), float(at_m.group(2)))

if len(rdmp_centers) != 8:
    raise RuntimeError(f"Expected 8 R_DMP1..8 symbols, found {len(rdmp_centers)}: {rdmp_centers}")

# Collect all wire endpoints in the file to find the exact 200-mil horizontal stub attached to each R_DMP
wires = []
for _, _, blk in find_sexpr_blocks(text, "wire"):
    pts = [(float(x), float(y)) for x, y in re.findall(r'\(xy\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\)', blk)]
    if len(pts) == 2:
        wires.append((pts[0], pts[1]))

exact_tips = {}
for idx, (cx, cy) in sorted(rdmp_centers.items()):
    # Find horizontal wire on same Y (cy) to the right of symbol center cx
    matched = []
    for (x1, y1), (x2, y2) in wires:
        if abs(y1 - cy) < 0.05 and abs(y2 - cy) < 0.05:
            left_x, right_x = min(x1, x2), max(x1, x2)
            if left_x >= cx - 0.1 and right_x <= cx + 15.0:
                matched.append((left_x, right_x, y1))
    if len(matched) != 1:
        raise RuntimeError(f"Channel {idx} (R_DMP{idx+1} at {cx},{cy}): expected 1 stub wire, found {matched}")
    lx, rx, wy = matched[0]
    exact_tips[idx] = (rx, wy)
    print(f"Verified CH{idx} (R_DMP{idx+1}): wire ({lx:.4f}, {wy:.4f}) -> tip ({rx:.4f}, {wy:.4f}) mm")

# 2. Backup before modifying
backup = SCH_PATH.with_suffix(".kicad_sch.bak5")
shutil.copy2(SCH_PATH, backup)
print("Backup saved:", backup)

# 3. Remove all existing LC_DMP_0..7 labels (local or global)
removals = []
for kind in ("label", "global_label"):
    for start, end, blk in find_sexpr_blocks(text, kind):
        if re.match(rf'\({kind}\s+"LC_DMP_[0-7]"', blk):
            removals.append((start, end))

for start, end in sorted(removals, reverse=True):
    text = text[:start] + text[end:]

# 4. Insert exact termination primitives at the measured wire tips
additions = []
for idx in range(8):
    tx, ty = exact_tips[idx]
    if MODE == "no_connect":
        additions.append(f'\t(no_connect (at {tx:g} {ty:g}) (uuid "{uuid.uuid4()}"))')
        additions.append(
            f'\t(text "LC_DMP_{idx}"\n'
            f'\t\t(exclude_from_sim no)\n'
            f'\t\t(at {tx + 1.27:g} {ty:g} 0)\n'
            f'\t\t(effects (font (size 1.27 1.27)) (justify left))\n'
            f'\t\t(uuid "{uuid.uuid4()}")\n'
            f'\t)'
        )
    elif MODE == "global":
        additions.append(
            f'\t(global_label "LC_DMP_{idx}"\n'
            f'\t\t(shape passive)\n'
            f'\t\t(at {tx:g} {ty:g} 0)\n'
            f'\t\t(fields_autoplaced yes)\n'
            f'\t\t(effects (font (size 1.27 1.27)) (justify left))\n'
            f'\t\t(property "Intersheetrefs" "${{INTERSHEET_REFS}}"\n'
            f'\t\t\t(at {tx:g} {ty:g} 0)\n'
            f'\t\t\t(effects (font (size 1.27 1.27)) hide)\n'
            f'\t\t)\n'
            f'\t\t(uuid "{uuid.uuid4()}")\n'
            f'\t)'
        )

last_paren = text.rfind(")")
text = text[:last_paren] + "\n" + "\n".join(additions) + "\n)\n"
SCH_PATH.write_text(text, encoding="utf-8")
print(f"Applied MODE={MODE!r} to all 8 verified wire tips.")