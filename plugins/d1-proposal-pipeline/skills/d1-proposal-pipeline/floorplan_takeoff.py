#!/usr/bin/env python3
"""Stage 2 - floorplan_takeoff: adjusted marked PDF(s) (after Preview edits) -> takeoff.json + takeoff.xlsx.

Deterministic, model-free:
  1. legend bbox: Info /D1Meta d1_legend_bbox -> Keywords mirror -> "COMPONENT LEGEND" heading in the text layer ->
     legacy frame stamp (largest stamp containing >=5 stamps, floorplan-icons layout) -> none
  2. every /Stamp outside the legend = one device. Type: /Subj "D1:<KEY>" -> "D1:LEGEND:<KEY>" (copied from legend)
     -> pixel-similarity vs the D-One icon library + this PDF's own legend icons (handles macOS Preview stripping
     /Subj and re-encoding stamp images, as seen on Berna's Buchu House PDF)
  3. room = geometry, never /Contents (Preview overwrites /Contents with "Approved" and moved icons keep stale text):
     smallest room box containing the centre -> nearest room label -> "Unassigned"
  4. zero stamps (flattened / scanned) -> needs_vision=True + tiles rendered for the vision fallback hook
"""
from __future__ import annotations
import argparse, datetime, io, json, math, re
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np
from common import (fitz, Image, HERE, ICON_KEYS, ICON_LABEL, CATEGORY_OF, SUBJ_PREFIX, LEGEND_SUBJ_PREFIX, ICON_SKILL,
                    BRAND_BLUE, icon_png, read_meta, save_json, load_json, rect_contains)
import floorplan_markup as M

VEC = 40
LABEL_TO_KEY = {v.lower(): k for k, v in ICON_LABEL.items()}


def _vecs_rot(im: Image.Image):
    """Rotation/mirror variants (icons rotated or flipped in Preview still match)."""
    out = []
    for ang in (0, 90, 180, 270):
        r = im.rotate(ang, expand=True)
        out.append(_vec_from_pil(r)); out.append(_vec_from_pil(r.transpose(Image.FLIP_LEFT_RIGHT)))
    return out


def _vec_from_pil(im: Image.Image):
    im = im.convert("RGBA")
    bg = Image.new("RGBA", im.size, (255, 255, 255, 255)); bg.alpha_composite(im)
    g = bg.convert("L")
    # crop to content (ignores different padding / ring vs no ring)
    a = np.asarray(g)
    ys, xs = np.where(a < 235)
    if len(xs):
        g = g.crop((xs.min(), ys.min(), xs.max() + 1, ys.max() + 1))
    v = np.asarray(g.resize((VEC, VEC), Image.LANCZOS), dtype=float).ravel()
    return (v - v.mean()) / (v.std() + 1e-6)


_LIB = None
def library():
    """Templates per icon key: D-One backed stamp (this pipeline) + plain tinted icon (legacy floorplan-icons)."""
    global _LIB
    if _LIB is None:
        _LIB = defaultdict(list)
        for k in ICON_KEYS:
            for v in _vecs_rot(Image.open(io.BytesIO(icon_png(k, 256, backing=True)))):
                _LIB[k].append(("lib-backed", v))
            for v in _vecs_rot(Image.open(io.BytesIO(icon_png(k, 256, backing=True))).crop((49, 49, 207, 207))):
                _LIB[k].append(("lib-backed-inner", v))
            for v in _vecs_rot(Image.open(io.BytesIO(icon_png(k, 256, backing=False)))):
                _LIB[k].append(("lib-plain", v))
    return _LIB


