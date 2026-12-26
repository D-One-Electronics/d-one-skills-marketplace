#!/usr/bin/env python3
"""Stage 1 - floorplan_markup: architect PDF -> marked_plan.pdf (B&W faded backdrop + movable D-One stamps + FULL legend).

Output contract (marked_plan.pdf):
  * page = original sheet (same coordinate space, origin unchanged) + a legend panel added on the right
  * backdrop = original page rendered greyscale and faded (default 60%) so brand-blue icons pop
  * invisible copy of the original text layer (render mode 3) -> room labels stay searchable / machine-readable
  * one native /Subtype /Stamp per device: /Subj "D1:<ICON_KEY>", /Contents "<room>", /T "D-One", /NM "d1-<floor>-<n>"
  * FULL D-One legend (all manifest icons, category headers) in the side panel; legend icons are stamps tagged
    "D1:LEGEND:<KEY>" so they can be copy-pasted onto the plan in Preview
  * Info /D1Meta (JSON, mirrored in Keywords): {schema, floor, drawing_bbox, d1_legend_bbox, rooms[...], icon_pt}
"""
from __future__ import annotations
import argparse, datetime, io, json, math, re, sys
from collections import Counter
from pathlib import Path
from common import (write_page_meta, fitz, Image, HERE, ICON_KEYS, ICON_LABEL, CATEGORIES, SUBJ_PREFIX, LEGEND_SUBJ_PREFIX,
                    icon_png, load_json, save_json, write_meta, slug)

HOUSE = load_json(HERE / "house_style.json")
LOGO = HERE.parents[2] / "d-one-proposal/skills/d-one-proposal/assets/logo.png"
TITLE_BLOCK_WORDS = {"NOTES:", "NOTES", "SCALE", "DRAWING", "REVISION", "REV", "PROJECT", "CLIENT", "CHECKED", "DRAWN", "SHEET",
                     "LEGEND", "SCHEDULE", "SANS", "CONSTRUCTION", "DATE", "ARCHITECTS", "ISSUE"}

# ----------------------------------------------------------------------------------------------- text / rooms
def visual_bbox(page, bbox):
    """Map a PyMuPDF text bbox into visual page coordinates.

    get_text() returns boxes in unrotated PDF space. Architectural sheets are often
    stored with rotation=270, so room detection must apply page.rotation_matrix
    (or equivalent derotation) before comparing against page.rect / stamp positions.
    """
    r = fitz.Rect(bbox)
    if page.rotation:
        r = r * page.rotation_matrix
    x0, y0, x1, y1 = r.x0, r.y0, r.x1, r.y1
    return [round(min(x0, x1), 1), round(min(y0, y1), 1), round(max(x0, x1), 1), round(max(y0, y1), 1)]


def visual_dir(page, direction):
    dx, dy = direction
    if not page.rotation:
        return dx, dy
    m = page.rotation_matrix
    return (m.a * dx + m.c * dy, m.b * dx + m.d * dy)


def text_lines(page):
    out = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            t = " ".join(s["text"] for s in l["spans"]).strip()
            t = re.sub(r"\s+", " ", t)
            if t:
                vdir = visual_dir(page, l["dir"])
                bbox = visual_bbox(page, l["bbox"])
                horiz = abs(vdir[0]) >= abs(vdir[1])
                out.append({"t": t, "bbox": bbox, "size": round(max(s["size"] for s in l["spans"]), 1),
                            "horiz": horiz})
    return out


