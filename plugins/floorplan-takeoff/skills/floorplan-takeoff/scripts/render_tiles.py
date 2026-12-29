#!/usr/bin/env python3
"""Render a plan page into an overlapping grid of tiles for visual counting (Step 2).
Usage: render_tiles.py plan.pdf out_dir [--rows 3 --cols 5 --dpi 170 --page 0]
Writes tile_rRcC.png plus overview.png and tiles.json (tile bounds in PDF points)."""
import fitz, json, argparse
from pathlib import Path
ap = argparse.ArgumentParser(); ap.add_argument("pdf"); ap.add_argument("out")
ap.add_argument("--rows", type=int, default=3); ap.add_argument("--cols", type=int, default=5)
ap.add_argument("--dpi", type=int, default=170); ap.add_argument("--page", type=int, default=0); ap.add_argument("--overlap", type=float, default=0.08)
a = ap.parse_args(); out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
doc = fitz.open(a.pdf); pg = doc[a.page]; R = pg.rect; tw, th = R.width / a.cols, R.height / a.rows; ox, oy = tw * a.overlap, th * a.overlap
pg.get_pixmap(matrix=fitz.Matrix(1200 / R.width, 1200 / R.width), annots=True).save(str(out / "overview.png"))
meta = []
for r in range(a.rows):
    for c in range(a.cols):
        clip = fitz.Rect(max(0, c * tw - ox), max(0, r * th - oy), min(R.width, (c + 1) * tw + ox), min(R.height, (r + 1) * th + oy))
        f = out / f"tile_r{r}c{c}.png"; pg.get_pixmap(matrix=fitz.Matrix(a.dpi / 72, a.dpi / 72), clip=clip, annots=True).save(str(f))
        meta.append({"file": f.name, "clip": list(clip)})
json.dump(meta, open(out / "tiles.json", "w"), indent=1); print(f"{len(meta)} tiles + overview.png in {out}")