def annot_img(annot):
    z = 160 / max(annot.rect.width, 1)
    pm = annot.get_pixmap(matrix=fitz.Matrix(z, z), alpha=False)
    # annotation pixmaps come back with an alpha channel even when alpha=False (n=4): decode by pm.n, flatten on white
    if pm.n == 4 or pm.alpha:
        im = Image.frombytes("RGBA", (pm.width, pm.height), pm.samples)
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255)); bg.alpha_composite(im)
        return bg.convert("RGB")
    if pm.n == 1:
        return Image.frombytes("L", (pm.width, pm.height), pm.samples).convert("RGB")
    return Image.frombytes("RGB", (pm.width, pm.height), pm.samples)


def annot_vec(annot):
    return _vec_from_pil(annot_img(annot))


def match(v, extra):
    best = []
    for k, tpls in list(library().items()) + list(extra.items()):
        s = max(float((t * v).mean()) for _, t in tpls)
        best.append((s, k))
    best.sort(reverse=True)
    by_key = {}
    for s, k in best:
        by_key.setdefault(k, s)
    ranked = sorted(by_key.items(), key=lambda kv: -kv[1])
    (k1, s1), (k2, s2) = ranked[0], ranked[1]
    return k1, s1, s1 - s2, k2


def find_legend(doc, page, stamps, meta):
    if meta.get("d1_legend_bbox"):
        return list(meta["d1_legend_bbox"]), "pdf-metadata"
    hits = page.search_for("COMPONENT LEGEND")
    if hits:
        h = hits[0]
        return [h.x0 - 40, 0, page.rect.width, page.rect.height], "legend-heading-text"
    big = sorted(stamps, key=lambda a: -a.rect.width * a.rect.height)
    for a in big[:3]:
        inside = sum(1 for b in stamps if b.xref != a.xref and a.rect.contains(b.rect))
        if inside >= 5:
            return [a.rect.x0, a.rect.y0, a.rect.x1, a.rect.y1], "legacy-frame-stamp"
    return None, "none"


def assign_room(x, y, rooms, icon):
    inside = [r for r in rooms if r.get("box") and rect_contains(r["box"], x, y)]
    if inside:
        return min(inside, key=lambda r: (r["box"][2] - r["box"][0]) * (r["box"][3] - r["box"][1]))["name"], "room-box"
    best, bd = None, 1e18
    for r in rooms:
        lb = r.get("label_bbox") or r.get("box")
        if not lb:
            continue
        d = math.hypot(x - (lb[0] + lb[2]) / 2, y - (lb[1] + lb[3]) / 2)
        if d < bd:
            best, bd = r, d
    if best is not None and bd <= 9 * icon:
        return best["name"], "nearest-label"
    return "Unassigned", "none"


def render_tiles(page, out_dir, rows=3, cols=4, overlap=0.12, zoom=1.0):
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    W, H = page.rect.width, page.rect.height
    tw, th = W / cols, H / rows
    tiles = []
    for r in range(rows):
        for c in range(cols):
            clip = fitz.Rect(max(0, c * tw - overlap * tw), max(0, r * th - overlap * th), min(W, (c + 1) * tw + overlap * tw), min(H, (r + 1) * th + overlap * th))
            f = out_dir / f"tile_r{r}c{c}.png"
            page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip).save(f)
            tiles.append({"file": f.name, "clip_pt": list(clip), "scale_px_per_pt": zoom})
    return tiles


