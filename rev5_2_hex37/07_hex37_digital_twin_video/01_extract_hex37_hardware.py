#!/usr/bin/env python3
"""Stage 1: Parse real Hex-37 KiCad 9.0 PCBs, verify 10.200 mm pitch, and export GLB."""
import json
import math
import subprocess
from pathlib import Path

PYR = Path("/mnt/d/CORTICAL EXOSLEEVE/CORTICAL EXOSLEEVE/phonic_aegis_pyramid_v5_2")
PCB_DIR = PYR / "06_kicad_hex37_hardware/04_pcb_layout"
OUT_DIR = PYR / "07_hex37_digital_twin_video/01_cad_export"
OUT_DIR.mkdir(parents=True, exist_ok=True)

EMITTER_PCB = PCB_DIR / "hex37_emitter.kicad_pcb"
CARRIER_PCB = PCB_DIR / "hex37_carrier.kicad_pcb"
KICAD_CLI = "/mnt/c/Program Files/KiCad/9.0/bin/kicad-cli.exe"
STACK_GAP_MM = 14.5  # 14.5 mm Option A (keeps C100); set 10.0 for Option B


def parse_sexp(text: str):
    tokens, i, n = [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
        elif ch in ("(", ")"):
            tokens.append(ch)
            i += 1
        elif ch == '"':
            j, buf = i + 1, []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    j += 1
                buf.append(text[j])
                j += 1
            tokens.append("".join(buf))
            i = j + 1
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in ("(", ")"):
                j += 1
            tokens.append(text[i:j])
            i = j
    stack = [[]]
    for tok in tokens:
        if tok == "(":
            node = []
            stack[-1].append(node)
            stack.append(node)
        elif tok == ")":
            stack.pop()
        else:
            stack[-1].append(tok)
    return stack[0][0] if stack[0] else []


def extract_footprints(pcb_path: Path):
    tree = parse_sexp(pcb_path.read_text(encoding="utf-8"))
    items = []
    for node in tree:
        if not (isinstance(node, list) and node and node[0] == "footprint"):
            continue
        ref = val = layer = None
        x = y = None
        rot = 0.0
        for child in node[1:]:
            if not (isinstance(child, list) and child):
                continue
            tag = child[0]
            if tag == "at" and len(child) >= 3:
                x, y = float(child[1]), float(child[2])
                rot = float(child[3]) if len(child) >= 4 else 0.0
            elif tag == "layer" and len(child) >= 2:
                layer = child[1]
            elif tag == "property" and len(child) >= 3:
                if child[1] == "Reference":
                    ref = child[2]
                elif child[1] == "Value":
                    val = child[2]
            elif tag == "fp_text" and len(child) >= 3:
                if child[1] == "reference" and ref is None:
                    ref = child[2]
                elif child[1] == "value" and val is None:
                    val = child[2]
        if ref is not None and x is not None:
            items.append({"ref": ref, "value": val, "layer": layer, "x_mm": x, "y_mm": y, "rot_deg": rot})
    return items


def export_glb(pcb_path: Path, out_glb: Path):
    w_pcb = subprocess.check_output(["wslpath", "-w", str(pcb_path)], text=True).strip()
    w_glb = subprocess.check_output(["wslpath", "-w", str(out_glb)], text=True).strip()
    full_cmd = [
        KICAD_CLI, "pcb", "export", "glb",
        "--subst-models", "--include-tracks", "--include-pads",
        "--include-zones", "--include-silkscreen", "--include-soldermask",
        "-o", w_glb, w_pcb,
    ]
    res = subprocess.run(full_cmd, capture_output=True, text=True)
    if res.returncode != 0:
        # Fallback if a KiCad minor version uses simpler glb flags
        subprocess.run([KICAD_CLI, "pcb", "export", "glb", "--subst-models", "-o", w_glb, w_pcb], check=True)
    print(f"Exported GLB: {out_glb.name} ({out_glb.stat().st_size / 1e6:.2f} MB)")


def main():
    fps = extract_footprints(EMITTER_PCB)
    transducers = sorted(
        [f for f in fps if f["ref"].startswith("LS") and f["ref"][2:].isdigit()],
        key=lambda d: int(d["ref"][2:]),
    )
    holes = [f for f in fps if f["ref"].startswith("H") and f["ref"][1:].isdigit()]
    assert len(transducers) == 37, f"Expected 37 LS transducers, got {len(transducers)}"

    cx = sum(t["x_mm"] for t in transducers) / 37.0
    cy = sum(t["y_mm"] for t in transducers) / 37.0
    coords_mm = []
    for t in transducers:
        dx = round(t["x_mm"] - cx, 4)
        dy = round(-(t["y_mm"] - cy), 4)
        t["dx_mm"], t["dy_mm"] = dx, dy
        coords_mm.append((dx, dy))

    nn = [
        min(math.hypot(x1 - x2, y1 - y2) for j, (x2, y2) in enumerate(coords_mm) if i != j)
        for i, (x1, y1) in enumerate(coords_mm)
    ]
    print(f"Hex-37 Pitch Audit: min={min(nn):.4f} mm, max={max(nn):.4f} mm (spec 10.200 mm)")
    assert abs(min(nn) - 10.2) < 0.05 and abs(max(nn) - 10.2) < 0.05, "Pitch deviates from 10.200 mm!"

    radii = [math.hypot(x, y) for x, y in coords_mm]
    r_max = max(radii)
    for t, r in zip(transducers, radii):
        t["hann_weight"] = round(0.25 + 0.75 * 0.5 * (1.0 + math.cos(math.pi * r / r_max)), 6)

    meta = {
        "architecture": "v5.2-Hex37",
        "stack_gap_mm": STACK_GAP_MM,
        "board_center_kicad_mm": [round(cx, 4), round(cy, 4)],
        "transducer_count": 37,
        "pitch_min_mm": round(min(nn), 4),
        "pitch_max_mm": round(max(nn), 4),
        "transducers": transducers,
        "mounting_holes": [
            {"ref": h["ref"], "dx_mm": round(h["x_mm"] - cx, 4), "dy_mm": round(-(h["y_mm"] - cy), 4)}
            for h in holes
        ],
    }
    (OUT_DIR / "hex37_coords.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"Wrote: {OUT_DIR / 'hex37_coords.json'}")

    if Path(KICAD_CLI).exists():
        export_glb(EMITTER_PCB, OUT_DIR / "hex37_emitter.glb")
        export_glb(CARRIER_PCB, OUT_DIR / "hex37_carrier.glb")
    else:
        print(f"kicad-cli.exe not found at {KICAD_CLI}; export GLB manually in KiCad File -> Export -> GLTF.")


if __name__ == "__main__":
    main()
