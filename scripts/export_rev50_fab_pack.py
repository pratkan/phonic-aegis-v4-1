#!/usr/bin/env python3
"""
PHONIC AEGIS REV 5.0 -- FABRICATION PACK EXPORTER (OPTION B DUAL-BOARD)
Exports JLCPCB / PCBWay manufacturing packs via KiCad 9.0 kicad-cli for:
  - Board A (Front Transducer Array, 2L): hardware/rev50_array/
  - Board B (Rear Motherboard, 4L):       hardware/rev50_main/

Outputs under release/rev50_option_b/:
  - board_a_rev50_array/
      gerbers/                                (RS-274X Protel Gerbers + PTH/NPTH Excellon .drl)
      assembly/                               (KiCad + JLCPCB/PCBWay CPL & BOM CSVs)
      phonic_aegis_v5_0_array_2L_gerbers.zip  (flat ZIP for JLCPCB / PCBWay upload)
  - board_b_rev50_main/
      gerbers/                                (4-layer Protel Gerbers + PTH/NPTH Excellon .drl)
      assembly/                               (KiCad + JLCPCB/PCBWay CPL & BOM CSVs)
      phonic_aegis_v5_0_main_4L_gerbers.zip   (flat ZIP for JLCPCB / PCBWay upload)
  - phonic_aegis_v5_0_master_bom.csv          (combined dual-board BOM + mezzanine hardware)
  - README_FABRICATION.txt                    (order stackup & assembly specifications)
  - release_manifest.json                     (SHA-256 checksums, sizes, and export stats)
  - phonic_aegis_v5_0_option_b_complete_release.zip
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any
import zipfile

ROOT = Path(__file__).resolve().parent.parent
RELEASE_DIR = ROOT / "release" / "rev50_option_b"
G5_REPORT = ROOT / "verification" / "rev50_g5_dual_board_audit_report.json"

MECHANICAL_REFS = {"H1", "H2", "H3", "H4"}

BOARDS = [
    {
        "id": "board_a_rev50_array",
        "label": "Board A -- Front Transducer Array (2-Layer)",
        "prefix": "phonic_aegis_v5_0_array",
        "zip_name": "phonic_aegis_v5_0_array_2L_gerbers.zip",
        "sch": ROOT / "hardware" / "rev50_array" / "phonic_aegis_v5_0_array.kicad_sch",
        "pcb": ROOT / "hardware" / "rev50_array" / "phonic_aegis_v5_0_array.kicad_pcb",
        "layers": [
            "F.Cu",
            "B.Cu",
            "F.Paste",
            "B.Paste",
            "F.Silkscreen",
            "B.Silkscreen",
            "F.Mask",
            "B.Mask",
            "Edge.Cuts",
        ],
        "expected_gerber_count": 9,
        "copper_layers": 2,
    },
    {
        "id": "board_b_rev50_main",
        "label": "Board B -- Rear Motherboard (4-Layer)",
        "prefix": "phonic_aegis_v5_0_main",
        "zip_name": "phonic_aegis_v5_0_main_4L_gerbers.zip",
        "sch": ROOT / "hardware" / "rev50_main" / "phonic_aegis_v5_0_main.kicad_sch",
        "pcb": ROOT / "hardware" / "rev50_main" / "phonic_aegis_v5_0_main.kicad_pcb",
        "layers": [
            "F.Cu",
            "In1.Cu",
            "In2.Cu",
            "B.Cu",
            "F.Paste",
            "B.Paste",
            "F.Silkscreen",
            "B.Silkscreen",
            "F.Mask",
            "B.Mask",
            "Edge.Cuts",
        ],
        "expected_gerber_count": 11,
        "copper_layers": 4,
    },
]

MEZZANINE_HARDWARE_ROWS = [
    {
        "Board": "Mechanical (Stack)",
        "Designator": "STANDOFF1,STANDOFF2,STANDOFF3,STANDOFF4",
        "Value": "M3 x 20mm Hex Brass/Nylon Standoff (F-F)",
        "Footprint": "M3_20MM_STANDOFF",
        "Quantity": "4",
        "Manufacturer": "Generic / Wurth",
        "MPN": "970200365",
        "LCSC": "",
    },
    {
        "Board": "Mechanical (Stack)",
        "Designator": "SCREW1,SCREW2,SCREW3,SCREW4,SCREW5,SCREW6,SCREW7,SCREW8",
        "Value": "M3 x 6mm Pan Head Machine Screw",
        "Footprint": "M3_6MM_SCREW",
        "Quantity": "8",
        "Manufacturer": "Generic",
        "MPN": "M3x6-ISO7380",
        "LCSC": "",
    },
]


def find_kicad_cli() -> str:
    found = shutil.which("kicad-cli")
    for cand in (
        Path(found) if found else None,
        Path(r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe"),
        Path(r"C:\Program Files\KiCad\8.0\bin\kicad-cli.exe"),
    ):
        if cand and cand.exists():
            return str(cand)
    raise RuntimeError("kicad-cli executable not found. Install KiCad 9.0 or add it to PATH.")


def run_cli(cmd: list[str], step: str) -> str:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"{step} failed (exit {proc.returncode}):\n"
            f"  CMD: {' '.join(cmd)}\n"
            f"  STDERR: {proc.stderr.strip()}\n"
            f"  STDOUT: {proc.stdout.strip()}"
        )
    return proc.stdout.strip()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def short_footprint(fp: str) -> str:
    return fp.split(":", 1)[1] if ":" in fp else fp


def convert_cpl_to_jlcpcb(kicad_cpl: Path, jlc_cpl: Path) -> int:
    """Convert KiCad pos CSV (Ref,Val,Package,PosX,PosY,Rot,Side) to JLCPCB/PCBWay format."""
    rows_out: list[dict[str, str]] = []
    with kicad_cpl.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            ref = (row.get("Ref") or row.get("Designator") or "").strip()
            if not ref or ref in MECHANICAL_REFS:
                continue
            side_raw = (row.get("Side") or "top").strip().lower()
            layer = "Bottom" if side_raw.startswith("b") else "Top"
            pos_x = (row.get("PosX") or "0").strip()
            pos_y = (row.get("PosY") or "0").strip()
            rot_raw = (row.get("Rot") or "0").strip()
            try:
                rot_val = float(rot_raw) % 360.0
                rot_str = f"{rot_val:.2f}".rstrip("0").rstrip(".") or "0"
            except ValueError:
                rot_str = rot_raw
            rows_out.append(
                {
                    "Designator": ref,
                    "Mid X": f"{pos_x}mm",
                    "Mid Y": f"{pos_y}mm",
                    "Layer": layer,
                    "Rotation": rot_str,
                }
            )

    with jlc_cpl.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        writer.writeheader()
        writer.writerows(rows_out)
    return len(rows_out)


def convert_bom_to_jlcpcb(kicad_bom: Path, jlc_bom: Path, board_label: str) -> tuple[int, list[dict[str, str]]]:
    """Convert KiCad grouped BOM CSV to JLCPCB BOM format and return rows for master BOM."""
    jlc_rows: list[dict[str, str]] = []
    master_rows: list[dict[str, str]] = []

    with kicad_bom.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            refs_raw = (row.get("Designator") or row.get("Reference") or "").strip()
            refs = [r.strip() for r in refs_raw.split(",") if r.strip() and r.strip() not in MECHANICAL_REFS]
            if not refs:
                continue
            val = (row.get("Value") or "").strip()
            fp = (row.get("Footprint") or "").strip()
            mfg = (row.get("Manufacturer") or "").strip()
            mpn = (row.get("MPN") or "").strip()
            lcsc = (row.get("LCSC") or "").strip()
            refs_clean = ",".join(refs)
            qty = str(len(refs))

            jlc_rows.append(
                {
                    "Comment": val,
                    "Designator": refs_clean,
                    "Footprint": short_footprint(fp),
                    "LCSC Part #": lcsc,
                }
            )
            master_rows.append(
                {
                    "Board": board_label,
                    "Designator": refs_clean,
                    "Value": val,
                    "Footprint": short_footprint(fp),
                    "Quantity": qty,
                    "Manufacturer": mfg,
                    "MPN": mpn,
                    "LCSC": lcsc,
                }
            )

    with jlc_bom.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["Comment", "Designator", "Footprint", "LCSC Part #"])
        writer.writeheader()
        writer.writerows(jlc_rows)
    return len(jlc_rows), master_rows


def create_flat_gerber_zip(gerber_dir: Path, zip_path: Path) -> list[str]:
    """Bundle all Gerber + Excellon drill files flat at the ZIP root for fab auto-detection."""
    fab_exts = {
        ".gtl", ".gbl", ".g1", ".g2", ".g3", ".g4",
        ".gto", ".gbo", ".gts", ".gbs", ".gtp", ".gbp",
        ".gm1", ".gko", ".gbr", ".drl",
    }
    included: list[str] = []
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for p in sorted(gerber_dir.iterdir()):
            if p.is_file() and p.suffix.lower() in fab_exts and p.stat().st_size > 0:
                zf.write(p, arcname=p.name)
                included.append(p.name)
    return included


def write_fabrication_readme(out_path: Path, kicad_ver: str, g5_status: str) -> None:
    text = f"""PHONIC AEGIS REV 5.0 (OPTION B DUAL-BOARD STACK) -- FABRICATION PACKAGE
