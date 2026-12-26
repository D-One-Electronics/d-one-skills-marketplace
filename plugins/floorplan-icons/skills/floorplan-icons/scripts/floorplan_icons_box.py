#!/usr/bin/env python3
"""floorplan-icons, box edition: SKILL.md Steps 2-6 as one script.

Differences from the original (see SKILL.box.md):
  * No Anthropic API. Legend placement (Step 5) is a deterministic least-ink scan:
    first outside the building footprint (bbox of located rooms + margin), then
    anywhere on the sheet, then top-left. The assistant checks the preview PNG with
    its own vision and may override with --legend-xy.
  * Paths are box paths (no /mnt/user-data, /home/claude, SKILL_DIR placeholder).

Usage:
  floorplan_icons_box.py --pdf plan.pdf --room-plan room_plan.json --out out_dir \
      [--page 0] [--coords coords.json] [--backdrop bw|colour] [--legend all|used] \
      [--icon-pct 0.025] [--legend-xy X,Y]

room_plan.json : {"Lounge": [["ceiling_speaker",2],["tv",1]], ...}   (Step 1 output)
coords.json    : optional {"Lounge": {"x":1200,"y":800}} in 300-DPI pixel space, for rooms
                 whose label isn't PDF text (scanned plans) - the assistant reads them off
                 the preview PNG it renders with --render-only.
Outputs: <out>/floorplan_layered.pdf, <out>/preview.png, <out>/placements.json
"""
import argparse, json, os, sys
from pathlib import Path
import fitz
from PIL import Image, ImageOps

SKILL_DIR = Path(__file__).resolve().parent.parent
ICON_DIR = SKILL_DIR / "Floorplan Icons" / "png_512"
MANIFEST = SKILL_DIR / "Floorplan Icons" / "manifest.json"
LOGO = SKILL_DIR / "Floorplan Icons" / "legend" / "D-One Logo.png"
BRAND_BLUE = (19, 121, 201)
SCALE = 300 / 72
sys.path.insert(0, str(SKILL_DIR / "scripts"))
import legend_builder as LB  # noqa: E402


def render(pdf, pno, out):
    doc = fitz.open(pdf); page = doc[pno]
    pix = page.get_pixmap(matrix=fitz.Matrix(SCALE, SCALE))
    cp = out / "floorplan_color.png"; pix.save(str(cp)); doc.close()
    col = Image.open(cp).convert("RGB")
    bw = ImageOps.grayscale(col).convert("RGBA"); bp = out / "floorplan_bw.png"; bw.save(bp)
    return cp, bp, col


def room_coords(pdf, pno, rooms):
    doc = fitz.open(pdf); page = doc[pno]
    words = page.get_text("words"); blocks = page.get_text("blocks"); found = {}
    for rn in rooms:
        toks = rn.lower().split(); hit = None
        for i, w in enumerate(words):  # full-name sequence match first
            seq = [x[4].lower().strip(".,:") for x in words[i:i + len(toks)]]
            if seq == toks:
                ws = words[i:i + len(toks)]
                hit = ((min(x[0] for x in ws) + max(x[2] for x in ws)) / 2, (min(x[1] for x in ws) + max(x[3] for x in ws)) / 2); break
        if not hit:
            for b in blocks:
                if rn.lower() in b[4].lower():
                    hit = ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2); break
        if not hit:
            for w in words:
                if w[4].lower().strip(".,:") == toks[0]:
                    hit = ((w[0] + w[2]) / 2, (w[1] + w[3]) / 2); break
        if hit: found[rn] = {"x": int(hit[0] * SCALE), "y": int(hit[1] * SCALE)}
    doc.close(); return found


