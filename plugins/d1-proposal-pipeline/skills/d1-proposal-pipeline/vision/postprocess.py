#!/usr/bin/env python3
"""Deterministic post-processing for the Grok floor-plan prototype (no model calls in here).

Sub-commands
  gt       <pdf>                       ground truth from PDF Stamp annotations (own implementation, PyMuPDF)
  merge    <detections.json> [--legend-bbox x0,y0,x1,y1] [--out merged.json]
                                       tile-local vision detections -> page coords, legend exclusion, cross-tile NMS
  compare  <merged.json> <gt.json>     per-type counts + position-matched TP/FP/FN + confusions
  hours    <merged.json> [--savant-hosts N] [--amp-rule]   map counts -> approved install hours (install-hours-standard.csv)

Nothing here modifies /workspace/dsm or /workspace/dsm-box; the production Claude scripts are only *read* by humans.
"""
import argparse, csv, hashlib, json, math, re, sys, warnings
from collections import Counter, defaultdict
from pathlib import Path
warnings.filterwarnings("ignore")
HERE = Path(__file__).resolve().parent

# --- icon key <-> legend label (from dsm floorplan-icons manifest.json) --------------------------
LABEL_TO_KEY = {
 "Wireless Access Point": "wireless_access_point", "TV": "tv", "Ceiling Speaker": "ceiling_speaker",
 "Wall Speaker": "wall_speaker", "Network Point": "network_point", "Intercom (Door Station)": "intercom_door_station",
 "Facial Recognition Reader": "facial_recognition_reader", "Intercom Receiver Panel": "intercom_receiver_panel",
 "Amplifier": "amplifier", "Server Cabinet": "server_cabinet", "Motorised Blind": "motorised_blind",
 "Motorised Curtain": "motorised_curtain", "Motion Sensor": "motion_sensor", "Light Switch Keypad": "light_switch_keypad",
 "CCTV Camera \u2014 Bullet": "cctv_bullet", "CCTV Camera \u2014 Dome": "cctv_dome", "Spotlight": "spotlight",
 "Audible Sounder": "audible_sounder", "Touch Panel": "touch_panel", "Exit Button": "exit_button"}

# --- icon -> approved install-hours rows (design/wireframes/install-hours-standard.csv) -----------
# "primary" = the device's own row; "cabling" = separate cabling-point row the standard says lives elsewhere.
# `assumption` strings are surfaced in the output; None rows = NO approved row exists (reported as unmapped, never guessed).
ICON_RULES = {
 "ceiling_speaker":           {"primary": "A1",  "cabling": "P3", "assumption": None},
 "wall_speaker":              {"primary": "A2",  "cabling": "P3", "assumption": "Assumed in-wall/flush (A2). Surface-mount would be A3 - same 1.5 h today."},
 "tv":                        {"primary": "V1",  "cabling": "P2", "assumption": "Assumed <=65 in fixed/tilt (V1, 5.25 h). >=75 in/articulated is V2 (6.75 h): drawing does not give TV size."},
 "wireless_access_point":     {"primary": "N1",  "cabling": "P1", "assumption": "Assumed indoor AP (N1). Outdoor/high-ceiling is N2."},
 "network_point":             {"primary": None,  "cabling": "P1", "assumption": None},
 "intercom_door_station":     {"primary": "S6",  "cabling": "P1", "assumption": "Network point (P1) added for the IP door station - confirm."},
 "facial_recognition_reader": {"primary": "S9",  "cabling": "P1", "assumption": "Assumed standalone IP terminal (S9); network point P1 added - confirm."},
 "intercom_receiver_panel":   {"primary": "S7",  "cabling": "P1", "assumption": "Indoor monitor/handset (S7); network point P1 added - confirm."},
 "amplifier":                 {"primary": "A7",  "cabling": None, "assumption": None},
 "server_cabinet":            {"primary": "N5",  "cabling": None, "assumption": "Assumed 42U floor rack (N5)."},
 "motion_sensor":             {"primary": "C6",  "cabling": None, "assumption": None},
 "light_switch_keypad":       {"primary": "C1",  "cabling": None, "assumption": None},
 "cctv_bullet":               {"primary": "S2",  "cabling": "P1", "assumption": "Outdoor wall/eave camera (S2); network point P1 added."},
 "cctv_dome":                 {"primary": "S1",  "cabling": "P1", "assumption": "Assumed indoor dome (S1); outdoor domes would be S2. Network point P1 added."},
 "touch_panel":               {"primary": "C4",  "cabling": "P1", "assumption": "In-wall PoE panel (C4); network point P1 added."},
 "exit_button":               {"primary": "S14", "cabling": None, "assumption": None},
 "motorised_blind":           {"primary": None,  "cabling": None, "assumption": "NO approved row in the standard"},
 "motorised_curtain":         {"primary": None,  "cabling": None, "assumption": "NO approved row in the standard"},
 "spotlight":                 {"primary": None,  "cabling": None, "assumption": "NO approved row in the standard"},
 "audible_sounder":           {"primary": None,  "cabling": None, "assumption": "NO approved row in the standard"},
}