def takeoff_floor(pdf, floor=None, page_no=0, tiles_dir=None, min_score=0.5):
    doc = fitz.open(pdf); page = doc[page_no]
    meta = read_meta(doc)
    floor = floor or meta.get("floor") or Path(pdf).stem
    stamps = [a for a in page.annots() if a.type[1] == "Stamp"]
    res = {"floor": floor, "pdf": str(pdf), "page_pt": [page.rect.width, page.rect.height], "meta_found": bool(meta)}
    if not stamps:
        res.update(needs_vision=True, devices=[], rooms=[], counts={}, stats={"stamps_total": 0},
                   vision_hook={"reason": "no Stamp annotations (flattened or scanned plan)",
                                "tiles": render_tiles(page, tiles_dir or (HERE / "runs/_vision_tiles" / Path(pdf).stem)),
                                "next": "run grok_runner.py (grok-floorplan-prototype) on these tiles, then postprocess.py merge; counts are estimates"})
        return res
    legend, lsrc = find_legend(doc, page, stamps, meta)
    if lsrc == "pdf-metadata" and meta.get("source") == "page-content":
        lsrc = "page-content-metadata"
    icon = float(meta.get("icon_pt") or np.median([a.rect.width for a in stamps]))
    # rooms: metadata (boxes from Stage 1) -> re-detect from the text layer
    if meta.get("rooms"):
        rooms, rsrc = meta["rooms"], ("page-content-metadata" if meta.get("source") == "page-content" else "pdf-metadata")
    else:
        det, _ = M.detect_rooms(page)
        rooms = [{"name": r["name"], "type": r["type"], "box": None, "label_bbox": r["label_bbox"]} for r in det]
        rsrc = "pdf-text-layer" if rooms else "none"
    # in-document legend templates (named by D1:LEGEND subject or by the FreeText / text label to the right)
    extra = defaultdict(list)
    texts = [(a.rect, (a.info.get("content") or "").strip()) for a in page.annots() if a.type[1] == "FreeText"]
    for w in page.get_text("blocks"):
        texts.append((fitz.Rect(w[:4]), re.sub(r"\s+", " ", w[4]).strip()))
    legend_stamps, floor_stamps = [], []
    for a in stamps:
        c = (a.rect.x0 + a.rect.x1) / 2, (a.rect.y0 + a.rect.y1) / 2
        (legend_stamps if legend and rect_contains(legend, *c) else floor_stamps).append(a)
    frame_like = [a for a in legend_stamps if a.rect.width > 4 * icon]
    for a in legend_stamps:
        if a in frame_like:
            continue
        subj = a.info.get("subject") or ""
        key = subj[len(LEGEND_SUBJ_PREFIX):].lower() if subj.startswith(LEGEND_SUBJ_PREFIX) else None
        if not key:
            cy = (a.rect.y0 + a.rect.y1) / 2
            row = [t for t in texts if abs((t[0].y0 + t[0].y1) / 2 - cy) < a.rect.height * 0.6 and t[0].x0 >= a.rect.x1 - 2]
            if row:
                lab = min(row, key=lambda t: t[0].x0)[1].split("\n")[0].strip().lower()
                key = LABEL_TO_KEY.get(lab)
        if key in ICON_LABEL:
            extra[key].extend(("pdf-legend", v) for v in _vecs_rot(annot_img(a)))
    devices = []
    for i, a in enumerate(floor_stamps):
        subj = (a.info.get("subject") or "").strip()
        cx, cy = (a.rect.x0 + a.rect.x1) / 2, (a.rect.y0 + a.rect.y1) / 2
        d = {"id": i + 1, "cx": round(cx, 1), "cy": round(cy, 1), "w": round(a.rect.width, 1)}
        key = None
        if subj.startswith(LEGEND_SUBJ_PREFIX) and subj[len(LEGEND_SUBJ_PREFIX):].lower() in ICON_LABEL:
            key, d["method"] = subj[len(LEGEND_SUBJ_PREFIX):].lower(), "legend-subj (copied from legend)"
        elif subj.startswith(SUBJ_PREFIX) and subj[len(SUBJ_PREFIX):].lower() in ICON_LABEL:
            key, d["method"] = subj[len(SUBJ_PREFIX):].lower(), "subj-tag"
        v = annot_vec(a)
        k1, s1, margin, k2 = match(v, extra)
        d["pixel_match"] = {"best": k1, "score": round(s1, 3), "margin": round(margin, 3), "runner_up": k2}
        if key is None:
            # near-identical match may sit close to a look-alike (network point vs exit button ~0.12 apart)
            if s1 >= min_score and (margin >= 0.12 or (s1 >= 0.9 and margin >= 0.05)):
                key, d["method"] = k1, "pixel-similarity"
            else:
                key, d["method"] = "unidentified", "pixel-similarity (below threshold)"
        elif k1 != key and s1 >= min_score and margin > 0.15:
            d["tag_pixel_conflict"] = True
        d["type"] = key
        d["label"] = ICON_LABEL.get(key, key)
        d["room"], d["room_method"] = assign_room(cx, cy, rooms, icon)
        devices.append(d)
    by_room = defaultdict(Counter)
    for d in devices:
        by_room[d["room"]][d["type"]] += 1
    order = [r["name"] for r in rooms] + ["Unassigned"]
    room_rows = []
    for name in order:
        if name in by_room:
            rr = next((r for r in rooms if r["name"] == name), {})
            room_rows.append({"name": name, "type": rr.get("type"), "box": rr.get("box"), "label_bbox": rr.get("label_bbox"),
                              "devices": dict(sorted(by_room[name].items())), "total": sum(by_room[name].values())})
    counts = Counter(d["type"] for d in devices)
    pix = [d["pixel_match"]["score"] for d in devices if d["method"].startswith("pixel")]
    agree = [d for d in devices if d["method"] in ("subj-tag", "legend-subj (copied from legend)")]
    res.update(needs_vision=False, legend_bbox=legend, legend_bbox_source=lsrc, icon_pt=icon, rooms_source=rsrc,
               rooms=room_rows, devices=devices, counts=dict(sorted(counts.items())),
               stats={"stamps_total": len(stamps), "legend_stamps_excluded": len(legend_stamps), "floor_devices": len(devices),
                      "by_method": dict(Counter(d["method"] for d in devices)),
                      "pixel_min_score": round(min(pix), 3) if pix else None,
                      "pixel_min_margin": round(min(d["pixel_match"]["margin"] for d in devices if d["method"].startswith("pixel")), 3) if pix else None,
                      "tag_vs_pixel_agreement": f"{sum(1 for d in agree if d['pixel_match']['best'] == d['type'])}/{len(agree)}" if agree else None,
                      "unidentified": counts.get("unidentified", 0), "unassigned": sum(by_room["Unassigned"].values())})
    doc.close()
    return res


