#!/usr/bin/env python3
"""Programmatic stamp count for D-One layered PDFs (output of floorplan-icons).
Each icon Stamp's appearance references an image XObject; identical icons share an
image, so stamps are grouped by image and named from the legend (legend icon stamp +
FreeText label on the same row). Stamps inside the legend frame are excluded.
Optional --rooms rooms.json {"Room": [x0,y0,x1,y1]} (page coords) assigns stamps to rooms;
otherwise each stamp is assigned to the nearest PDF text label in --room-labels list.
Usage: annot_count.py plan.pdf [--rooms rooms.json] [--floor "Ground Floor"] > counts.json
Output: {"floor":..., "rooms": {room: {label: n}}, "unlabelled_images": n}"""
import fitz, json, sys, argparse, hashlib, re
ap = argparse.ArgumentParser(); ap.add_argument("pdf"); ap.add_argument("--rooms"); ap.add_argument("--floor", default="Floor"); ap.add_argument("--page", type=int, default=0)
a = ap.parse_args()
doc = fitz.open(a.pdf); page = doc[a.page]
def img_key(an):
    """Hash the stamp appearance image. Tries /Icon first, then any image XObject
    (macOS Preview re-saves stamps as /Im1 and similar)."""
    try:
        apx = int(doc.xref_get_key(an.xref, "AP/N")[1].split()[0])
        try:
            ref = doc.xref_get_key(apx, "Resources/XObject/Icon")[1]
            x = int(ref.split()[0]); return hashlib.md5(doc.xref_stream_raw(x) or b"").hexdigest()
        except Exception:
            pass
        res = doc.xref_get_key(apx, "Resources")[1]
        res_obj = doc.xref_object(int(res.split()[0])) if re.match(r"^\d+ 0 R$", res.strip()) else res
        for m in re.finditer(r"/(\w+)\s+(\d+)\s+0\s+R", res_obj):
            x = int(m.group(2))
            if "/Image" in doc.xref_object(x, compressed=False)[:400]:
                return hashlib.md5(doc.xref_stream_raw(x) or b"").hexdigest()
    except Exception:
        return None
    return None
stamps = [(an.rect, img_key(an)) for an in page.annots() if an.type[1] == "Stamp"]
texts = [(an.rect, (an.info.get("content") or "").strip()) for an in page.annots() if an.type[1] == "FreeText"]
if not stamps: sys.exit("No Stamp annotations: not a layered D-One PDF. Fall back to tiling + visual count (render_tiles.py).")
frame = max(stamps, key=lambda s: s[0].width * s[0].height)[0]
legend, floor = [], []
for r, k in stamps:
    if r == frame: continue
    (legend if frame.contains(r) else floor).append((r, k))
names = {}
for r, k in legend:
    row = [t for t in texts if abs((t[0].y0 + t[0].y1) / 2 - (r.y0 + r.y1) / 2) < r.height and t[0].x0 >= r.x0]
    if row: names[k] = min(row, key=lambda t: t[0].x0)[1]
rooms = json.load(open(a.rooms)) if a.rooms else {}
def room_of(r):
    cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
    for n, b in rooms.items():
        if b[0] <= cx <= b[2] and b[1] <= cy <= b[3]: return n
    return "Unassigned" if rooms else "All"
out = {}
for r, k in floor:
    lab = names.get(k, f"unlabelled-{(k or 'x')[:6]}")
    rm = out.setdefault(room_of(r), {}); rm[lab] = rm.get(lab, 0) + 1
print(json.dumps({"floor": a.floor, "rooms": out, "legend_entries": len(names), "unlabelled_images": sum(1 for _, k in floor if k not in names)}, indent=1))