def excluded_zones(lines, page_rect):
    """Architect legends / schedules / notes / title blocks: columns of >=8 left-aligned text lines, plus any line
    that carries a title-block keyword. Returns bboxes (pt) that room detection ignores."""
    zones = []
    cols = {}
    for ln in lines:
        cols.setdefault(round(ln["bbox"][0] / 8), []).append(ln)
    for ls in cols.values():
        ls = sorted(ls, key=lambda l: l["bbox"][1])
        run = [ls[0]] if ls else []
        for l in ls[1:] + [None]:
            if l is not None and l["bbox"][1] - run[-1]["bbox"][3] < 30:
                run.append(l); continue
            if len(run) >= 6:      # a left-aligned list of >=6 closely spaced lines = legend / schedule / notes
                zones.append([min(r["bbox"][0] for r in run) - 40, run[0]["bbox"][1] - 20,
                              max(r["bbox"][2] for r in run) + 60, run[-1]["bbox"][3] + 20])
            run = [l] if l is not None else []
    for ln in lines:
        if any(w in TITLE_BLOCK_WORDS for w in ln["t"].upper().split()):
            x0, y0, x1, y1 = ln["bbox"]
            zones.append([x0 - 30, y0 - 30, x1 + 30, y1 + 30])
    return zones


def classify(name: str):
    u = " " + re.sub(r"[^A-Z0-9 ]", " ", name.upper()) + " "
    for rt in HOUSE["room_types"]:
        for kw in rt["match"]:
            if re.search(r"(?<![A-Z])" + re.escape(kw) + r"(?![A-Z])", u):
                return rt["type"]
    return None


def nice(name: str) -> str:
    s = name.strip().title()
    s = re.sub(r"\bWc\b", "WC", s)
    return re.sub(r"\b0(\d)\b", r"\1", s)


def detect_rooms(page, overrides=None):
    """Room labels from the PDF text layer. Filters: <=5 words, mostly letters, known room vocabulary
    (case-insensitive, so Title Case plans such as 'Gym' / 'Master Bedroom' / 'TV Lounge' match),
    modal room-label font size, not inside an architect legend / schedule / notes / title-block zone.
    `overrides` (project JSON) may add rooms with explicit boxes, rename, retype, or drop labels."""
    overrides = overrides or {}
    lines = text_lines(page)
    zones = excluded_zones(lines, page.rect)
    cands = []
    for ln in lines:
        t = ln["t"]
        letters = sum(c.isalpha() for c in t)
        if not ln["horiz"] or letters < 2 or len(t.split()) > 5 or letters < 0.6 * len(t.replace(" ", "")):
            continue
        cx = (ln["bbox"][0] + ln["bbox"][2]) / 2; cy = (ln["bbox"][1] + ln["bbox"][3]) / 2
        if any(z[0] <= cx <= z[2] and z[1] <= cy <= z[3] for z in zones):
            continue
        ty = classify(t)
        if ty:
            cands.append(dict(ln, type=ty))
    if cands:   # keep the dominant room-label font size (+-0.6 pt): drops notes in other sizes
        mode = Counter(c["size"] for c in cands).most_common(1)[0][0]
        cands = [c for c in cands if abs(c["size"] - mode) <= 0.6]
    rooms = []
    ov_rooms = overrides.get("rooms", [])
    drop = {d.upper() for d in overrides.get("drop_labels", [])}
    for o in ov_rooms:
        rooms.append({"name": o["name"], "type": o.get("type") or classify(o["name"]) or "other", "box": o.get("box"),
                      "label_bbox": None, "source": "override", "devices": o.get("devices")})
    for c in cands:
        if c["t"].upper() in drop:
            continue
        cx = (c["bbox"][0] + c["bbox"][2]) / 2; cy = (c["bbox"][1] + c["bbox"][3]) / 2
        absorbed = [r for r in rooms if r["box"] and r["box"][0] <= cx <= r["box"][2] and r["box"][1] <= cy <= r["box"][3]]
        if absorbed:
            if absorbed[0]["label_bbox"] is None:
                absorbed[0]["label_bbox"] = c["bbox"]
            continue
        rooms.append({"name": nice(c["t"]), "type": c["type"], "box": None, "label_bbox": c["bbox"], "source": "pdf-text", "devices": None})
    # de-duplicate names (two "WC" labels -> "WC", "WC 2")
    seen = Counter()
    for r in rooms:
        seen[r["name"]] += 1
        if seen[r["name"]] > 1:
            r["name"] = f"{r['name']} {seen[r['name']]}"
    return rooms, zones