def load_rulebook(path=HERE / "install-hours-standard.csv"):
    return {r["id"]: r for r in csv.DictReader(open(path, newline=""))}

# ------------------------------------------------------------------------------------------------
def _image_key(doc, annot_xref):
    """md5 of the first image XObject reachable from the stamp's AP/N form (works for both the box script's
    'Icon' resource name and Preview-authored stamps that use /Im1)."""
    try:
        apx = int(doc.xref_get_key(annot_xref, "AP/N")[1].split()[0])
        res = doc.xref_get_key(apx, "Resources")[1]
        res_obj = doc.xref_object(int(res.split()[0])) if re.match(r"^\d+ 0 R$", res.strip()) else res
        for m in re.finditer(r"/(\w+)\s+(\d+)\s+0\s+R", res_obj):
            x = int(m.group(2))
            if "/Image" in doc.xref_object(x, compressed=False)[:400]:
                return hashlib.md5(doc.xref_stream_raw(x) or b"").hexdigest()
    except Exception:
        pass
    return None

def _icon_vec(doc, annot_xref, size=40):
    """Rasterise a stamp's appearance image to a small normalised vector (for legend matching when image streams differ)."""
    import numpy as np
    from PIL import Image
    import io
    try:
        apx = int(doc.xref_get_key(annot_xref, "AP/N")[1].split()[0])
        res = doc.xref_get_key(apx, "Resources")[1]
        res_obj = doc.xref_object(int(res.split()[0])) if re.match(r"^\d+ 0 R$", res.strip()) else res
        for m in re.finditer(r"/(\w+)\s+(\d+)\s+0\s+R", res_obj):
            x = int(m.group(2))
            if "/Image" in doc.xref_object(x, compressed=False)[:400]:
                import pymupdf as fitz
                pix = fitz.Pixmap(doc, x)
                if pix.alpha: pix = fitz.Pixmap(fitz.csRGB, pix) if False else pix
                img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGBA")
                bg = Image.new("RGBA", img.size, (255, 255, 255, 255)); bg.alpha_composite(img)
                v = np.asarray(bg.convert("L").resize((size, size), Image.LANCZOS), dtype=float).ravel()
                return (v - v.mean()) / (v.std() + 1e-6)
    except Exception:
        pass
    return None

