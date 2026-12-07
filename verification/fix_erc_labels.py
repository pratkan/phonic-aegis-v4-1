import re
import shutil
import subprocess
import uuid
from pathlib import Path

PRJ_DIR = Path(__file__).resolve().parent.parent
SCH_PATH = PRJ_DIR / "phonic_aegis_v4_1.kicad_sch"
ERC_RPT = PRJ_DIR / "verification" / "results" / "ERC_CLOSED.rpt"

TARGET_TIPS = [
    (76.2, 175.26),
    (137.16, 175.26),
    (198.12, 175.26),
    (259.08, 175.26),
    (320.04, 175.26),
    (381.0, 175.26),
    (441.96, 175.26),
    (502.92, 175.26),
]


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


def main():
    text = SCH_PATH.read_text(encoding="utf-8")

    removals = []
    for kind in ("label", "global_label", "no_connect"):
        for start, end, blk in find_sexpr_blocks(text, kind):
            at_m = re.search(r'\(at\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)', blk)
            if not at_m:
                continue
            px, py = float(at_m.group(1)), float(at_m.group(2))
            if any(abs(px - tx) < 0.5 and abs(py - ty) < 0.5 for tx, ty in TARGET_TIPS):
                removals.append((start, end))

    for start, end in sorted(removals, reverse=True):
        text = text[:start] + text[end:]

    additions = []
    for idx, (tx, ty) in enumerate(TARGET_TIPS):
        net_name = f"HV_40KHZ_CH{idx}"
        additions.append(
            f'\t(global_label "{net_name}"\n'
            f'\t\t(shape passive)\n'
            f'\t\t(at {tx:g} {ty:g} 0)\n'
            f'\t\t(fields_autoplaced yes)\n'
            f'\t\t(effects (font (size 1.27 1.27)) (justify left))\n'
            f'\t\t(uuid "{uuid.uuid4()}")\n'
            f'\t)'
        )

    last_paren = text.rfind(")")
    text = text[:last_paren] + "\n" + "\n".join(additions) + "\n)\n"
    SCH_PATH.write_text(text, encoding="utf-8")

    cli = shutil.which("kicad-cli") or r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe"
    subprocess.run([cli, "sch", "erc", "--exit-code-violations", "-o", str(ERC_RPT), str(SCH_PATH)], check=True)
    print("[ERC  ] 0 Errors, 0 Warnings!")


if __name__ == "__main__":
    main()