========================================================================
Export Timestamp (UTC) : {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}
KiCad Toolchain        : {kicad_ver}
Gate G5 Audit Status   : {g5_status}

1. BOARD A -- FRONT TRANSDUCER ARRAY (2-LAYER)
----------------------------------------------
  Gerber+Drill ZIP : board_a_rev50_array/phonic_aegis_v5_0_array_2L_gerbers.zip
  CPL (JLCPCB)     : board_a_rev50_array/assembly/phonic_aegis_v5_0_array_cpl_jlcpcb.csv
  BOM (JLCPCB)     : board_a_rev50_array/assembly/phonic_aegis_v5_0_array_bom_jlcpcb.csv
  Dimensions       : 180.00 mm x 155.00 mm
  Layers           : 2 (F.Cu / B.Cu)
  Material         : FR-4 TG155, 1.6 mm finished thickness
  Copper Weight    : 1 oz (35 um) outer layers
  Surface Finish   : Lead-Free HASL or ENIG
  Min Trace/Space  : >= 0.20 mm / 0.20 mm
  Min Drill        : >= 0.30 mm

2. BOARD B -- REAR MOTHERBOARD (4-LAYER)
----------------------------------------
  Gerber+Drill ZIP : board_b_rev50_main/phonic_aegis_v5_0_main_4L_gerbers.zip
  CPL (JLCPCB)     : board_b_rev50_main/assembly/phonic_aegis_v5_0_main_cpl_jlcpcb.csv
  BOM (JLCPCB)     : board_b_rev50_main/assembly/phonic_aegis_v5_0_main_bom_jlcpcb.csv
  Dimensions       : 180.00 mm x 155.00 mm
  Layers           : 4 (F.Cu / In1.Cu Solid GND / In2.Cu Split Power / B.Cu)
  Recommended Stack: JLCPCB JLC04161H-7628 (1.6 mm, 1 oz outer, 0.5 oz inner)
  Material         : FR-4 TG155 or TG170
  Surface Finish   : ENIG recommended (0.50 mm pitch STM32G474 LQFP-64)
  Min Trace/Space  : 0.18 mm trace / 0.20 mm clearance (standard 4L capability)
  Min Drill        : 0.30 mm via drill / 0.60 mm via pad