def layout_room(icon_list, size, gap, per_row=3):
    flat = [k for k, q in icon_list for _ in range(int(q))]
    n = len(flat); rows = (n + per_row - 1) // per_row; out = []
    for i, k in enumerate(flat):
        r, c = divmod(i, per_row); in_row = min(per_row, n - r * per_row)
        row_w = in_row * size + (in_row - 1) * gap
        out.append((k, -row_w // 2 + c * (size + gap), -((rows * size + (rows - 1) * gap) // 2) + r * (size + gap)))
    return out


def least_ink(img, lw, lh, region, avoid=None, step=None):
    """Integral-image scan on a downscaled copy: returns (ink_fraction, x, y) of the emptiest window."""
    import numpy as np
    f = max(1, img.size[0] // 1500)
    g = np.asarray(ImageOps.grayscale(img).resize((img.size[0] // f, img.size[1] // f)), dtype=np.float64)
    ink = 255.0 - g; I = np.pad(ink.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    w, h = max(1, int(lw // f)), max(1, int(lh // f)); st = max(1, (step or 40) // f if step else 5)
    x0, y0, x1, y1 = [int(v // f) for v in region]; best = None
    for yy in range(y0, y1 - h + 1, st):
        for xx in range(x0, x1 - w + 1, st):
            X, Y = xx * f, yy * f
            if avoid and not (X + lw < avoid[0] or X > avoid[2] or Y + lh < avoid[1] or Y > avoid[3]):
                continue
            v = (I[yy + h, xx + w] - I[yy, xx + w] - I[yy + h, xx] + I[yy, xx]) / (255.0 * w * h)
            if best is None or v < best[0]: best = (v, X, Y)
    return best


def tint(key, tmp):
    icon = Image.open(ICON_DIR / f"{key}.png").convert("RGBA"); a = icon.split()[3]
    t = Image.merge("RGBA", [Image.new("L", icon.size, c) for c in BRAND_BLUE] + [a])
    p = tmp / f"_tinted_{key}.png"; t.save(p); return str(p)


def add_image_stamp(page, doc, img_xref, rect, native=256, native_h=None):
    nh = native_h or native
    annot = page.add_stamp_annot(rect, stamp=0)
    ap = int(doc.xref_get_key(annot.xref, "AP/N")[1].split()[0])
    doc.xref_set_key(ap, "BBox", f"[0 0 {native} {nh}]"); doc.xref_set_key(ap, "Matrix", "[1 0 0 1 0 0]")
    doc.xref_set_key(ap, "Resources/XObject/Icon", f"{img_xref} 0 R")
    doc.update_stream(ap, f"q {native} 0 0 {nh} 0 0 cm /Icon Do Q".encode())
    ph = page.rect.height
    doc.xref_set_key(annot.xref, "Rect", f"[{rect.x0} {ph - rect.y1} {rect.x1} {ph - rect.y0}]")
    return annot


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True); ap.add_argument("--page", type=int, default=0)
    ap.add_argument("--room-plan"); ap.add_argument("--coords"); ap.add_argument("--out", required=True)
    ap.add_argument("--backdrop", choices=["bw", "colour"], default="bw")
    ap.add_argument("--legend", choices=["all", "used"], default="all")
    ap.add_argument("--icon-pct", type=float, default=0.025); ap.add_argument("--legend-xy")
    ap.add_argument("--render-only", action="store_true", help="only render PNGs + list PDF text labels")
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    cp, bp, col = render(a.pdf, a.page, out)
    if a.render_only:
        doc = fitz.open(a.pdf); labels = sorted({w[4] for w in doc[a.page].get_text("words") if w[4].isalpha() and len(w[4]) > 2})
        print(f"Rendered {cp} and {bp} ({col.size[0]}x{col.size[1]} px). Text words on page: {len(labels)}")
        print(", ".join(labels[:200])); return
    plan = json.load(open(a.room_plan))
    coords = room_coords(a.pdf, a.page, plan.keys())
    if a.coords: coords.update(json.load(open(a.coords)))
    base = Image.open(bp if a.backdrop == "bw" else cp); W, H = base.size
    size = max(50, int(min(W, H) * a.icon_pct)); gap = max(6, size // 12)
    placements, skipped = [], []
    for rn, icons in plan.items():
        c = coords.get(rn)
        if not c: skipped.append(rn); continue
        for k, dx, dy in layout_room(icons, size, gap):
            placements.append({"icon": k, "px": max(0, min(c["x"] + dx, W - size)), "py": max(0, min(c["y"] + dy, H - size)), "room": rn})
    man = json.load(open(MANIFEST))["icons"]
    used = {p["icon"] for p in placements}
    entries = [(i["key"], i["label"]) for i in man if a.legend == "all" or i["key"] in used]
    frame_path, meta = LB.make_legend_frame(entries, BRAND_BLUE, logo_path=str(LOGO), font_dir="/usr/share/fonts/truetype/dejavu")
    lw = int(W * 0.20); fr = Image.open(frame_path); lh = int(lw * fr.height / fr.width); pad = max(10, int(W * 0.01))
    if a.legend_xy:
        lx, ly = map(int, a.legend_xy.split(",")); note = "legend at position chosen by the assistant (--legend-xy)"
    else:
        if placements:
            fx0 = min(p["px"] for p in placements); fy0 = min(p["py"] for p in placements)
            fx1 = max(p["px"] for p in placements) + size; fy1 = max(p["py"] for p in placements) + size
            m = int(0.05 * min(W, H)); foot = (fx0 - m, fy0 - m, fx1 + m, fy1 + m)
        else: foot = None
        best = least_ink(col, lw, lh, (pad, pad, W - pad, H - pad), avoid=foot)
        note = "legend in emptiest area outside the device footprint (deterministic least-ink scan)"
        if best is None or best[0] > 0.15:
            best2 = least_ink(col, lw, lh, (pad, pad, W - pad, H - pad))
            if best2: best, note = best2, "no clear margin outside the footprint: legend in the emptiest area of the sheet"
        lx, ly = (best[1], best[2]) if best else (pad, pad)
        if not best: note = "legend top-left (fallback) - drag to reposition in Preview"
    doc = fitz.open(); page = doc.new_page(width=W, height=H)
    page.insert_image(fitz.Rect(0, 0, W, H), filename=str(bp if a.backdrop == "bw" else cp))
    need = used | {k for k, _ in entries}; xref, tmp_pages = {}, []
    for k in sorted(need):
        tp = doc.new_page(width=256, height=256); tp.insert_image(fitz.Rect(0, 0, 256, 256), filename=tint(k, out))
        xref[k] = tp.get_images()[0][0]; tmp_pages.append(tp.number)
    tp = doc.new_page(width=fr.width, height=fr.height); tp.insert_image(fitz.Rect(0, 0, fr.width, fr.height), filename=frame_path)
    frame_xref = tp.get_images()[0][0]; tmp_pages.append(tp.number)
    page = doc[0]
    for p in placements:
        add_image_stamp(page, doc, xref[p["icon"]], fitz.Rect(p["px"], p["py"], p["px"] + size, p["py"] + size))
    LB.place_legend(page, doc, entries, x=lx, y=ly, display_w=lw, icon_xref=xref, frame_xref=frame_xref, meta=meta, add_image_stamp=add_image_stamp)
    for pno in sorted(tmp_pages, reverse=True): doc.delete_page(pno)
    pdf_out = out / "floorplan_layered.pdf"; doc.save(str(pdf_out), garbage=1, deflate=True); doc.close()
    d = fitz.open(str(pdf_out)); counts = {}
    for an in d[0].annots(): counts[an.type[1]] = counts.get(an.type[1], 0) + 1
    d[0].get_pixmap(matrix=fitz.Matrix(0.35, 0.35), annots=True).save(str(out / "preview.png")); d.close()
    for f in out.glob("_tinted_*.png"): f.unlink()
    json.dump({"placements": placements, "skipped_rooms": skipped, "legend": [lx, ly], "legend_note": note, "annots": counts, "icon_size": size},
              open(out / "placements.json", "w"), indent=1)
    print(f"PDF {pdf_out}  annots={counts}  placed={len(placements)}  legend@{lx},{ly}: {note}")
    if skipped: print("NOT LOCATED (ask Darren for a position, or pass --coords):", skipped)
    if counts.get("Stamp", 0) == 0: print("WARNING: no Stamp annots survived; re-save with garbage=0")


if __name__ == "__main__":
    main()