def gt_from_annotations(pdf, page=0):
    import pymupdf as fitz
    doc = fitz.open(pdf); pg = doc[page]
    stamps = [(a.rect, _image_key(doc, a.xref)) for a in pg.annots() if a.type[1] == "Stamp"]
    texts = [(a.rect, (a.info.get("content") or "").strip()) for a in pg.annots() if a.type[1] == "FreeText"]
    if not stamps:
        raise SystemExit("no Stamp annotations -> not a layered D-One PDF; no annotation ground truth")
    frame = max(stamps, key=lambda s: s[0].width * s[0].height)[0]
    legend = [(r, k) for r, k in stamps if r != frame and frame.contains(r)]
    floor = [(r, k) for r, k in stamps if r != frame and not frame.contains(r)]
    names = {}
    for r, k in legend:
        row = [t for t in texts if abs((t[0].y0 + t[0].y1) / 2 - (r.y0 + r.y1) / 2) < r.height and t[0].x0 >= r.x0]
        if row:
            names[k] = LABEL_TO_KEY.get(min(row, key=lambda t: t[0].x0)[1], min(row, key=lambda t: t[0].x0)[1])
    n_legend_named = len(names); sim_report = {}
    # Fallback: some PDFs (e.g. icons dropped in by hand in Preview) re-encode the image per stamp, so hashes differ from the
    # legend's. Match floor stamps to legend icons by image similarity instead.
    stamp_xref = {(round(a.rect.x0, 2), round(a.rect.y0, 2)): a.xref for a in pg.annots() if a.type[1] == "Stamp"}
    if any(k not in names for _, k in floor):
        lv = {}
        for r, k in legend:
            if k in names:
                v = _icon_vec(doc, stamp_xref[(round(r.x0, 2), round(r.y0, 2))])
                if v is not None: lv[names[k]] = v
        cache = {}
        for r, k in floor:
            if k in names or k in cache: continue
            v = _icon_vec(doc, stamp_xref[(round(r.x0, 2), round(r.y0, 2))])
            if v is None or not lv: continue
            best = max(lv, key=lambda n: float((lv[n] * v).mean()))
            cache[k] = (best, float((lv[best] * v).mean()))
        for k, (n, sc) in cache.items(): names[k] = n
        sim_report.update({k[:6]: {"matched_legend_icon": n, "similarity": round(sc, 3)} for k, (n, sc) in cache.items()})
    devs = [{"type": names.get(k, f"unlabelled-{(k or 'none')[:6]}"), "cx": (r.x0 + r.x1) / 2, "cy": (r.y0 + r.y1) / 2, "w": r.width} for r, k in floor]
    return {"pdf": str(pdf), "page_pt": list(pg.rect), "legend_bbox_pt": list(frame), "legend_entries": n_legend_named,
            "similarity_matching": sim_report, "devices": devs, "counts": dict(Counter(d["type"] for d in devs)), "total": len(devs)}

# ------------------------------------------------------------------------------------------------
def merge_detections(det_path, legend_bbox=None, icon_pt=None, nms_frac=0.6):
    from PIL import Image
    det = json.load(open(det_path)); tj = json.load(open(HERE / det["tiles_json"]))
    tiles = {t["file"][:-4]: t for t in tj["tiles"]}
    base = HERE / Path(det["tiles_json"]).parent
    raw = []
    for t in det["tiles"]:
        meta = tiles[t["tile"]]; w, h = Image.open(base / meta["file"]).size
        disp_w = min(w, 1024); k = w / disp_w; s = meta["scale_px_per_pt"]; x0, y0, x1, y1 = meta["clip_pt"]
        for d in t["detections"]:
            if "xn" in d:      # normalised 0..1 coordinates (what grok_runner.py asks the model for)
                px, py = d["xn"] * w, d["yn"] * h
            else:              # displayed-image pixels (what the manual Read-tool pass recorded)
                px, py = d["x"] * k, d["y"] * k
            ex = min(px, w - px) / w, min(py, h - py) / h          # relative distance to the nearest tile edge
            raw.append({"type": d["type"], "cx": x0 + px / s, "cy": y0 + py / s, "tile": t["tile"], "edge": min(ex), "conf": d.get("conf")})
    if icon_pt is None:
        icon_pt = 90.0
    # legend exclusion (stamps inside the legend frame are NOT floor devices)
    kept = [r for r in raw if not (legend_bbox and legend_bbox[0] <= r["cx"] <= legend_bbox[2] and legend_bbox[1] <= r["cy"] <= legend_bbox[3])]
    # cross-tile NMS: prefer the detection farthest from its tile edge (icon fully visible, best context)
    kept.sort(key=lambda r: -r["edge"]); out = []
    for r in kept:
        if all(math.hypot(r["cx"] - o["cx"], r["cy"] - o["cy"]) > nms_frac * icon_pt for o in out):
            out.append(r)
    return {"fixture": det["fixture"], "method": det["method"], "blindness_note": det["blindness_note"], "raw_detections": len(raw),
            "after_legend_filter": len(kept), "devices": out, "counts": dict(Counter(o["type"] for o in out)), "total": len(out)}

