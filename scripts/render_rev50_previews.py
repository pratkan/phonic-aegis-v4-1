#!/usr/bin/env python3
"""
PHONIC AEGIS REV 5.0 -- VISUAL PREVIEW RENDERER (OPTION B DUAL-BOARD)
Renders high-resolution 3D PNG and 2D vector SVG inspection views via KiCad 9.0
kicad-cli into release/rev50_option_b/previews/:
  - Board A (rev50_array, 2L): Top/Bottom/Iso 3D PNGs + Top/Bottom SVGs
  - Board B (rev50_main, 4L):  Top/Bottom/Iso 3D PNGs + Top/Bottom/In1/In2 SVGs
  - Offline visual inspection sheet: release/rev50_option_b/previews/index.html

Optional CLI flags:
  --fast     Use --quality basic instead of raytraced --quality high
  --width    PNG width in pixels (default: 2400)
  --height   PNG height in pixels (default: 2080)
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import html
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "release" / "rev50_option_b" / "previews"

BOARDS: list[dict[str, Any]] = [
    {
        "id": "rev50_array",
        "title": "Board A -- Front Transducer Array (2-Layer, 180x155 mm)",
        "pcb": ROOT / "hardware" / "rev50_array" / "phonic_aegis_v5_0_array.kicad_pcb",
        "svg_views": [
            ("svg_top", "Top Copper + Mask + Silk (SVG)", "F.Cu,F.Mask,F.Silkscreen,Edge.Cuts", False),
            ("svg_bottom", "Bottom Copper + Mask + Silk, Mirrored (SVG)", "B.Cu,B.Mask,B.Silkscreen,Edge.Cuts", True),
        ],
    },
    {
        "id": "rev50_main",
        "title": "Board B -- Rear Motherboard (4-Layer, 180x155 mm)",
        "pcb": ROOT / "hardware" / "rev50_main" / "phonic_aegis_v5_0_main.kicad_pcb",
        "svg_views": [
            ("svg_top", "Top Copper + Mask + Silk (SVG)", "F.Cu,F.Mask,F.Silkscreen,Edge.Cuts", False),
            ("svg_bottom", "Bottom Copper + Mask + Silk, Mirrored (SVG)", "B.Cu,B.Mask,B.Silkscreen,Edge.Cuts", True),
            ("svg_in1_gnd", "In1.Cu Solid GND Plane (SVG)", "In1.Cu,Edge.Cuts", False),
            ("svg_in2_pwr", "In2.Cu Split Power Zones (SVG)", "In2.Cu,Edge.Cuts", False),
        ],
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


def run_cli(cmd: list[str], label: str) -> float:
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True)
    dt = time.perf_counter() - t0
    if proc.returncode != 0:
        raise RuntimeError(
            f"{label} failed (exit {proc.returncode}):\n"
            f"  CMD: {' '.join(cmd)}\n"
            f"  STDERR: {proc.stderr.strip()}\n"
            f"  STDOUT: {proc.stdout.strip()}"
        )
    return dt


def detect_render_flags(kcli: str) -> set[str]:
    """Inspect kicad-cli pcb render --help so optional flags adapt cleanly across 9.0.x builds."""
    proc = subprocess.run([kcli, "pcb", "render", "--help"], capture_output=True, text=True)
    help_txt = (proc.stdout or "") + "\n" + (proc.stderr or "")
    supported: set[str] = set()
    for flag in ("--perspective", "--floor", "--zoom", "--rotate", "--background", "--quality"):
        if flag in help_txt:
            supported.add(flag)
    return supported


def render_3d_png(
    kcli: str,
    pcb: Path,
    out_png: Path,
    side: str,
    width: int,
    height: int,
    quality: str,
    flags: set[str],
    rotate: str | None = None,
    zoom: float = 0.94,
    perspective: bool = False,
) -> float:
    cmd = [
        kcli,
        "pcb",
        "render",
        "--output",
        str(out_png),
        "--side",
        side,
        "--width",
        str(width),
        "--height",
        str(height),
    ]
    if "--quality" in flags:
        cmd.extend(["--quality", quality])
    if "--background" in flags:
        cmd.extend(["--background", "opaque"])
    if "--zoom" in flags:
        cmd.extend(["--zoom", f"{zoom:.2f}"])
    if rotate and "--rotate" in flags:
        cmd.extend(["--rotate", rotate])
    if perspective and "--perspective" in flags:
        cmd.append("--perspective")
    cmd.append(str(pcb))
    return run_cli(cmd, out_png.name)


def export_2d_svg(kcli: str, pcb: Path, out_svg: Path, layers: str, mirror: bool) -> float:
    cmd = [
        kcli,
        "pcb",
        "export",
        "svg",
        "--output",
        str(out_svg),
        "--layers",
        layers,
        "--page-size-mode",
        "2",
        "--exclude-drawing-sheet",
    ]
    if mirror:
        cmd.append("--mirror")
    cmd.append(str(pcb))
    return run_cli(cmd, out_svg.name)


def write_gallery_html(
    out_html: Path,
    sections: list[dict[str, Any]],
    kicad_ver: str,
    quality: str,
    width: int,
    height: int,
) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    parts = [
        "<!DOCTYPE html>",
        "<html lang='en'><head><meta charset='utf-8'>",
        "<title>Phonic Aegis Rev 5.0 (Option B) -- PCB Visual Inspection</title>",
        "<style>",
        "body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#0f1419;color:#e6edf3;margin:0;padding:24px;}",
        "h1{margin:0 0 6px;font-size:22px;}",
        ".meta{color:#8b949e;font-size:13px;margin-bottom:24px;}",
        "h2{margin:28px 0 12px;padding-bottom:6px;border-bottom:1px solid #30363d;font-size:18px;}",
        ".grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:16px;}",
        ".card{background:#161b22;border:1px solid #30363d;border-radius:8px;overflow:hidden;display:flex;flex-direction:column;}",
        ".card a{display:block;background:#0b0f14;padding:10px;text-align:center;}",
        ".card img{max-width:100%;height:auto;max-height:360px;object-fit:contain;border-radius:4px;}",
        ".cap{padding:10px 12px;font-size:13px;display:flex;justify-content:space-between;gap:8px;border-top:1px solid #21262d;}",
        ".cap span.sz{color:#8b949e;white-space:nowrap;}",
        "</style></head><body>",
        "<h1>Phonic Aegis Rev 5.0 (Option B) -- Dual-Board Inspection Gallery</h1>",
        f"<div class='meta'>Generated {html.escape(ts)} | KiCad CLI {html.escape(kicad_ver)} | "
        f"3D PNG: {width}x{height}px (quality={html.escape(quality)}) | Click any image to open full resolution</div>",
    ]
    for sec in sections:
        parts.append(f"<h2>{html.escape(sec['title'])}</h2><div class='grid'>")
        for item in sec["items"]:
            fname = html.escape(item["file"])
            label = html.escape(item["label"])
            kb = item["bytes"] / 1024.0
            parts.append(
                f"<div class='card'><a href='{fname}' target='_blank'>"
                f"<img src='{fname}' alt='{label}' loading='lazy'></a>"
                f"<div class='cap'><span>{label}</span><span class='sz'>{kb:,.1f} KB</span></div></div>"
            )
        parts.append("</div>")
    parts.append("</body></html>")
    out_html.write_text("\n".join(parts), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Render 3D PNG & 2D SVG previews for Phonic Aegis Rev 5.0.")
    parser.add_argument("--fast", action="store_true", help="Use --quality basic instead of raytraced --quality high")
    parser.add_argument("--width", type=int, default=2400, help="3D PNG width in pixels (default: 2400)")
    parser.add_argument("--height", type=int, default=2080, help="3D PNG height in pixels (default: 2080)")
    args = parser.parse_args()

    kcli = find_kicad_cli()
    ver_proc = subprocess.run([kcli, "version"], capture_output=True, text=True, check=True)
    kicad_ver = ver_proc.stdout.strip()
    render_flags = detect_render_flags(kcli)
    quality = "basic" if args.fast else "high"

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    gallery_sections: list[dict[str, Any]] = []
    total_files = 0

    print("=" * 78)
    print("PHONIC AEGIS REV 5.0 -- VISUAL PREVIEW RENDERER (OPTION B)")
    print("=" * 78)
    print(f"KiCad CLI         : {kicad_ver}")
    print(f"Output Folder     : {OUT_DIR.relative_to(ROOT)}")
    print(f"3D Render Profile : {args.width}x{args.height}px, quality={quality}")
    print("-" * 78)

    for spec in BOARDS:
        pcb: Path = spec["pcb"]
        if not pcb.exists():
            raise FileNotFoundError(f"Missing PCB file: {pcb}")

        bid = spec["id"]
        print(f"[{bid}] {spec['title']}")
        sec_items: list[dict[str, Any]] = []

        png_jobs = [
            ("3d_top", "Top 3D Render (PNG)", "top", args.width, args.height, None, 0.94, False),
            ("3d_bottom", "Bottom 3D Render (PNG)", "bottom", args.width, args.height, None, 0.94, False),
            ("3d_iso", "Isometric 3D Render (PNG)", "top", args.width, int(args.height * 0.88), "325,0,25", 0.85, True),
        ]
        for suffix, label, side, w, h, rot, zm, persp in png_jobs:
            out_png = OUT_DIR / f"{bid}_{suffix}.png"
            dt = 0.0 if (out_png.exists() and out_png.stat().st_size > 0) else render_3d_png(kcli, pcb, out_png, side, w, h, quality, render_flags, rotate=rot, zoom=zm, perspective=persp)
            sz = out_png.stat().st_size
            print(f"  [PNG] {out_png.name:<34} {sz / 1024:8.1f} KB  ({dt:.1f}s)")
            sec_items.append({"file": out_png.name, "label": label, "bytes": sz})
            total_files += 1

        for suffix, label, layers, mirror in spec["svg_views"]:
            out_svg = OUT_DIR / f"{bid}_{suffix}.svg"
            dt = export_2d_svg(kcli, pcb, out_svg, layers, mirror)
            sz = out_svg.stat().st_size
            print(f"  [SVG] {out_svg.name:<34} {sz / 1024:8.1f} KB  ({dt:.1f}s)")
            sec_items.append({"file": out_svg.name, "label": label, "bytes": sz})
            total_files += 1

        gallery_sections.append({"title": spec["title"], "items": sec_items})

    gallery_html = OUT_DIR / "index.html"
    write_gallery_html(gallery_html, gallery_sections, kicad_ver, quality, args.width, args.height)

    print("-" * 78)
    print(f"Rendered Assets   : {total_files} files (6 PNG + 6 SVG)")
    print(f"Inspection Gallery: {gallery_html.relative_to(ROOT)}")
    print("Tip               : Run `start release\\rev50_option_b\\previews\\index.html` to view in browser.")
    print("=" * 78)
    return 0


if __name__ == "__main__":
    sys.exit(main())