def room_box(r, icon):
    if r.get("box"):
        return list(r["box"])
    x0, y0, x1, y1 = r["label_bbox"]; cx = (x0 + x1) / 2; cy = (y0 + y1) / 2
    hw = max(3.4 * icon, (x1 - x0) / 2 + icon); hh = 2.6 * icon
    return [cx - hw, cy - hh, cx + hw, cy + hh]


def device_plan(rooms, project):
    """room -> {icon_key: qty}. Explicit per-room devices win; otherwise house-style defaults by room type."""
    defaults = {rt["type"]: rt["devices"] for rt in HOUSE["room_types"]}
    once = set(HOUSE.get("once_per_project", []))
    rack_room = (project or {}).get("rack_room")
    plan = {}
    for r in rooms:
        if r.get("devices") is not None:
            dev = dict(r["devices"])
        else:
            dev = dict(defaults.get(r["type"], {}))
            for k in once:
                if k in dev and rack_room and r["name"].upper() != rack_room.upper():
                    dev.pop(k)
        if HOUSE.get("tv_adds_network_point") and dev.get("tv") and not dev.get("network_point"):
            dev["network_point"] = dev["tv"]
        plan[r["name"]] = {k: int(v) for k, v in dev.items() if v}
    return plan

# ----------------------------------------------------------------------------------------------- placement
def layout(box, devices, icon, label_bbox=None):
    """Deterministic placement inside a room box (pt, top-left origin). Returns [(key, cx, cy)].
    Speakers in stereo pairs along the long axis (gym/4 = corners), keypad on the door side (lower-left),
    wall speakers / bullet cameras on the outer (top) edge, everything else in a tidy row under the label."""
    x0, y0, x1, y1 = box; w = x1 - x0; h = y1 - y0
    out = []
    horiz = w >= h
    def at(fx, fy):
        return (x0 + fx * w, y0 + fy * h)
    cs = devices.get("ceiling_speaker", 0)
    if cs:
        if cs == 4:
            pts = [at(.18, .2), at(.82, .2), at(.18, .8), at(.82, .8)]
        else:
            pts = []
            pairs = math.ceil(cs / 2)
            for i in range(cs):
                p, side = divmod(i, 2)
                f_long = .22 if side == 0 else .78
                f_short = (p + 1) / (pairs + 1)
                pts.append(at(f_long, f_short) if horiz else at(f_short, f_long))
        out += [("ceiling_speaker", *p) for p in pts[:cs]]
    ws = devices.get("wall_speaker", 0)
    for i in range(ws):
        out.append(("wall_speaker", *at((i + 1) / (ws + 1), 0.06)))
    for i in range(devices.get("cctv_bullet", 0)):
        out.append(("cctv_bullet", *at(0.5 + 0.12 * i, 0.06 if not ws else 0.22)))
    for i in range(devices.get("light_switch_keypad", 0)):
        out.append(("light_switch_keypad", *at(0.08 + 0.1 * i, 0.9)))
    rest = [k for k in ICON_KEYS if k not in ("ceiling_speaker", "wall_speaker", "cctv_bullet", "light_switch_keypad")
            for _ in range(devices.get(k, 0))]
    if rest:
        cx = (x0 + x1) / 2
        cy = (label_bbox[3] + 0.85 * icon) if label_bbox else (y0 + y1) / 2
        per_row = max(1, min(4, int((w * 0.8) // (icon * 1.15)) or 1))
        for i, k in enumerate(rest):
            row, col = divmod(i, per_row)
            n_row = min(per_row, len(rest) - row * per_row)
            px = cx + (col - (n_row - 1) / 2) * icon * 1.15
            py = cy + row * icon * 1.15
            out.append((k, px, py))
    return out


def resolve_overlaps(placed, icon, bounds):
    """Nudge icons apart (min centre distance 1.05 x icon) and clamp to the drawing area."""
    res = []
    bx0, by0, bx1, by1 = bounds
    for k, x, y, room in placed:
        for _ in range(40):
            hit = next(((ox, oy) for _, ox, oy, _ in res if math.hypot(x - ox, y - oy) < 1.05 * icon), None)
            if not hit:
                break
            x += 0.6 * icon if x >= hit[0] else -0.6 * icon
            y += 0.25 * icon
        x = min(max(x, bx0 + icon / 2), bx1 - icon / 2); y = min(max(y, by0 + icon / 2), by1 - icon / 2)
        res.append((k, x, y, room))
    return res

def room_at(x, y, rooms):
    """Same rule as Stage 2: smallest room box containing the point."""
    c = [r for r in rooms if r.get("box_used") and r["box_used"][0] <= x <= r["box_used"][2] and r["box_used"][1] <= y <= r["box_used"][3]]
    return min(c, key=lambda r: (r["box_used"][2] - r["box_used"][0]) * (r["box_used"][3] - r["box_used"][1]))["name"] if c else None


def enforce_rooms(placed, rooms, icon):
    """Guarantee every icon sits where Stage 2 will assign it to its intended room (overlap nudges can push an icon
    into a neighbour's box). Misplaced icons are moved to the nearest free spot inside their own room."""
    out = list(placed); fixed = 0
    for i, (k, x, y, room) in enumerate(out):
        if room_at(x, y, rooms) == room:
            continue
        r = next((r for r in rooms if r["name"] == room and r.get("box_used")), None)
        if not r:
            continue
        x0, y0, x1, y1 = r["box_used"]; step = icon * 0.55; best = None
        yy = y0 + icon * 0.6
        while yy <= y1 - icon * 0.6:
            xx = x0 + icon * 0.6
            while xx <= x1 - icon * 0.6:
                if room_at(xx, yy, rooms) == room:
                    clear = min((math.hypot(xx - ox, yy - oy) for j, (_, ox, oy, _) in enumerate(out) if j != i), default=1e9)
                    if clear >= 1.05 * icon:
                        d = math.hypot(xx - x, yy - y)
                        if best is None or d < best[0]:
                            best = (d, xx, yy)
                xx += step
            yy += step
        if best:
            out[i] = (k, best[1], best[2], room); fixed += 1
    return out, fixed


# ----------------------------------------------------------------------------------------------- PDF build
def hexrgb(h):
    h = h.lstrip("#"); return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def draw_legend(page, x0, W_total, H, project, floor, icon_xref_stamp, date):
    """FULL legend panel at x >= x0. Frame + text are page content (cannot be dragged by accident); every legend
    icon is its own Stamp annotation (copyable in Preview). Returns legend bbox."""
    pw = W_total - x0
    s = H / 2384.0                      # scale relative to an A0-height sheet
    pad = 28 * s
    lb = [x0, 0, W_total, H]
    page.draw_rect(fitz.Rect(*lb), color=None, fill=hexrgb("F8F5EF"), overlay=True)
    page.draw_line(fitz.Point(x0, 0), fitz.Point(x0, H), color=hexrgb("B8944A"), width=2.0 * s)
    # header bar
    hb = 150 * s
    page.draw_rect(fitz.Rect(x0, 0, W_total, hb), color=None, fill=hexrgb("17140F"))
    if LOGO.exists():
        lim = Image.open(LOGO); ar = lim.width / lim.height; lh = 46 * s
        page.insert_image(fitz.Rect(x0 + pad, 26 * s, x0 + pad + lh * ar, 26 * s + lh), filename=str(LOGO))
    page.insert_text((x0 + pad, 104 * s), "COMPONENT LEGEND", fontsize=26 * s, fontname="hebo", color=hexrgb("D4AE6A"))
    page.insert_text((x0 + pad, 134 * s), f"{project}  ·  {floor}", fontsize=15 * s, fontname="helv", color=hexrgb("F3EDE2"))
    y = hb + 34 * s
    n_rows = sum(len(ks) for _, ks in CATEGORIES); n_cats = len(CATEGORIES)
    foot = 300 * s
    avail = H - y - foot
    row = min(78 * s, avail / (n_rows + n_cats * 1.25))
    ic = row * 0.78
    for cat, keys in CATEGORIES:
        page.insert_text((x0 + pad, y + row * 0.62), cat.upper(), fontsize=row * 0.30, fontname="hebo", color=hexrgb("8A6A2E"))
        page.draw_line(fitz.Point(x0 + pad, y + row * 0.85), fitz.Point(W_total - pad, y + row * 0.85), color=hexrgb("B8944A"), width=0.8 * s)
        y += row * 1.25
        for k in keys:
            r = fitz.Rect(x0 + pad, y + (row - ic) / 2, x0 + pad + ic, y + (row - ic) / 2 + ic)
            icon_xref_stamp(r, k)
            page.insert_text((r.x1 + 18 * s, y + row * 0.50), ICON_LABEL[k], fontsize=row * 0.33, fontname="helv", color=hexrgb("17140F"))
            page.insert_text((r.x1 + 18 * s, y + row * 0.82), SUBJ_PREFIX + k.upper(), fontsize=row * 0.19, fontname="cour", color=hexrgb("8C7E6B"))
            y += row
    # footer: how to edit
    fy = H - foot + 20 * s
    page.draw_line(fitz.Point(x0 + pad, fy), fitz.Point(W_total - pad, fy), color=hexrgb("B8944A"), width=0.8 * s)
    notes = ["Every icon on the plan is a movable stamp:",
             "click to select, drag to move, Delete to remove.",
             "To add a device, copy an icon from this legend",
             "(Cmd-C / Cmd-V) and drag it into the room.",
             "Legend icons are never counted in the takeoff.",
             f"Marked up by D-One · {date}"]
    for i, t in enumerate(notes):
        page.insert_text((x0 + pad, fy + (34 + i * 34) * s), t, fontsize=17 * s, fontname="helv", color=hexrgb("4A4236"))
    return lb


def build(src_pdf, out_pdf, floor, project_name, overrides=None, project=None, placements=None, fade=0.6, zoom=2.0,
          page_no=0, preview_png=None):
    """placements: optional explicit list [{icon, cx, cy, room}] (pt, original page space) - e.g. imported from a
    legacy Preview-edited PDF; otherwise the house-style device plan is generated from room labels."""
    src = fitz.open(src_pdf); sp = src[page_no]
    W, H = sp.rect.width, sp.rect.height
    rooms, zones = detect_rooms(sp, overrides) if placements is None or overrides else ([], [])
    icon = float((overrides or {}).get("icon_pt") or max(22.0, round(0.0165 * min(W, H), 1)))
    legend_w = max(0.18 * W, 0.26 * H)
    TW = W + legend_w
    drawing = [0, 0, W, H]
    # ---- placements
    if placements is None:
        plan = device_plan(rooms, project)
        raw = []
        for r in rooms:
            box = room_box(r, icon); r["box_used"] = [round(v, 1) for v in box]
            for k, x, y in layout(box, plan[r["name"]], icon, r.get("label_bbox")):
                raw.append((k, x, y, r["name"]))
        placed = resolve_overlaps(raw, icon, drawing)
        placed, n_fixed = enforce_rooms(placed, rooms, icon)
    else:
        placed = [(p["icon"], p["cx"], p["cy"], p.get("room", "")) for p in placements]
        for r in rooms:
            r["box_used"] = [round(v, 1) for v in room_box(r, icon)]
        plan = {}
        n_fixed = 0
    # ---- backdrop: greyscale + fade
    pix = sp.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY, annots=False)
    im = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    k = 1.0 - fade
    im = im.point(lambda v: int(255 - (255 - v) * k))
    buf = io.BytesIO(); im.save(buf, "PNG", optimize=True)
    doc = fitz.open()
    pg = doc.new_page(width=TW, height=H)
    pg.insert_image(fitz.Rect(0, 0, W, H), stream=buf.getvalue())
    # ---- invisible text layer (original words, same coordinates)
    tw = fitz.TextWriter(pg.rect)
    for w in sp.get_text("words"):
        x0, y0, x1, y1, t = w[:5]
        vb = visual_bbox(sp, (x0, y0, x1, y1))
        x0, y0, x1, y1 = vb
        hgt = max(1.0, (y1 - y0))
        try:
            tw.append((x0, y1 - 0.2 * hgt), t, fontsize=hgt * 0.85)
        except Exception:
            pass
    tw.write_text(pg, render_mode=3)
    # ---- stamps
    png_cache = {}
    def stamp(rect, key, subj, room, nm):
        if key not in png_cache:
            png_cache[key] = icon_png(key, 256)
        a = pg.add_stamp_annot(rect, stamp=png_cache[key])
        a.set_info(subject=subj, content=room, title="D-One")
        a.set_name(nm) if hasattr(a, "set_name") else None
        a.update()
        return a
    fslug = slug(floor)
    for i, (k, x, y, room) in enumerate(placed, 1):
        stamp(fitz.Rect(x - icon / 2, y - icon / 2, x + icon / 2, y + icon / 2), k, SUBJ_PREFIX + k.upper(), room, f"d1-{fslug}-{i}")
    date = datetime.date.today().strftime("%d %b %Y")
    lb = draw_legend(pg, W, TW, H, project_name, floor,
                     lambda r, key: stamp(r, key, LEGEND_SUBJ_PREFIX + key.upper(), "D-One legend", f"d1-legend-{key}"), date)
    for a in pg.annots():                    # unique /NM per annotation (Preview uses NM for identity)
        pass
    meta = {"schema": "d1.marked_plan/v1", "project": project_name, "floor": floor, "source_pdf": str(src_pdf),
            "drawing_bbox": drawing, "d1_legend_bbox": [round(v, 2) for v in lb], "icon_pt": icon, "fade": fade,
            "rooms": [{"name": r["name"], "type": r["type"], "box": r.get("box_used"), "label_bbox": r.get("label_bbox"),
                       "source": r["source"]} for r in rooms],
            "placed_at_markup": dict(Counter(k for k, *_ in placed)), "created": datetime.datetime.now().isoformat(timespec="seconds")}
    write_meta(doc, meta)
    write_page_meta(pg, lb, meta)
    Path(out_pdf).parent.mkdir(parents=True, exist_ok=True)
    doc.save(out_pdf, garbage=3, deflate=True)
    doc.close()
    # verify
    chk = fitz.open(out_pdf)
    st = [a for a in chk[0].annots() if a.type[1] == "Stamp"]
    n_leg = sum(1 for a in st if (a.info.get("subject") or "").startswith(LEGEND_SUBJ_PREFIX))
    leg_keys = {a.info["subject"][len(LEGEND_SUBJ_PREFIX):].lower() for a in st if (a.info.get("subject") or "").startswith(LEGEND_SUBJ_PREFIX)}
    assert leg_keys == set(ICON_KEYS), "FULL legend missing icons: " + str(set(ICON_KEYS) - leg_keys)
    if preview_png:
        pm = chk[0].get_pixmap(matrix=fitz.Matrix(preview_png[1], preview_png[1]))
        pm.save(preview_png[0])
    chk.close()
    report = {"out_pdf": str(out_pdf), "floor": floor, "page_pt": [TW, H], "rooms": len(rooms),
              "rooms_detail": [(r["name"], r["type"], r["source"]) for r in rooms],
              "floor_stamps": len(placed), "legend_stamps": n_leg, "legend_full": n_leg == len(ICON_KEYS),
              "counts": dict(Counter(k for k, *_ in placed)), "plan": plan, "room_fixes": n_fixed, "excluded_text_zones": len(zones), "icon_pt": icon}
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf"); ap.add_argument("out")
    ap.add_argument("--floor", default="Ground Floor"); ap.add_argument("--project", default="D-One Project")
    ap.add_argument("--overrides", help="room-override / device-plan JSON for this floor")
    ap.add_argument("--placements", help="explicit placements JSON [{icon,cx,cy,room}] (import mode)")
    ap.add_argument("--fade", type=float, default=0.6)
    a = ap.parse_args(argv)
    ov = load_json(a.overrides) if a.overrides else None
    pl = load_json(a.placements) if a.placements else None
    print(json.dumps(build(a.pdf, a.out, a.floor, a.project, ov, None, pl, a.fade), indent=1, default=str))


if __name__ == "__main__":
    main()