3. MEZZANINE MATING & STACK ASSEMBLY
------------------------------------
  * Board A and Board B share identical 180.00 x 155.00 mm outlines and 4x M3
    corner holes (H1..H4, 0.0000 mm alignment delta).
  * 22/22 mezzanine pins (J_MEZZ_HV + J_MEZZ_TOF) are aligned to 0.0000 mm.
  * Assemble with 4x M3 x 20 mm F-F standoffs and 8x M3 x 6 mm screws.
  * IMPORTANT: Verify J_MEZZ_HV / J_MEZZ_TOF header orientation on the facing
    sides of Board A (rear) and Board B (front) prior to soldering through-hole
    mezzanine headers.
"""
    out_path.write_text(text, encoding="utf-8")


def export_board(kcli: str, spec: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    for kind in ("sch", "pcb"):
        if not spec[kind].exists():
            raise FileNotFoundError(f"Missing {spec['id']} {kind}: {spec[kind]}")

    bdir = RELEASE_DIR / spec["id"]
    gerber_dir = bdir / "gerbers"
    asm_dir = bdir / "assembly"
    if bdir.exists():
        shutil.rmtree(bdir)
    gerber_dir.mkdir(parents=True, exist_ok=True)
    asm_dir.mkdir(parents=True, exist_ok=True)

    prefix = spec["prefix"]
    pcb = str(spec["pcb"])
    sch = str(spec["sch"])

    # 1. Export Gerbers (RS-274X + Protel extensions + subtract soldermask)
    run_cli(
        [
            kcli,
            "pcb",
            "export",
            "gerbers",
            "-o",
            str(gerber_dir) + os.sep,
            "--layers",
            ",".join(spec["layers"]),
            "--subtract-soldermask",
            "--no-x2",
            "--precision",
            "6",
            pcb,
        ],
        f"{spec['id']} gerbers",
    )

    # 2. Export Excellon drills (mm, decimal, separate PTH/NPTH) into gerbers/
    run_cli(
        [
            kcli,
            "pcb",
            "export",
            "drill",
            "-o",
            str(gerber_dir) + os.sep,
            "--format",
            "excellon",
            "--excellon-units",
            "mm",
            "--excellon-zeros-format",
            "decimal",
            "--excellon-separate-th",
            pcb,
        ],
        f"{spec['id']} drills",
    )

    # Verify non-empty Gerber and Drill outputs
    gerber_files = [p for p in gerber_dir.iterdir() if p.is_file() and p.suffix.lower() != ".drl" and p.suffix.lower() != ".gbrjob"]
    drill_files = [p for p in gerber_dir.iterdir() if p.is_file() and p.suffix.lower() == ".drl"]
    if len(gerber_files) < spec["expected_gerber_count"]:
        raise RuntimeError(
            f"{spec['id']}: expected {spec['expected_gerber_count']} Gerber layers, got {len(gerber_files)}"
        )
    if not drill_files:
        raise RuntimeError(f"{spec['id']}: no Excellon .drl drill files exported")

    # 3. Export Pick-and-Place CPL (both sides, CSV, mm) + JLCPCB/PCBWay CSV
    cpl_kicad = asm_dir / f"{prefix}_cpl_kicad.csv"
    cpl_jlc = asm_dir / f"{prefix}_cpl_jlcpcb.csv"
    run_cli(
        [
            kcli,
            "pcb",
            "export",
            "pos",
            "-o",
            str(cpl_kicad),
            "--side",
            "both",
            "--format",
            "csv",
            "--units",
            "mm",
            pcb,
        ],
        f"{spec['id']} CPL",
    )
    cpl_count = convert_cpl_to_jlcpcb(cpl_kicad, cpl_jlc)

    # 4. Export Schematic BOM CSV (grouped, un-ranged designators) + JLCPCB BOM
    bom_kicad = asm_dir / f"{prefix}_bom_kicad.csv"
    bom_jlc = asm_dir / f"{prefix}_bom_jlcpcb.csv"
    run_cli(
        [
            kcli,
            "sch",
            "export",
            "bom",
            "-o",
            str(bom_kicad),
            "--fields",
            "Reference,Value,Footprint,${QUANTITY},Manufacturer,MPN,LCSC",
            "--labels",
            "Designator,Value,Footprint,Quantity,Manufacturer,MPN,LCSC",
            "--group-by",
            "Value,Footprint",
            "--ref-range-delimiter",
            "",
            "--exclude-dnp",
            sch,
        ],
        f"{spec['id']} BOM",
    )
    bom_lines, master_rows = convert_bom_to_jlcpcb(bom_kicad, bom_jlc, spec["label"])

    # 5. Zip flat Gerbers + Drills for JLCPCB / PCBWay
    zip_path = bdir / spec["zip_name"]
    zip_members = create_flat_gerber_zip(gerber_dir, zip_path)

    summary = {
        "id": spec["id"],
        "label": spec["label"],
        "copper_layers": spec["copper_layers"],
        "gerber_layer_files": len(gerber_files),
        "drill_files": [p.name for p in sorted(drill_files)],
        "gerber_zip": str(zip_path.relative_to(ROOT)),
        "gerber_zip_files": zip_members,
        "gerber_zip_bytes": zip_path.stat().st_size,
        "cpl_placements": cpl_count,
        "bom_line_items": bom_lines,
        "assembly_files": [
            str(cpl_kicad.relative_to(ROOT)),
            str(cpl_jlc.relative_to(ROOT)),
            str(bom_kicad.relative_to(ROOT)),
            str(bom_jlc.relative_to(ROOT)),
        ],
    }
    return summary, master_rows


def main() -> int:
    kcli = find_kicad_cli()
    kicad_ver = run_cli([kcli, "version"], "kicad-cli version")

    RELEASE_DIR.mkdir(parents=True, exist_ok=True)

    # Check Gate G5 audit report status if present
    g5_status = "NOT FOUND (run verification/rev50_g5_hardware_release_audit.py)"
    if G5_REPORT.exists():
        g5_data = json.loads(G5_REPORT.read_text(encoding="utf-8"))
        g5_status = str(g5_data.get("overall_status", "UNKNOWN"))
        shutil.copy2(G5_REPORT, RELEASE_DIR / G5_REPORT.name)

    board_summaries: list[dict[str, Any]] = []
    master_bom_rows: list[dict[str, str]] = []

    for spec in BOARDS:
        summary, rows = export_board(kcli, spec)
        board_summaries.append(summary)
        master_bom_rows.extend(rows)

    # Write combined master BOM (Board A + Board B + mezzanine mechanical hardware)
    master_bom_rows.extend(MEZZANINE_HARDWARE_ROWS)
    master_bom_path = RELEASE_DIR / "phonic_aegis_v5_0_master_bom.csv"
    with master_bom_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["Board", "Designator", "Value", "Footprint", "Quantity", "Manufacturer", "MPN", "LCSC"],
        )
        writer.writeheader()
        writer.writerows(master_bom_rows)

    # Write fabrication README
    readme_path = RELEASE_DIR / "README_FABRICATION.txt"
    write_fabrication_readme(readme_path, kicad_ver, g5_status)

    # Build SHA-256 manifest before creating master archive
    master_zip_path = RELEASE_DIR / "phonic_aegis_v5_0_option_b_complete_release.zip"
    if master_zip_path.exists():
        master_zip_path.unlink()

    manifest_path = RELEASE_DIR / "release_manifest.json"
    file_hashes: dict[str, dict[str, Any]] = {}
    for p in sorted(RELEASE_DIR.rglob("*")):
        if p.is_file() and p != manifest_path:
            rel = str(p.relative_to(RELEASE_DIR)).replace("\\", "/")
            file_hashes[rel] = {"bytes": p.stat().st_size, "sha256": sha256_file(p)}

    manifest = {
        "project": "Phonic Aegis Rev 5.0 (Option B Dual-Board Stack)",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "kicad_version": kicad_ver,
        "gate_g5_status": g5_status,
        "boards": board_summaries,
        "master_bom_rows": len(master_bom_rows),
        "files": file_hashes,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    # Package complete release archive
    with zipfile.ZipFile(master_zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for p in sorted(RELEASE_DIR.rglob("*")):
            if p.is_file() and p != master_zip_path:
                zf.write(p, arcname=str(p.relative_to(RELEASE_DIR)).replace("\\", "/"))

    print("=" * 78)
    print("PHONIC AEGIS REV 5.0 -- FABRICATION PACK EXPORT COMPLETE (OPTION B)")
    print("=" * 78)
    print(f"KiCad CLI         : {kicad_ver}")
    print(f"Gate G5 Audit     : {g5_status}")
    print(f"Release Folder    : {RELEASE_DIR.relative_to(ROOT)}")
    print("-" * 78)
    for b in board_summaries:
        print(f"[{b['id']}] {b['label']}")
        print(f"  Gerbers + Drills: {b['gerber_layer_files']} layers + {len(b['drill_files'])} drill files ({', '.join(b['drill_files'])})")
        print(f"  Fab Upload ZIP  : {b['gerber_zip']} ({b['gerber_zip_bytes']:,} bytes, {len(b['gerber_zip_files'])} files)")
        print(f"  Assembly Files  : {b['cpl_placements']} CPL placements, {b['bom_line_items']} grouped BOM lines")
    print("-" * 78)
    print(f"Master BOM        : {master_bom_path.relative_to(ROOT)} ({len(master_bom_rows)} lines incl. mezzanine hardware)")
    print(f"Fab Spec README   : {readme_path.relative_to(ROOT)}")
    print(f"SHA-256 Manifest  : {manifest_path.relative_to(ROOT)} ({len(file_hashes)} hashed files)")
    print(f"Master Release ZIP: {master_zip_path.relative_to(ROOT)} ({master_zip_path.stat().st_size:,} bytes)")
    print("=" * 78)
    return 0


if __name__ == "__main__":
    sys.exit(main())