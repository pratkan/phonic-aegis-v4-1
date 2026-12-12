#!/usr/bin/env python3
"""
Phonic Aegis — Fabrication & Assembly Release Packager (JLCPCB & PCBWay)
Runs strict KiCad 9 DRC release gate, exports RS-274X Gerbers, Excellon drills + map,
Top/Bottom assembly PDFs, optional 3D STEP, unified BOM & CPL, and SHA-256 manifest.
"""
import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from collections import defaultdict
from pathlib import Path

import pcbnew

ROOT = Path(__file__).resolve().parent.parent
PCB_DEFAULT = ROOT / "phonic_aegis_v4_2.kicad_pcb"
SCH_DEFAULT = ROOT / "phonic_aegis_v4_1.kicad_sch"
KICAD_CLI_WIN = Path(r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe")


def resolve_kicad_cli(override: Path | None) -> str:
    if override and override.exists():
        return str(override)
    if KICAD_CLI_WIN.exists():
        return str(KICAD_CLI_WIN)
    found = shutil.which("kicad-cli")
    if found:
        return found
    print("[FAIL] kicad-cli executable not found")
    sys.exit(1)


def run_cli(kicad_cli: str, args: list[str], label: str) -> str:
    cmd = [kicad_cli] + args
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print(f"[FAIL] {label} (exit {res.returncode})")
        if res.stdout.strip():
            print(res.stdout.strip())
        if res.stderr.strip():
            print(res.stderr.strip())
        sys.exit(res.returncode)
    print(f"[OK  ] {label}")
    return res.stdout


def get_fp_field(fp, names: list[str]) -> str:
    for name in names:
        if hasattr(fp, "GetFieldText"):
            try:
                val = fp.GetFieldText(name)
                if val and val.strip():
                    return val.strip()
            except Exception:
                pass
        if hasattr(fp, "GetFieldByName"):
            try:
                fld = fp.GetFieldByName(name)
                if fld and fld.GetText().strip():
                    return fld.GetText().strip()
            except Exception:
                pass
    return ""


def fp_mount_type(fp) -> str:
    attrs = fp.GetAttributes()
    if attrs & getattr(pcbnew, "FP_SMD", 0x02):
        return "SMD"
    if attrs & getattr(pcbnew, "FP_THROUGH_HOLE", 0x01):
        return "THT"
    has_th = any(p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH for p in fp.Pads())
    has_smd = any(p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD for p in fp.Pads())
    if has_th and has_smd:
        return "Hybrid"
    if has_th:
        return "THT"
    if has_smd:
        return "SMD"
    return "Other"


def is_excluded(fp) -> bool:
    attrs = fp.GetAttributes()
    if attrs & getattr(pcbnew, "FP_DNP", 0):
        return True
    if attrs & getattr(pcbnew, "FP_EXCLUDE_FROM_BOM", 0):
        return True
    for method in ("IsDNP", "IsExcludedFromBOM"):
        fn = getattr(fp, method, None)
        if callable(fn) and fn():
            return True
    ref = fp.GetReference().strip().upper()
    if ref.startswith(("H", "MH", "FID", "TP", "G***", "#")):
        return True
    return False


def load_sch_fields(kicad_cli: str, sch_file: Path, raw_dir: Path) -> dict:
    """Optionally enrich PCB footprint metadata with schematic BOM fields (LCSC, MPN, Manufacturer)."""
    meta = {}
    if not sch_file or not sch_file.exists():
        return meta
    raw_bom = raw_dir / "sch_bom_raw.csv"
    cmd = [
        kicad_cli,
        "sch",
        "export",
        "bom",
        "--fields",
        "Reference,Value,Footprint,Manufacturer,MPN,LCSC,LCSC Part #,Description",
        "--group-by",
        "",
        "--ref-range-delimiter",
        "",
        "--exclude-dnp",
        "--output",
        str(raw_bom),
        str(sch_file),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0 or not raw_bom.exists():
        return meta

    with open(raw_bom, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            refs = [r.strip() for r in row.get("Reference", "").split(",") if r.strip()]
            for ref in refs:
                meta[ref] = {
                    "manufacturer": row.get("Manufacturer", "").strip(),
                    "mpn": row.get("MPN", "").strip(),
                    "lcsc": (row.get("LCSC Part #") or row.get("LCSC") or "").strip(),
                    "desc": row.get("Description", "").strip(),
                }
    print(f"[OK  ] Enriched metadata from schematic ({len(meta)} symbols)")
    return meta


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_args():
    ap = argparse.ArgumentParser(description="Export Phonic Aegis Gerber/Drill/BOM/CPL manufacturing pack")
    ap.add_argument("--pcb", type=Path, default=PCB_DEFAULT, help="Input .kicad_pcb file")
    ap.add_argument("--sch", type=Path, default=SCH_DEFAULT, help="Optional .kicad_sch file for BOM enrichment")
    ap.add_argument("--rev", type=str, default="v4_2", help="Revision tag (e.g. v4_1 or v4_2)")
    ap.add_argument("--kicad-cli", type=Path, default=None, help="Path to kicad-cli executable")
    ap.add_argument("--summary-json", type=Path, default=None, help="Optional path to write JSON release summary")
    return ap.parse_args()


def main() -> int:
    args = parse_args()
    pcb_file = args.pcb.resolve()
    sch_file = args.sch.resolve() if args.sch else None
    rev_tag = args.rev.strip()
    kicad_cli = resolve_kicad_cli(args.kicad_cli)

    if not pcb_file.exists():
        print(f"[FAIL] PCB file not found: {pcb_file}")
        return 1

    out_dir = ROOT / "release" / f"mfg_{rev_tag}"
    gerber_dir = out_dir / "_raw_gerbers"
    jlc_dir = out_dir / "JLCPCB"
    pcbway_dir = out_dir / "PCBWay"
    raw_dir = out_dir / "_raw_exports"

    if out_dir.exists():
        shutil.rmtree(out_dir)
    for d in (gerber_dir, jlc_dir, pcbway_dir, raw_dir):
        d.mkdir(parents=True, exist_ok=True)

    # 1. Strict Release DRC Gate (--severity-error so inherited silkscreen warnings do not block)
    drc_rpt = out_dir / "DRC_RELEASE_GATE.rpt"
    run_cli(
        kicad_cli,
        ["pcb", "drc", "--severity-error", "--exit-code-violations", "--units", "mm", "-o", str(drc_rpt), str(pcb_file)],
        "DRC Release Gate (0 error violations required)",
    )

    # 2. Inspect board stackup & dimensions
    board = pcbnew.LoadBoard(str(pcb_file))
    cu_count = board.GetCopperLayerCount()
    bbox = board.GetBoardEdgesBoundingBox()
    w_mm = pcbnew.ToMM(bbox.GetWidth())
    h_mm = pcbnew.ToMM(bbox.GetHeight())

    cu_layers = [board.GetLayerName(pcbnew.F_Cu)]
    for i in range(1, cu_count - 1):
        lid = getattr(pcbnew, f"In{i}_Cu", None)
        if lid is not None:
            cu_layers.append(board.GetLayerName(lid))
    cu_layers.append(board.GetLayerName(pcbnew.B_Cu))

    fab_layers = cu_layers + [
        board.GetLayerName(pcbnew.F_Paste),
        board.GetLayerName(pcbnew.B_Paste),
        board.GetLayerName(pcbnew.F_SilkS),
        board.GetLayerName(pcbnew.B_SilkS),
        board.GetLayerName(pcbnew.F_Mask),
        board.GetLayerName(pcbnew.B_Mask),
        board.GetLayerName(pcbnew.Edge_Cuts),
    ]
    layer_arg = ",".join(fab_layers)
    print(f"[INFO] Board ({rev_tag}): {w_mm:.2f} x {h_mm:.2f} mm | {cu_count}-layer | Layers: {layer_arg}")

    # 3. Export Gerbers (RS-274X + Protel extensions) & Excellon Drills
    run_cli(
        kicad_cli,
        [
            "pcb",
            "export",
            "gerbers",
            "--output",
            str(gerber_dir) + os.sep,
            "--layers",
            layer_arg,
            "--subtract-soldermask",
            "--no-x2",
            str(pcb_file),
        ],
        "Export RS-274X Gerbers",
    )

    run_cli(
        kicad_cli,
        [
            "pcb",
            "export",
            "drill",
            "--output",
            str(gerber_dir) + os.sep,
            "--format",
            "excellon",
            "--drill-origin",
            "absolute",
            "--excellon-zeros-format",
            "decimal",
            "--excellon-units",
            "mm",
            "--excellon-separate-th",
            "--generate-map",
            "--map-format",
            "pdf",
            str(pcb_file),
        ],
        "Export Excellon PTH/NPTH Drills + Drill Map",
    )

    # 4. Export Assembly Drawings (Top & Bottom PDF) & Optional 3D STEP
    for side, layers, extra in [
        ("Top", f"{board.GetLayerName(pcbnew.F_Fab)},{board.GetLayerName(pcbnew.F_SilkS)},{board.GetLayerName(pcbnew.Edge_Cuts)}", []),
        ("Bottom", f"{board.GetLayerName(pcbnew.B_Fab)},{board.GetLayerName(pcbnew.B_SilkS)},{board.GetLayerName(pcbnew.Edge_Cuts)}", ["--mirror"]),
    ]:
        pdf_out = pcbway_dir / f"phonic_aegis_{rev_tag}_Assembly_{side}.pdf"
        run_cli(
            kicad_cli,
            ["pcb", "export", "pdf", "--output", str(pdf_out), "--layers", layers, "--black-and-white"] + extra + [str(pcb_file)],
            f"Export Assembly Drawing ({side} PDF)",
        )

    step_out = out_dir / f"phonic_aegis_{rev_tag}.step"
    step_res = subprocess.run(
        [kicad_cli, "pcb", "export", "step", "--subst-models", "--output", str(step_out), str(pcb_file)],
        capture_output=True,
        text=True,
    )
    if step_res.returncode == 0 and step_out.exists():
        print("[OK  ] Export 3D STEP Model")
    else:
        print("[WARN] 3D STEP export skipped/incomplete (missing 3D models do not affect fabrication)")

    # 5. Export raw Pick-and-Place CSV from KiCad CLI
    raw_pos = raw_dir / "kicad_pos_raw.csv"
    run_cli(
        kicad_cli,
        [
            "pcb",
            "export",
            "pos",
            "--side",
            "both",
            "--format",
            "csv",
            "--units",
            "mm",
            "--output",
            str(raw_pos),
            str(pcb_file),
        ],
        "Export Raw Pick-and-Place CSV",
    )

    pos_lookup = {}
    with open(raw_pos, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            ref = row["Ref"].strip()
            pos_lookup[ref] = row

    sch_meta = load_sch_fields(kicad_cli, sch_file, raw_dir)

    # 6. Build unified BOM & CPL directly from PCB footprints (guarantees 100% BOM/CPL designator parity)
    bom_groups = defaultdict(list)
    jlc_cpl_rows = []
    pcbway_cpl_rows = []
    counts = defaultdict(int)

    for fp in sorted(board.GetFootprints(), key=lambda x: x.GetReference()):
        if is_excluded(fp):
            continue
        ref = fp.GetReference().strip()
        val = fp.GetValue().strip()
        fp_name = str(fp.GetFPID().GetLibItemName())
        mtype = fp_mount_type(fp)
        counts[mtype] += 1

        meta = sch_meta.get(ref, {})
        lcsc = get_fp_field(fp, ["LCSC", "LCSC Part #", "JLCPCB Part #", "LCSC_PART"]) or meta.get("lcsc", "")
        mpn = get_fp_field(fp, ["MPN", "Mfg Part #", "PartNumber"]) or meta.get("mpn", "")
        mfg = get_fp_field(fp, ["Manufacturer", "Mfg", "Vendor"]) or meta.get("manufacturer", "")
        desc = get_fp_field(fp, ["Description"]) or meta.get("desc", "") or val

        bom_groups[(val, fp_name, lcsc, mpn, mfg, desc, mtype)].append(ref)

        if ref in pos_lookup:
            r = pos_lookup[ref]
            x_mm = float(r["PosX"])
            y_mm = float(r["PosY"])
            rot = float(r["Rot"]) % 360.0
            layer = "Top" if r["Side"].strip().lower().startswith("t") else "Bottom"
        else:
            pos = fp.GetPosition()
            x_mm = pcbnew.ToMM(pos.x)
            y_mm = -pcbnew.ToMM(pos.y)
            rot = fp.GetOrientationDegrees() % 360.0
            layer = "Top" if fp.GetLayer() == pcbnew.F_Cu else "Bottom"

        jlc_cpl_rows.append([ref, f"{x_mm:.4f}mm", f"{y_mm:.4f}mm", layer, f"{rot:.2f}"])
        pcbway_cpl_rows.append([ref, fp_name, f"{x_mm:.4f}", f"{y_mm:.4f}", layer, f"{rot:.2f}", val])

    # Write JLCPCB BOM & CPL
    jlc_bom = jlc_dir / f"phonic_aegis_{rev_tag}_JLCPCB_BOM.csv"
    with open(jlc_bom, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Comment", "Designator", "Footprint", "JLCPCB Part #"])
        for (val, fp_name, lcsc, mpn, mfg, desc, mtype), refs in sorted(bom_groups.items()):
            w.writerow([val, ", ".join(refs), fp_name, lcsc])

    jlc_cpl = jlc_dir / f"phonic_aegis_{rev_tag}_JLCPCB_CPL.csv"
    with open(jlc_cpl, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        w.writerows(jlc_cpl_rows)

    # Write PCBWay BOM & Centroid
    pcbway_bom = pcbway_dir / f"phonic_aegis_{rev_tag}_PCBWay_BOM.csv"
    with open(pcbway_bom, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Item #", "Designator", "Qty", "Manufacturer", "Mfg Part #", "Description / Value", "Package", "Type", "Supplier Part #"])
        for idx, ((val, fp_name, lcsc, mpn, mfg, desc, mtype), refs) in enumerate(sorted(bom_groups.items()), 1):
            w.writerow([idx, ", ".join(refs), len(refs), mfg, mpn, desc, fp_name, mtype, lcsc])

    pcbway_cpl = pcbway_dir / f"phonic_aegis_{rev_tag}_PCBWay_Centroid.csv"
    with open(pcbway_cpl, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Designator", "Footprint", "Mid X(mm)", "Mid Y(mm)", "Layer", "Rotation", "Comment"])
        w.writerows(pcbway_cpl_rows)

    total_parts = sum(counts.values())
    print(f"[OK  ] Generated JLCPCB & PCBWay BOM/CPL ({len(bom_groups)} unique lines, {total_parts} parts)")

    # 7. Package Fabrication Gerber ZIPs
    jlc_zip = jlc_dir / f"phonic_aegis_{rev_tag}_JLCPCB_Gerbers.zip"
    pcbway_zip = pcbway_dir / f"phonic_aegis_{rev_tag}_PCBWay_Gerbers.zip"
    gerber_files = sorted(p for p in gerber_dir.iterdir() if p.is_file() and p.suffix.lower() != ".pdf")
    all_fab_files = sorted(p for p in gerber_dir.iterdir() if p.is_file())

    with zipfile.ZipFile(jlc_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for fp in gerber_files:
            zf.write(fp, fp.name)

    with zipfile.ZipFile(pcbway_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for fp in all_fab_files:
            zf.write(fp, fp.name)

    # 8. Write SHA-256 Manifest & Master Release Archive
    manifest = out_dir / "MANIFEST_SHA256.txt"
    deliverables = sorted(
        p for p in out_dir.rglob("*")
        if p.is_file() and "_raw_" not in p.parts and p.name != manifest.name
    )
    file_hashes = {}
    with open(manifest, "w", encoding="utf-8") as f:
        f.write(f"Phonic Aegis {rev_tag} Manufacturing Release Manifest\n")
        f.write(f"Source PCB : {pcb_file.name}\n")
        f.write(f"Board Size : {w_mm:.2f} mm x {h_mm:.2f} mm\n")
        f.write(f"Stackup    : {cu_count} copper layers ({', '.join(cu_layers)})\n")
        f.write(f"Parts      : {total_parts} total (SMD={counts['SMD']}, THT={counts['THT']}, Hybrid={counts['Hybrid']})\n")
        f.write(f"BOM Lines  : {len(bom_groups)} unique\n\n")
        for p in deliverables:
            rel = str(p.relative_to(out_dir)).replace("\\", "/")
            h = sha256_file(p)
            file_hashes[rel] = {"sha256": h, "bytes": p.stat().st_size}
            f.write(f"{h}  {rel} ({p.stat().st_size} bytes)\n")

    master_zip = out_dir / f"phonic_aegis_{rev_tag}_Full_Release_Pack.zip"
    with zipfile.ZipFile(master_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in deliverables + [manifest]:
            zf.write(p, p.relative_to(out_dir))

    if args.summary_json:
        args.summary_json.parent.mkdir(parents=True, exist_ok=True)
        summary = {
            "rev": rev_tag,
            "pcb_file": pcb_file.name,
            "board_w_mm": round(w_mm, 2),
            "board_h_mm": round(h_mm, 2),
            "copper_layers": cu_count,
            "total_parts": total_parts,
            "smd_parts": counts["SMD"],
            "tht_parts": counts["THT"],
            "hybrid_parts": counts["Hybrid"],
            "unique_bom_lines": len(bom_groups),
            "gerber_file_count": len(gerber_files),
            "master_zip_name": master_zip.name,
            "master_zip_sha256": sha256_file(master_zip),
            "deliverables": file_hashes,
        }
        args.summary_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print(f"\n================ MANUFACTURING RELEASE SUMMARY ({rev_tag}) ================")
    print(f"Board Size   : {w_mm:.2f} mm x {h_mm:.2f} mm ({cu_count}-layer)")
    print(f"Components   : {total_parts} total | SMD: {counts['SMD']} | THT: {counts['THT']} | Unique BOM lines: {len(bom_groups)}")
    print(f"Gerber Files : {len(gerber_files)} files packed")
    print(f"JLCPCB Pack  : {jlc_dir}")
    print(f"PCBWay Pack  : {pcbway_dir}")
    print(f"Master ZIP   : {master_zip}")
    print("======================================================================")
    return 0


if __name__ == "__main__":
    sys.exit(main())