def write_xlsx(t, path):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter as L
    wb = Workbook(); wb.remove(wb.active)
    types = [k for k in ICON_KEYS if any(k in f["counts"] for f in t["floors"])] + (["unidentified"] if any("unidentified" in f["counts"] for f in t["floors"]) else [])
    hdr = PatternFill("solid", fgColor="1379C9"); alt = PatternFill("solid", fgColor="D6E8F7"); tot = PatternFill("solid", fgColor="E8E8E8")
    hf = Font(name="Arial", bold=True, color="FFFFFF"); bf = Font(name="Arial", bold=True)
    refs = {}
    for f in t["floors"]:
        ws = wb.create_sheet(f["floor"][:31])
        ws["A1"] = f"{t['project']} - {f['floor']} - component takeoff (from PDF stamps, {f['stats'].get('floor_devices', 0)} devices)"; ws["A1"].font = bf
        ws.append(["Room"] + [ICON_LABEL.get(k, k) for k in types] + ["Total"])
        for c in ws[2]:
            c.fill, c.font, c.alignment = hdr, hf, Alignment(horizontal="center", wrap_text=True, vertical="center")
        r0 = 3
        for i, rm in enumerate(f["rooms"]):
            r = r0 + i
            ws.cell(r, 1, rm["name"])
            for j, k in enumerate(types):
                ws.cell(r, 2 + j, rm["devices"].get(k, 0)).alignment = Alignment(horizontal="center")
            ws.cell(r, 2 + len(types), f"=SUM(B{r}:{L(1 + len(types))}{r})").alignment = Alignment(horizontal="center")
            if i % 2 == 0:
                for c in ws[r]:
                    c.fill = alt
        rt = r0 + len(f["rooms"])
        ws.cell(rt, 1, "Total").font = bf
        for j in range(len(types) + 1):
            col = L(2 + j)
            c = ws.cell(rt, 2 + j, f"=SUM({col}{r0}:{col}{rt - 1})"); c.font = bf; c.alignment = Alignment(horizontal="center")
        for c in ws[rt]:
            c.fill = tot
        ws.column_dimensions["A"].width = 26
        for j in range(len(types) + 1):
            ws.column_dimensions[L(2 + j)].width = 13
        ws.row_dimensions[2].height = 42
        ws.freeze_panes = "B3"
        refs[f["floor"]] = (ws.title, rt)
    ws = wb.create_sheet("Summary", 0)
    ws["A1"] = f"{t['project']} - takeoff summary (all floors)"; ws["A1"].font = bf
    ws.append(["Component"] + [f["floor"] for f in t["floors"]] + ["Total"])
    for c in ws[2]:
        c.fill, c.font, c.alignment = hdr, hf, Alignment(horizontal="center", wrap_text=True)
    for i, k in enumerate(types):
        r = 3 + i
        ws.cell(r, 1, ICON_LABEL.get(k, k))
        for j, f in enumerate(t["floors"]):
            title, rt = refs[f["floor"]]
            ws.cell(r, 2 + j, f"='{title}'!{L(2 + i)}{rt}").alignment = Alignment(horizontal="center")
        ws.cell(r, 2 + len(t["floors"]), f"=SUM(B{r}:{L(1 + len(t['floors']))}{r})").alignment = Alignment(horizontal="center")
        if i % 2 == 0:
            for c in ws[r]:
                c.fill = alt
    rt = 3 + len(types)
    ws.cell(rt, 1, "Total").font = bf
    for j in range(len(t["floors"]) + 1):
        col = L(2 + j)
        c = ws.cell(rt, 2 + j, f"=SUM({col}3:{col}{rt - 1})"); c.font = bf; c.alignment = Alignment(horizontal="center")
    for c in ws[rt]:
        c.fill = tot
    ws.column_dimensions["A"].width = 30
    for j in range(len(t["floors"]) + 1):
        ws.column_dimensions[L(2 + j)].width = 14
    ws.freeze_panes = "B3"
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def run(pdfs, project="D-One Project", out_json=None, out_xlsx=None, floors=None):
    fl = [takeoff_floor(p, (floors or [None] * len(pdfs))[i]) for i, p in enumerate(pdfs)]
    tot = Counter()
    for f in fl:
        tot.update(f["counts"])
    t = {"schema": "d1.takeoff/v1", "project": project, "generated": datetime.datetime.now().isoformat(timespec="seconds"),
         "floors": fl, "totals": {"counts": dict(sorted(tot.items())), "devices": sum(tot.values()),
                                  "by_category": dict(Counter({CATEGORY_OF.get(k, "Other"): n for k, n in tot.items()}))}}
    by_cat = Counter()
    for k, n in tot.items():
        by_cat[CATEGORY_OF.get(k, "Other")] += n
    t["totals"]["by_category"] = dict(by_cat)
    if out_json:
        slim = json.loads(json.dumps(t))
        save_json(slim, out_json)
    if out_xlsx:
        write_xlsx(t, out_xlsx)
    return t


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdfs", nargs="+"); ap.add_argument("--project", default="D-One Project")
    ap.add_argument("--json", default="takeoff.json"); ap.add_argument("--xlsx", default="takeoff.xlsx")
    a = ap.parse_args(argv)
    t = run(a.pdfs, a.project, a.json, a.xlsx)
    for f in t["floors"]:
        print(f["floor"], f.get("stats"), f.get("counts"))
    print("TOTAL", t["totals"])


if __name__ == "__main__":
    main()
