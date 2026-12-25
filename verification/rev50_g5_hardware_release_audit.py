#!/usr/bin/env python3
"""
PHONIC AEGIS REV 5.0 -- GATE G5 DUAL-BOARD HARDWARE RELEASE AUDIT (OPTION B)
Audits both boards of the Rev 5.0 Option B mezzanine stack as a single release:
  - Board A (Front Transducer Array): hardware/rev50_array/phonic_aegis_v5_0_array.*
  - Board B (Rear Motherboard):       hardware/rev50_main/phonic_aegis_v5_0_main.*

Checks enforced:
  G5.1  Artifact presence & KiCad 9.0 tool availability
  G5.2  Schematic ERC (0 errors on both Board A and Board B)
  G5.3  PCB DRC + Schematic Parity (0 errors, 0 unconnected, 0 parity errors on both boards)
  G5.4  Outline & stackup geometry (180.0 x 155.0 mm match <= 0.05 mm; Board B 4-layer + zones)
  G5.5  M3 mounting hole alignment (H1..H4 center-to-center delta <= 0.02 mm)
  G5.6  Pin-for-pin mezzanine mating (J_MEZZ_HV & J_MEZZ_TOF 22/22 pins, <= 0.02 mm, exact nets)
  G5.7  HV channel & key-subsystem sanity (HV_40KHZ_CH0..7 width >= 0.35 mm, U_DRV0..7, U_MCU1)

Writes machine-readable audit report to:
  verification/rev50_g5_dual_board_audit_report.json
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any

import pcbnew

ROOT = Path(__file__).resolve().parent.parent
REPORT_PATH = ROOT / "verification" / "rev50_g5_dual_board_audit_report.json"

BOARDS = {
    "Board A (Array)": {
        "key": "rev50_array",
        "dir": ROOT / "hardware" / "rev50_array",
        "sch": ROOT / "hardware" / "rev50_array" / "phonic_aegis_v5_0_array.kicad_sch",
        "pcb": ROOT / "hardware" / "rev50_array" / "phonic_aegis_v5_0_array.kicad_pcb",
        "min_copper_layers": 2,
    },
    "Board B (Main)": {
        "key": "rev50_main",
        "dir": ROOT / "hardware" / "rev50_main",
        "sch": ROOT / "hardware" / "rev50_main" / "phonic_aegis_v5_0_main.kicad_sch",
        "pcb": ROOT / "hardware" / "rev50_main" / "phonic_aegis_v5_0_main.kicad_pcb",
        "min_copper_layers": 4,
    },
}

EXPECTED_W_MM = 180.0
EXPECTED_H_MM = 155.0
OUTLINE_TOL_MM = 0.05
MECH_TOL_MM = 0.02
HV_MIN_WIDTH_MM = 0.35
MOUNTING_HOLES = ("H1", "H2", "H3", "H4")
MEZZ_REFS = ("J_MEZZ_HV", "J_MEZZ_TOF")
EXPECTED_MEZZ_PINS = 22
REQUIRED_IN2_NETS = ("PWR_24V", "V_BUS_DYN", "PWR_12V", "PWR_3V3")
REQUIRED_HV_NETS = tuple(f"HV_40KHZ_CH{i}" for i in range(8))


@dataclass
class CheckResult:
    gate: str
    name: str
    passed: bool
    summary: str
    details: dict[str, Any]


def find_kicad_cli() -> str | None:
    found = shutil.which("kicad-cli")
    for cand in (
        Path(found) if found else None,
        Path(r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe"),
        Path(r"C:\Program Files\KiCad\8.0\bin\kicad-cli.exe"),
    ):
        if cand and cand.exists():
            return str(cand)
    return None


def fp_xy_mm(fp: pcbnew.FOOTPRINT) -> tuple[float, float]:
    pos = fp.GetPosition()
    return float(pcbnew.ToMM(pos.x)), float(pcbnew.ToMM(pos.y))


def pad_xy_mm(pad: pcbnew.PAD) -> tuple[float, float]:
    pos = pad.GetPosition()
    return float(pcbnew.ToMM(pos.x)), float(pcbnew.ToMM(pos.y))


def get_edge_bbox_mm(board: pcbnew.BOARD) -> tuple[float, float, float, float]:
    xs, ys = [], []
    for d in board.GetDrawings():
        if d.GetLayer() == pcbnew.Edge_Cuts:
            s, e = d.GetStart(), d.GetEnd()
            xs += [float(pcbnew.ToMM(s.x)), float(pcbnew.ToMM(e.x))]
            ys += [float(pcbnew.ToMM(s.y)), float(pcbnew.ToMM(e.y))]
    if xs and ys:
        return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)
    bb = board.GetBoardEdgesBoundingBox()
    return float(pcbnew.ToMM(bb.GetX())), float(pcbnew.ToMM(bb.GetY())), float(pcbnew.ToMM(bb.GetWidth())), float(pcbnew.ToMM(bb.GetHeight()))


def run_sch_erc(kcli: str, sch_path: Path) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as td:
        out_json = Path(td) / "erc.json"
        proc = subprocess.run(
            [kcli, "sch", "erc", "--format", "json", "--severity-all", "-o", str(out_json), str(sch_path)],
            capture_output=True,
            text=True,
        )
        if not out_json.exists():
            return {
                "ok": False,
                "errors": -1,
                "warnings": -1,
                "error_types": {},
                "warning_types": {},
                "stderr": proc.stderr.strip(),
            }
        data = json.loads(out_json.read_text(encoding="utf-8"))
        violations: list[dict[str, Any]] = []
        if isinstance(data.get("violations"), list):
            violations.extend(data["violations"])
        for sheet in data.get("sheets", []):
            if isinstance(sheet.get("violations"), list):
                violations.extend(sheet["violations"])

        errs = [v for v in violations if str(v.get("severity", "")).lower() == "error"]
        warns = [v for v in violations if str(v.get("severity", "")).lower() == "warning"]
        return {
            "ok": len(errs) == 0,
            "errors": len(errs),
            "warnings": len(warns),
            "error_types": dict(Counter(v.get("type", "unknown") for v in errs)),
            "warning_types": dict(Counter(v.get("type", "unknown") for v in warns)),
            "sample_errors": [v.get("description", "") for v in errs[:10]],
        }


def run_pcb_drc(kcli: str, pcb_path: Path) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as td:
        out_json = Path(td) / "drc.json"
        proc = subprocess.run(
            [
                kcli,
                "pcb",
                "drc",
                "--schematic-parity",
                "--format",
                "json",
                "--severity-all",
                "-o",
                str(out_json),
                str(pcb_path),
            ],
            capture_output=True,
            text=True,
        )
        if not out_json.exists():
            return {
                "ok": False,
                "errors": -1,
                "warnings": -1,
                "unconnected": -1,
                "parity_errors": -1,
                "error_types": {},
                "warning_types": {},
                "stderr": proc.stderr.strip(),
            }
        data = json.loads(out_json.read_text(encoding="utf-8"))
        vlist = data.get("violations", [])
        errs = [v for v in vlist if str(v.get("severity", "")).lower() == "error"]
        warns = [v for v in vlist if str(v.get("severity", "")).lower() == "warning"]
        unconn = data.get("unconnected_items", [])
        parity = [
            x
            for x in data.get("schematic_parity", [])
            if str(x.get("severity", "error")).lower() == "error"
        ]
        ok = (len(errs) == 0) and (len(unconn) == 0) and (len(parity) == 0)
        return {
            "ok": ok,
            "errors": len(errs),
            "warnings": len(warns),
            "unconnected": len(unconn),
            "parity_errors": len(parity),
            "error_types": dict(Counter(v.get("type", "unknown") for v in errs)),
            "warning_types": dict(Counter(v.get("type", "unknown") for v in warns)),
            "sample_errors": [v.get("description", "") for v in errs[:10]],
            "sample_unconnected": [u.get("description", "") for u in unconn[:10]],
            "sample_parity": [p.get("description", "") for p in parity[:10]],
        }


def collect_board_stats(board: pcbnew.BOARD) -> dict[str, Any]:
    tracks = 0
    vias = 0
    hv_min_w: dict[str, float] = {}
    for item in board.GetTracks():
        cls = item.GetClass()
        if cls == "PCB_VIA":
            vias += 1
        else:
            tracks += 1
            nm = item.GetNetname()
            if nm in REQUIRED_HV_NETS:
                w = float(pcbnew.ToMM(item.GetWidth()))
                hv_min_w[nm] = min(hv_min_w.get(nm, 1e9), w)

    zones_by_layer: dict[str, list[str]] = {}
    for z in board.Zones():
        net = z.GetNetname()
        for lid, lname in ((pcbnew.F_Cu, 'F.Cu'), (pcbnew.In1_Cu, 'In1.Cu'), (pcbnew.In2_Cu, 'In2.Cu'), (pcbnew.B_Cu, 'B.Cu')):
            if z.IsOnLayer(lid):
                zones_by_layer.setdefault(lname, []).append(net)

    fps = list(board.GetFootprints())
    pads = sum(len(list(fp.Pads())) for fp in fps)
    x0, y0, w, h = get_edge_bbox_mm(board)
    return {
        "copper_layers": int(board.GetCopperLayerCount()),
        "footprints": len(fps),
        "pads": pads,
        "tracks": tracks,
        "vias": vias,
        "zones_total": len(list(board.Zones())),
        "zones_by_layer": zones_by_layer,
        "bbox_mm": {"x": round(x0, 4), "y": round(y0, 4), "w": round(w, 4), "h": round(h, 4)},
        "hv_min_track_width_mm": {k: round(v, 4) for k, v in sorted(hv_min_w.items())},
        "refs": sorted(fp.GetReference() for fp in fps),
    }


def check_mounting_holes(ba: pcbnew.BOARD, bm: pcbnew.BOARD) -> CheckResult:
    fa_map = {fp.GetReference(): fp_xy_mm(fp) for fp in ba.GetFootprints() if fp.GetReference() in MOUNTING_HOLES}
    fm_map = {fp.GetReference(): fp_xy_mm(fp) for fp in bm.GetFootprints() if fp.GetReference() in MOUNTING_HOLES}

    missing_a = [h for h in MOUNTING_HOLES if h not in fa_map]
    missing_b = [h for h in MOUNTING_HOLES if h not in fm_map]
    if missing_a or missing_b:
        return CheckResult(
            gate="G5.5",
            name="M3 Mounting Hole Alignment (H1..H4)",
            passed=False,
            summary=f"Missing holes: Board A={missing_a}, Board B={missing_b}",
            details={"missing_a": missing_a, "missing_b": missing_b},
        )

    deltas: dict[str, dict[str, Any]] = {}
    max_delta = 0.0
    for h in MOUNTING_HOLES:
        ax, ay = fa_map[h]
        bx, by = fm_map[h]
        d = math.hypot(ax - bx, ay - by)
        max_delta = max(max_delta, d)
        deltas[h] = {
            "board_a_mm": [round(ax, 4), round(ay, 4)],
            "board_b_mm": [round(bx, 4), round(by, 4)],
            "delta_mm": round(d, 4),
        }

    ok = max_delta <= MECH_TOL_MM
    return CheckResult(
        gate="G5.5",
        name="M3 Mounting Hole Alignment (H1..H4)",
        passed=ok,
        summary=f"4/4 M3 holes aligned, max delta = {max_delta:.4f} mm (limit <= {MECH_TOL_MM:.2f} mm)",
        details={"max_delta_mm": round(max_delta, 4), "holes": deltas},
    )


def check_mezzanine_mating(ba: pcbnew.BOARD, bm: pcbnew.BOARD) -> CheckResult:
    fa_by_ref = {fp.GetReference(): fp for fp in ba.GetFootprints()}
    fm_by_ref = {fp.GetReference(): fp for fp in bm.GetFootprints()}

    mismatches: list[str] = []
    matched_nets: list[str] = []
    per_conn: dict[str, Any] = {}
    max_delta = 0.0
    total_checked = 0

    for ref in MEZZ_REFS:
        fa = fa_by_ref.get(ref)
        fm = fm_by_ref.get(ref)
        if fa is None or fm is None:
            mismatches.append(f"Missing {ref} (A={'OK' if fa else 'MISSING'}, B={'OK' if fm else 'MISSING'})")
            continue

        pads_a = list(fa.Pads())
        pads_b = [(idx, pad_xy_mm(p), p.GetNetname(), p.GetNumber()) for idx, p in enumerate(fm.Pads())]
        used_b: set[int] = set()
        conn_max = 0.0
        conn_pins = 0

        if len(pads_a) != len(pads_b):
            mismatches.append(f"{ref}: pad count mismatch (A={len(pads_a)}, B={len(pads_b)})")

        for pa in pads_a:
            ax, ay = pad_xy_mm(pa)
            anet = pa.GetNetname()
            anum = pa.GetNumber()
            avail = [item for item in pads_b if item[0] not in used_b]
            if not avail:
                mismatches.append(f"{ref} pin {anum}: no remaining B pad to mate")
                continue
            bidx, (bx, by), bnet, bnum = min(avail, key=lambda it: math.hypot(it[1][0] - ax, it[1][1] - ay))
            used_b.add(bidx)
            d = math.hypot(bx - ax, by - ay)
            conn_max = max(conn_max, d)
            max_delta = max(max_delta, d)
            conn_pins += 1
            total_checked += 1
            matched_nets.append(anet)
            if d > MECH_TOL_MM:
                mismatches.append(f"{ref} A:{anum} vs B:{bnum} XY delta {d:.4f} mm > {MECH_TOL_MM:.2f} mm")
            if anet != bnet:
                mismatches.append(f"{ref} A:{anum} ({anet}) != B:{bnum} ({bnet})")

        per_conn[ref] = {"pins": conn_pins, "max_delta_mm": round(conn_max, 4)}

    missing_hv = [n for n in REQUIRED_HV_NETS if n not in matched_nets]
    if missing_hv:
        mismatches.append(f"HV channels missing from mezzanine: {missing_hv}")
    if total_checked != EXPECTED_MEZZ_PINS:
        mismatches.append(f"Expected {EXPECTED_MEZZ_PINS} mezzanine pins, audited {total_checked}")

    ok = len(mismatches) == 0
    return CheckResult(
        gate="G5.6",
        name="Pin-for-Pin Mezzanine Mating (J_MEZZ_HV + J_MEZZ_TOF)",
        passed=ok,
        summary=(
            f"{total_checked}/{EXPECTED_MEZZ_PINS} pins mated, 8/8 HV channels verified, "
            f"max delta = {max_delta:.4f} mm"
            if ok
            else f"FAILED ({len(mismatches)} mismatch(es): {mismatches[0]})"
        ),
        details={
            "pins_checked": total_checked,
            "max_delta_mm": round(max_delta, 4),
            "connectors": per_conn,
            "mismatches": mismatches,
        },
    )


def main() -> int:
    results: list[CheckResult] = []
    kcli = find_kicad_cli()

    # G5.1: Artifact presence & kicad-cli
    missing_files = []
    for label, spec in BOARDS.items():
        for kind in ("sch", "pcb"):
            if not spec[kind].exists():
                missing_files.append(f"{label} {kind}: {spec[kind]}")
    g51_ok = (kcli is not None) and (len(missing_files) == 0)
    results.append(
        CheckResult(
            gate="G5.1",
            name="Artifact Presence & KiCad CLI",
            passed=g51_ok,
            summary=f"All 4 schematic/PCB artifacts present; kicad-cli={kcli}" if g51_ok else f"Missing: {missing_files or 'kicad-cli'}",
            details={"kicad_cli": kcli, "missing_files": missing_files},
        )
    )
    if not g51_ok:
        print("FATAL: Missing required files or kicad-cli. Aborting Gate G5 audit.")
        return 1

    # G5.2: Schematic ERC (both boards)
    erc_details: dict[str, Any] = {}
    erc_ok = True
    erc_parts: list[str] = []
    for label, spec in BOARDS.items():
        res = run_sch_erc(kcli, spec["sch"])
        erc_details[spec["key"]] = res
        erc_ok = erc_ok and res["ok"]
        erc_parts.append(f"{spec['key']}: err={res['errors']}, warn={res['warnings']}")
    results.append(
        CheckResult(
            gate="G5.2",
            name="KiCad 9.0 Schematic ERC (Board A + Board B)",
            passed=erc_ok,
            summary=" | ".join(erc_parts),
            details=erc_details,
        )
    )

    # G5.3: PCB DRC + Schematic Parity (both boards)
    drc_details: dict[str, Any] = {}
    drc_ok = True
    drc_parts: list[str] = []
    for label, spec in BOARDS.items():
        res = run_pcb_drc(kcli, spec["pcb"])
        drc_details[spec["key"]] = res
        drc_ok = drc_ok and res["ok"]
        drc_parts.append(
            f"{spec['key']}: err={res['errors']}, unconn={res['unconnected']}, "
            f"parity={res['parity_errors']}, warn={res['warnings']}"
        )
    results.append(
        CheckResult(
            gate="G5.3",
            name="KiCad 9.0 PCB DRC & Schematic Parity (Board A + Board B)",
            passed=drc_ok,
            summary=" | ".join(drc_parts),
            details=drc_details,
        )
    )

    # Load both PCBs via pcbnew
    ba = pcbnew.LoadBoard(str(BOARDS["Board A (Array)"]["pcb"]))
    bm = pcbnew.LoadBoard(str(BOARDS["Board B (Main)"]["pcb"]))
    stats_a = collect_board_stats(ba)
    stats_b = collect_board_stats(bm)

    # G5.4: Outline & Stackup Geometry
    bba, bbb = stats_a["bbox_mm"], stats_b["bbox_mm"]
    outline_errs: list[str] = []
    for tag, bb in (("Board A", bba), ("Board B", bbb)):
        if abs(bb["w"] - EXPECTED_W_MM) > OUTLINE_TOL_MM or abs(bb["h"] - EXPECTED_H_MM) > OUTLINE_TOL_MM:
            outline_errs.append(f"{tag} size {bb['w']}x{bb['h']} mm != {EXPECTED_W_MM}x{EXPECTED_H_MM} mm")
    for k in ("x", "y", "w", "h"):
        if abs(bba[k] - bbb[k]) > OUTLINE_TOL_MM:
            outline_errs.append(f"Outline {k} delta {abs(bba[k] - bbb[k]):.4f} mm > {OUTLINE_TOL_MM} mm")
    if stats_a["copper_layers"] < BOARDS["Board A (Array)"]["min_copper_layers"]:
        outline_errs.append(f"Board A copper layers={stats_a['copper_layers']} < 2")
    if stats_b["copper_layers"] != 4:
        outline_errs.append(f"Board B copper layers={stats_b['copper_layers']} != 4")

    in1_nets = set(stats_b["zones_by_layer"].get("In1.Cu", []))
    in2_nets = set(stats_b["zones_by_layer"].get("In2.Cu", []))
    if "GND" not in in1_nets:
        outline_errs.append("Board B In1.Cu missing GND plane zone")
    missing_in2 = [n for n in REQUIRED_IN2_NETS if n not in in2_nets]
    if missing_in2:
        outline_errs.append(f"Board B In2.Cu missing power zones: {missing_in2}")

    g54_ok = len(outline_errs) == 0
    results.append(
        CheckResult(
            gate="G5.4",
            name="Outline (180x155 mm) & 4-Layer Stackup/Zones",
            passed=g54_ok,
            summary=(
                f"Both boards {bba['w']:.2f}x{bba['h']:.2f} mm (delta 0.00 mm); "
                f"A={stats_a['copper_layers']}L, B={stats_b['copper_layers']}L (In1 GND + {len(stats_b['zones_by_layer'].get('In2.Cu', []))} In2 zones)"
                if g54_ok
                else f"FAILED: {'; '.join(outline_errs)}"
            ),
            details={"board_a": stats_a, "board_b": stats_b, "errors": outline_errs},
        )
    )

    # G5.5: M3 mounting hole alignment
    results.append(check_mounting_holes(ba, bm))

    # G5.6: Mezzanine mating
    results.append(check_mezzanine_mating(ba, bm))

    # G5.7: HV highway & key subsystem sanity
    subsys_errs: list[str] = []
    refs_b = set(stats_b["refs"])
    if "U_MCU1" not in refs_b:
        subsys_errs.append("Board B missing U_MCU1")
    missing_drvs = [f"U_DRV{i}" for i in range(8) if f"U_DRV{i}" not in refs_b]
    if missing_drvs:
        subsys_errs.append(f"Board B missing gate drivers: {missing_drvs}")

    hv_widths_b = stats_b["hv_min_track_width_mm"]
    missing_hv_trk = [n for n in REQUIRED_HV_NETS if n not in hv_widths_b]
    narrow_hv_trk = {n: w for n, w in hv_widths_b.items() if w < HV_MIN_WIDTH_MM - 1e-4}
    if missing_hv_trk:
        subsys_errs.append(f"Board B missing HV tracks: {missing_hv_trk}")
    if narrow_hv_trk:
        subsys_errs.append(f"Board B HV tracks narrower than {HV_MIN_WIDTH_MM} mm: {narrow_hv_trk}")

    min_hv_w = min(hv_widths_b.values()) if hv_widths_b else 0.0
    g57_ok = len(subsys_errs) == 0
    results.append(
        CheckResult(
            gate="G5.7",
            name="HV Bus Width & Subsystem Presence (Board B)",
            passed=g57_ok,
            summary=(
                f"U_MCU1 + 8/8 U_DRV0..7 present; 8/8 HV_40KHZ tracks min width = {min_hv_w:.2f} mm (>= {HV_MIN_WIDTH_MM:.2f} mm)"
                if g57_ok
                else f"FAILED: {'; '.join(subsys_errs)}"
            ),
            details={"hv_min_track_width_mm": hv_widths_b, "errors": subsys_errs},
        )
    )

    all_passed = all(r.passed for r in results)

    # Save JSON report
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "project": "Phonic Aegis Rev 5.0 (Option B Dual-Board Stack)",
        "audit_gate": "G5_HARDWARE_RELEASE",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "overall_status": "PASS" if all_passed else "FAIL",
        "gates": [asdict(r) for r in results],
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")

    # Print formatted terminal summary
    print("=" * 78)
    print("PHONIC AEGIS REV 5.0 -- GATE G5 DUAL-BOARD HARDWARE RELEASE AUDIT (OPTION B)")
    print("=" * 78)
    for r in results:
        tag = "PASS" if r.passed else "FAIL"
        print(f"[{tag}] {r.gate} | {r.name}")
        print(f"       {r.summary}")
    print("-" * 78)
    print(
        f"Board A (Array)   : {stats_a['footprints']} footprints, {stats_a['tracks']} tracks, "
        f"{stats_a['vias']} vias, {stats_a['zones_total']} zones ({stats_a['copper_layers']}L)"
    )
    print(
        f"Board B (Main)    : {stats_b['footprints']} footprints, {stats_b['tracks']} tracks, "
        f"{stats_b['vias']} vias, {stats_b['zones_total']} zones ({stats_b['copper_layers']}L)"
    )
    print(f"JSON Report       : {REPORT_PATH.relative_to(ROOT)}")
    print(f"GATE G5 VERDICT   : {'PASS (DUAL-BOARD FABRICATION RELEASE APPROVED)' if all_passed else 'FAIL (ACTION REQUIRED)'}")
    print("=" * 78)
    return 0 if all_passed else 1


if __name__ == "__main__":
    sys.exit(main())