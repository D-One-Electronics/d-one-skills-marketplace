#!/usr/bin/env python3
"""Render a PDF page (or image) into overlapping tiles + overview for a vision pass.
Writes tiles/<name>_r{R}c{C}.png, <name>_overview.png and <name>_tiles.json (tile bounds in page points
AND pixel offsets, so tile-local detections can be mapped back to page coords and de-duplicated).
Usage: tile_render.py plan.pdf out_dir [--rows 3 --cols 4 --scale 0.6 --overlap 0.12]"""
import argparse, json, warnings
from pathlib import Path
warnings.filterwarnings("ignore")
import pymupdf as fitz
ap = argparse.ArgumentParser()
ap.add_argument("pdf"); ap.add_argument("out")
ap.add_argument("--rows", type=int, default=3); ap.add_argument("--cols", type=int, default=4)
ap.add_argument("--scale", type=float, default=0.6, help="pixels per PDF point")
ap.add_argument("--overlap", type=float, default=0.12); ap.add_argument("--page", type=int, default=0)
ap.add_argument("--clip", help="x0,y0,x1,y1 in page points (restrict to drawing area)")
a = ap.parse_args()
out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
name = Path(a.pdf).stem
pg = fitz.open(a.pdf)[a.page]
R = fitz.Rect(*map(float, a.clip.split(","))) if a.clip else pg.rect
tw, th = R.width / a.cols, R.height / a.rows; ox, oy = tw * a.overlap, th * a.overlap
s = a.scale
pg.get_pixmap(matrix=fitz.Matrix(1600 / R.width, 1600 / R.width), clip=R, annots=True).save(str(out / f"{name}_overview.png"))
meta = []
for r in range(a.rows):
    for c in range(a.cols):
        clip = fitz.Rect(max(R.x0, R.x0 + c * tw - ox), max(R.y0, R.y0 + r * th - oy), min(R.x1, R.x0 + (c + 1) * tw + ox), min(R.y1, R.y0 + (r + 1) * th + oy))
        f = out / f"{name}_r{r}c{c}.png"
        pg.get_pixmap(matrix=fitz.Matrix(s, s), clip=clip, annots=True).save(str(f))
        meta.append({"file": f.name, "row": r, "col": c, "clip_pt": [round(v, 1) for v in clip], "scale_px_per_pt": s})
json.dump({"page_pt": list(pg.rect), "tiles": meta}, open(out / f"{name}_tiles.json", "w"), indent=1)
print(len(meta), "tiles ->", out)
