#!/usr/bin/env python3
"""UNTESTED live runner for grok-floorplan-skill.json (no XAI_API_KEY in the box env when this was written).
Usage: XAI_API_KEY=... GROK_VISION_MODEL=<model> python3 grok_runner.py plan.pdf --rows 3 --cols 4 --scale 0.8 --clip x0,y0,x1,y1 --out run_dir
Writes run_dir/<name>_vision_detections.json in the format postprocess.py merge expects. The key is read from the environment and never printed/logged."""
import argparse, base64, json, os, subprocess, sys, urllib.request
from pathlib import Path
HERE = Path(__file__).resolve().parent
skill = json.load(open(HERE / "grok-floorplan-skill.json"))
ap = argparse.ArgumentParser(); ap.add_argument("pdf"); ap.add_argument("--rows", default="3"); ap.add_argument("--cols", default="4")
ap.add_argument("--scale", default="0.8"); ap.add_argument("--clip"); ap.add_argument("--out", default="grok_run"); ap.add_argument("--legend-clip", help="x0,y0,x1,y1 page pt of the legend")
a = ap.parse_args()
key = os.environ.get("XAI_API_KEY"); model = os.environ.get("GROK_VISION_MODEL")
if not key or not model: sys.exit("Set XAI_API_KEY and GROK_VISION_MODEL in the environment (not found) - nothing was sent.")
out = Path(a.out); tiles_dir = out / "tiles"; name = Path(a.pdf).stem
cmd = [sys.executable, str(HERE / "tile_render.py"), a.pdf, str(tiles_dir), "--rows", a.rows, "--cols", a.cols, "--scale", a.scale]
if a.clip: cmd += ["--clip", a.clip]
subprocess.run(cmd, check=True)
tj = json.load(open(tiles_dir / f"{name}_tiles.json"))
def b64(p): return "data:image/png;base64," + base64.b64encode(Path(p).read_bytes()).decode()
legend = None
if a.legend_clip:
    import pymupdf as fitz
    pg = fitz.open(a.pdf)[0]; lp = out / "legend.png"
    pg.get_pixmap(matrix=fitz.Matrix(0.6, 0.6), clip=fitz.Rect(*map(float, a.legend_clip.split(","))), annots=True).save(str(lp)); legend = lp
def call(msgs):
    body = {"model": model, "messages": msgs, "tools": skill["tools"], "tool_choice": skill["tool_choice_per_tile"], "temperature": 0}
    req = urllib.request.Request("https://api.x.ai/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    return json.load(urllib.request.urlopen(req, timeout=600))
res_tiles = []
from PIL import Image
for t in tj["tiles"]:
    w, h = Image.open(tiles_dir / t["file"]).size
    user = skill["user_prompt_template"].format(tile_id=f"r{t['row']}c{t['col']}", rows=a.rows, cols=a.cols, w=w, h=h, px_per_pt=t["scale_px_per_pt"], clip_pt=t["clip_pt"])
    content = ([{"type": "image_url", "image_url": {"url": b64(legend), "detail": "high"}}] if legend else []) + [{"type": "image_url", "image_url": {"url": b64(tiles_dir / t["file"]), "detail": "high"}}, {"type": "text", "text": user}]
    r = call([{"role": "system", "content": skill["system_prompt"]}, {"role": "user", "content": content}])
    calls = r["choices"][0]["message"].get("tool_calls") or []
    dets = json.loads(calls[0]["function"]["arguments"])["detections"] if calls else []
    res_tiles.append({"tile": t["file"][:-4], "detections": [{"type": d["type"], "xn": d["xn"], "yn": d["yn"], "conf": d["confidence"]} for d in dets]})
    print("tile", t["file"], len(dets), "detections")
json.dump({"fixture": name, "pdf": a.pdf, "tiles_json": str(tiles_dir.relative_to(HERE)) + f"/{name}_tiles.json" if tiles_dir.is_absolute() and str(tiles_dir).startswith(str(HERE)) else str(tiles_dir / f"{name}_tiles.json"),
           "method": f"xAI API model={model}", "blindness_note": "n/a", "tiles": res_tiles}, open(out / f"{name}_vision_detections.json", "w"), indent=1)
