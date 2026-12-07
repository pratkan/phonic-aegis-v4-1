import csv
import hashlib
import os
import shutil
import subprocess
import sys
import zipfile
from collections import defaultdict
from pathlib import Path

import pcbnew

ROOT = Path(__file__).resolve().parent.parent
PCB_FILE = ROOT / "phonic_aegis_v4_1.kicad_pcb"
SCH_FILE = ROOT / "phonic_aegis_v4_1.kicad_sch"
KICAD_CLI = Path(r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe")

OUT_DIR = ROOT / "release" / "mfg_v4_1"
GERBER_DIR = OUT_DIR / "_raw_gerbers"
JLC_DIR = OUT_DIR / "JLCPCB"
PCBWAY_DIR = OUT_DIR / "PCBWay"
RAW_DIR = OUT_DIR / "_raw_exports"


def run_cli(args, label):
    cmd = [str(KICAD_CLI)] + args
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


def get_fp_field(fp, names):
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


def fp_mount_type(fp):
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


def is_excluded(fp):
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


def load_sch_fields():
    """Optionally enrich PCB footprint metadata with schematic BOM fields (LCSC, MPN, Manufacturer)."""
    meta = {}
    if not SCH_FILE.exists():
        return meta
    raw_bom = RAW_DIR / "sch_bom_raw.csv"
    cmd = [
        str(KICAD_CLI),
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
        str(SCH_FILE),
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


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    if not PCB_FILE.exists():
        print(f"[FAIL] PCB file not found: {PCB_FILE}")
        sys.exit(1)

    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)
    for d in (GERBER_DIR, JLC_DIR, PCBWAY_DIR, RAW_DIR):
        d.mkdir(parents=True, exist_ok=True)

    # 1. Release DRC Gate
    drc_rpt = OUT_DIR / "DRC_RELEASE_GATE.rpt"
    run_cli(
        ["pcb", "drc", "--severity-all", "--exit-code-violations", "-o", str(drc_rpt), str(PCB_FILE)],
        "DRC Release Gate (0 violations required)",
    )

    # 2. Inspect board stackup & dimensions
    board = pcbnew.LoadBoard(str(PCB_FILE))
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
    print(f"[INFO] Board: {w_mm:.2f} x {h_mm:.2f} mm | {cu_count}-layer | Layers: {layer_arg}")

    # 3. Export Gerbers (RS-274X + Protel extensions) & Excellon Drills
    run_cli(
        [
            "pcb",
            "export",
            "gerbers",
            "--output",
            str(GERBER_DIR) + os.sep,
            "--layers",
            layer_arg,
            "--subtract-soldermask",
            "--no-x2",
            str(PCB_FILE),
        ],
        "Export RS-274X Gerbers",
    )

    run_cli(
        [
            "pcb",
            "export",
            "drill",
            "--output",
            str(GERBER_DIR) + os.sep,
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
            str(PCB_FILE),
        ],
        "Export Excellon PTH/NPTH Drills + Drill Map",
    )

    # 4. Export Assembly Drawings (Top & Bottom PDF) & 3D STEP
    for side, layers, extra in [
        ("Top", f"{board.GetLayerName(pcbnew.F_Fab)},{board.GetLayerName(pcbnew.F_SilkS)},{board.GetLayerName(pcbnew.Edge_Cuts)}", []),
        ("Bottom", f"{board.GetLayerName(pcbnew.B_Fab)},{board.GetLayerName(pcbnew.B_SilkS)},{board.GetLayerName(pcbnew.Edge_Cuts)}", ["--mirror"]),
    ]:
        pdf_out = PCBWAY_DIR / f"phonic_aegis_v4_1_Assembly_{side}.pdf"
        run_cli(
            ["pcb", "export", "pdf", "--output", str(pdf_out), "--layers", layers, "--black-and-white"] + extra + [str(PCB_FILE)],
            f"Export Assembly Drawing ({side} PDF)",
        )

    step_out = OUT_DIR / "phonic_aegis_v4_1.step"
    step_res = subprocess.run(
        [str(KICAD_CLI), "pcb", "export", "step", "--subst-models", "--output", str(step_out), str(PCB_FILE)],
        capture_output=True,
        text=True,
    )
    if step_res.returncode == 0 and step_out.exists():
        print("[OK  ] Export 3D STEP Model")
    else:
        print("[WARN] 3D STEP export skipped/incomplete (missing 3D models do not affect fabrication)")

    # 5. Export raw Pick-and-Place CSV from KiCad CLI
    raw_pos = RAW_DIR / "kicad_pos_raw.csv"
    run_cli(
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
            str(PCB_FILE),
        ],
        "Export Raw Pick-and-Place CSV",
    )

    pos_lookup = {}
    with open(raw_pos, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            ref = row["Ref"].strip()
            pos_lookup[ref] = row

    sch_meta = load_sch_fields()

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

        # Position / Rotation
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
    jlc_bom = JLC_DIR / "phonic_aegis_v4_1_JLCPCB_BOM.csv"
    with open(jlc_bom, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Comment", "Designator", "Footprint", "JLCPCB Part #"])
        for (val, fp_name, lcsc, mpn, mfg, desc, mtype), refs in sorted(bom_groups.items()):
            w.writerow([val, ", ".join(refs), fp_name, lcsc])

    jlc_cpl = JLC_DIR / "phonic_aegis_v4_1_JLCPCB_CPL.csv"
    with open(jlc_cpl, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        w.writerows(jlc_cpl_rows)

    # Write PCBWay BOM & Centroid
    pcbway_bom = PCBWAY_DIR / "phonic_aegis_v4_1_PCBWay_BOM.csv"
    with open(pcbway_bom, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Item #", "Designator", "Qty", "Manufacturer", "Mfg Part #", "Description / Value", "Package", "Type", "Supplier Part #"])
        for idx, ((val, fp_name, lcsc, mpn, mfg, desc, mtype), refs) in enumerate(sorted(bom_groups.items()), 1):
            w.writerow([idx, ", ".join(refs), len(refs), mfg, mpn, desc, fp_name, mtype, lcsc])

    pcbway_cpl = PCBWAY_DIR / "phonic_aegis_v4_1_PCBWay_Centroid.csv"
    with open(pcbway_cpl, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Designator", "Footprint", "Mid X(mm)", "Mid Y(mm)", "Layer", "Rotation", "Comment"])
        w.writerows(pcbway_cpl_rows)

    print(f"[OK  ] Generated JLCPCB & PCBWay BOM/CPL ({len(bom_groups)} unique lines, {sum(counts.values())} parts)")

    # 7. Package Fabrication Gerber ZIPs
    jlc_zip = JLC_DIR / "phonic_aegis_v4_1_JLCPCB_Gerbers.zip"
    pcbway_zip = PCBWAY_DIR / "phonic_aegis_v4_1_PCBWay_Gerbers.zip"
    gerber_files = sorted(p for p in GERBER_DIR.iterdir() if p.is_file() and p.suffix.lower() != ".pdf")
    all_fab_files = sorted(p for p in GERBER_DIR.iterdir() if p.is_file())

    with zipfile.ZipFile(jlc_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for fp in gerber_files:
            zf.write(fp, fp.name)

    with zipfile.ZipFile(pcbway_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for fp in all_fab_files:
            zf.write(fp, fp.name)

    # 8. Write SHA-256 Manifest & Master Release Archive
    manifest = OUT_DIR / "MANIFEST_SHA256.txt"
    deliverables = sorted(
        p for p in OUT_DIR.rglob("*")
        if p.is_file() and "_raw_" not in p.parts and p.name != manifest.name
    )
    with open(manifest, "w", encoding="utf-8") as f:
        f.write(f"Phonic Aegis v4.1 Manufacturing Release Manifest\n")
        f.write(f"Board Size : {w_mm:.2f} mm x {h_mm:.2f} mm\n")
        f.write(f"Stackup    : {cu_count} copper layers ({', '.join(cu_layers)})\n")
        f.write(f"Parts      : {sum(counts.values())} total (SMD={counts['SMD']}, THT={counts['THT']}, Hybrid={counts['Hybrid']})\n")
        f.write(f"BOM Lines  : {len(bom_groups)} unique\n\n")
        for p in deliverables:
            rel = p.relative_to(OUT_DIR)
            f.write(f"{sha256_file(p)}  {rel} ({p.stat().st_size} bytes)\n")

    master_zip = OUT_DIR / "phonic_aegis_v4_1_Full_Release_Pack.zip"
    with zipfile.ZipFile(master_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in deliverables + [manifest]:
            zf.write(p, p.relative_to(OUT_DIR))

    print("\n================ MANUFACTURING RELEASE SUMMARY ================")
    print(f"Board Size   : {w_mm:.2f} mm x {h_mm:.2f} mm ({cu_count}-layer)")
    print(f"Components   : {sum(counts.values())} total | SMD: {counts['SMD']} | THT: {counts['THT']} | Unique BOM lines: {len(bom_groups)}")
    print(f"Gerber Files : {len(gerber_files)} files packed")
    print(f"JLCPCB Pack  : {JLC_DIR}")
    print(f"PCBWay Pack  : {PCBWAY_DIR}")
    print(f"Master ZIP   : {master_zip}")
    print("===============================================================")


if __name__ == "__main__":
    main()