def compare(merged, gt, match_frac=0.7):
    icon = sorted(d["w"] for d in gt["devices"])[len(gt["devices"]) // 2]
    rad = match_frac * icon
    unused = list(range(len(gt["devices"]))); pairs = []
    # greedy nearest matching, position only (type compared afterwards)
    cand = sorted(((math.hypot(m["cx"] - g["cx"], m["cy"] - g["cy"]), i, j) for i, m in enumerate(merged["devices"]) for j, g in enumerate(gt["devices"])))
    used_m, used_g = set(), set()
    for dist, i, j in cand:
        if dist > rad: break
        if i in used_m or j in used_g: continue
        used_m.add(i); used_g.add(j); pairs.append((i, j, dist))
    conf = Counter((gt["devices"][j]["type"], merged["devices"][i]["type"]) for i, j, _ in pairs)
    rows = {}
    for ty in sorted(set(gt["counts"]) | set(merged["counts"])):
        tp = conf.get((ty, ty), 0)
        rows[ty] = {"reference": gt["counts"].get(ty, 0), "vision": merged["counts"].get(ty, 0), "position_and_type_match": tp,
                    "miscalled_as": {b: n for (a, b), n in conf.items() if a == ty and b != ty},
                    "delta": merged["counts"].get(ty, 0) - gt["counts"].get(ty, 0)}
    return {"fixture": merged["fixture"], "match_radius_pt": round(rad, 1), "reference_total": gt["total"], "vision_total": merged["total"],
            "located_pairs": len(pairs), "vision_unmatched(FP)": merged["total"] - len(pairs), "reference_unmatched(FN)": gt["total"] - len(pairs),
            "exact_type_matches": sum(n for (a, b), n in conf.items() if a == b), "per_type": rows,
            "unmatched_vision": [{"type": merged["devices"][i]["type"], "cx": round(merged["devices"][i]["cx"]), "cy": round(merged["devices"][i]["cy"])} for i in range(len(merged["devices"])) if i not in used_m],
            "unmatched_reference": [{"type": gt["devices"][j]["type"], "cx": round(gt["devices"][j]["cx"]), "cy": round(gt["devices"][j]["cy"])} for j in range(len(gt["devices"])) if j not in used_g]}

# ------------------------------------------------------------------------------------------------
def hours(counts, rulebook=None, savant_hosts=None, amp_rule=False, rack_room_present=True):
    rb = rulebook or load_rulebook(); counts = dict(counts)
    notes = []
    if amp_rule:   # floorplan-takeoff business rule: per floor amps = max(shown, ceil(speakers/2))
        spk = counts.get("ceiling_speaker", 0) + counts.get("wall_speaker", 0)
        need = math.ceil(spk / 2); shown = counts.get("amplifier", 0)
        if need > shown:
            notes.append(f"amp rule: {spk} speakers -> {need} amplifiers (drawing shows {shown}); +{need - shown} added")
            counts["amplifier"] = need
    lines, unmapped, cabling_pts = [], [], Counter()
    tot = Counter()
    def add(rid, qty, why):
        r = rb[rid]
        line = {"rule": rid, "what": r["category"][:60], "qty": qty, "cabling_h": float(r["cabling_hours"]) * qty, "install_h": float(r["install_hours"]) * qty,
                "programming_h": float(r["programming_hours"]) * qty, "total_h": float(r["total_hours"]) * qty, "status": r["status"].split(" ")[0], "for": why}
        lines.append(line)
        for k in ("cabling_h", "install_h", "programming_h", "total_h"): tot[k] += line[k]
    for ty, n in sorted(counts.items()):
        rule = ICON_RULES.get(ty)
        if rule is None: unmapped.append({"type": ty, "qty": n, "reason": "icon type not in manifest"}); continue
        if rule["primary"]: add(rule["primary"], n, ty)
        if rule["cabling"]: cabling_pts[rule["cabling"]] += n
        if rule["primary"] is None and not rule["cabling"]:
            unmapped.append({"type": ty, "qty": n, "reason": rule["assumption"]})
        if rule["assumption"] and rule["primary"]: notes.append(f"{ty}: {rule['assumption']}")
    for rid, n in sorted(cabling_pts.items()): add(rid, n, "cabling points for devices above")
    savant = None
    if savant_hosts:
        add("C5", savant_hosts, "Savant Pro control host(s) - supplied by caller, NOT detectable from a drawing")
        savant = {"hosts": savant_hosts, "programming_h_per_host": float(rb["C5"]["programming_hours"]), "install_h_per_host": float(rb["C5"]["install_hours"])}
    else:
        notes.append("Savant Pro (C5: 2.0 h install + 32.0 h programming = 34.0 h per host) NOT included: hosts are not a drawn symbol. Pass --savant-hosts N.")
    return {"counts_used": counts, "lines": lines, "unmapped": unmapped, "totals_h": dict(tot), "savant_pro": savant, "assumptions_and_notes": notes,
            "rulebook": "design/wireframes/install-hours-standard.csv (d1brain repo); rows flagged APPROVED unless status says PROPOSED"}

def assign_zones(devices, labels_json, scale=1.0, max_dist_pt=600.0):
    """Crude zone assignment: nearest PDF text label (room name) centre. labels_json = [{x0,y0,x1,y1,t}] in *source* pt; scale maps to page pt.
    A production version should use room polygons / wall topology; nearest-label is a heuristic and is reported as such."""
    labs = json.load(open(labels_json))
    cents = [((l["x0"] + l["x1"]) / 2 * scale, (l["y0"] + l["y1"]) / 2 * scale, l["t"]) for l in labs]
    zones = defaultdict(Counter)
    for d in devices:
        best = min(cents, key=lambda c: math.hypot(d["cx"] - c[0], d["cy"] - c[1]))
        z = best[2] if math.hypot(d["cx"] - best[0], d["cy"] - best[1]) <= max_dist_pt else "UNASSIGNED"
        d["zone"] = z; zones[z][d["type"]] += 1
    return {z: dict(c) for z, c in sorted(zones.items())}

def main():
    ap = argparse.ArgumentParser(); sp = ap.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("gt"); a.add_argument("pdf"); a.add_argument("--out")
    m = sp.add_parser("merge"); m.add_argument("det"); m.add_argument("--legend-bbox"); m.add_argument("--out")
    c = sp.add_parser("compare"); c.add_argument("merged"); c.add_argument("gt"); c.add_argument("--out")
    z = sp.add_parser("zones"); z.add_argument("merged"); z.add_argument("labels"); z.add_argument("--scale", type=float, default=1.0); z.add_argument("--out")
    h = sp.add_parser("hours"); h.add_argument("merged"); h.add_argument("--savant-hosts", type=int); h.add_argument("--amp-rule", action="store_true"); h.add_argument("--out")
    x = ap.parse_args()
    if x.cmd == "gt": res = gt_from_annotations(x.pdf)
    elif x.cmd == "merge": res = merge_detections(x.det, [float(v) for v in x.legend_bbox.split(",")] if x.legend_bbox else None)
    elif x.cmd == "compare": res = compare(json.load(open(x.merged)), json.load(open(x.gt)))
    elif x.cmd == "zones":
        d = json.load(open(x.merged)); res = {"method": "nearest PDF text label (heuristic)", "zones": assign_zones(d["devices"], x.labels, x.scale)}
    else: res = hours(json.load(open(x.merged))["counts"], savant_hosts=x.savant_hosts, amp_rule=x.amp_rule)
    s = json.dumps(res, indent=1)
    if x.out: Path(x.out).write_text(s); print("wrote", x.out)
    else: print(s)
if __name__ == "__main__": main()
