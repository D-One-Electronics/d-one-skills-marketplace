#!/usr/bin/env python3
"""End-to-end tests for the D-One floorplan -> proposal pipeline.

Run:  /workspace/1sunset/venv-sunset/bin/python tests/test_pipeline.py      (writes tests/test-results.json + examples/)
Sandboxed: reads source drawings read-only, writes only inside /workspace/d1-proposal-pipeline, never POSTs.
"""
from __future__ import annotations
import io, json, random, re, shutil, sys, time, traceback
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE / "tests"))
from common import fitz, Image, ICON_KEYS, LEGEND_SUBJ_PREFIX, SUBJ_PREFIX, META_KEY, read_meta, load_json, save_json, icon_png
import pipeline, floorplan_markup, floorplan_takeoff, quote_builder
try:
    import browser_check
except ImportError:
    browser_check = None

EX = HERE / "examples"; EX.mkdir(exist_ok=True)
TMP = HERE / "runs" / "_tests"; TMP.mkdir(parents=True, exist_ok=True)
SUNSET = HERE / "projects/1-sunset/project.json"
BUCHU = Path("/workspace/grok-floorplan-prototype/fixtures_copy/drive_buchu_ground_D-One_Icons.pdf")   # Berna's Preview-edited PDF (copy)
if not BUCHU.exists():
    BUCHU = HERE / "fixtures" / "drive_buchu_ground_D-One_Icons.pdf"


def _sunset_ready():
    if not SUNSET.exists():
        return False
    pj = load_json(SUNSET)
    return all(Path(f["pdf"]).exists() for f in pj.get("floors", []))
# hand-verified reference count for Buchu ground floor (79 floor icons, legend excluded)
BUCHU_REF = {"cctv_bullet": 7, "cctv_dome": 10, "ceiling_speaker": 10, "facial_recognition_reader": 4, "intercom_door_station": 4,
             "intercom_receiver_panel": 2, "light_switch_keypad": 10, "motion_sensor": 11, "touch_panel": 3, "tv": 2, "wall_speaker": 8,
             "wireless_access_point": 8}
RESULTS = {}


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


# ------------------------------------------------------------------ 1. 1 Sunset L1-L3 end to end
def test_sunset_e2e():
    rep = pipeline.run(SUNSET, HERE / "runs/1-sunset", from_stage=1, recalc=True, log=lambda *_: None)
    out = Path(rep["out_dir"]); r = {"pipeline_seconds": rep["seconds"]}
    s1 = rep["stages"]["1_markup"]
    for f in s1:
        check(f["legend_full"] and f["legend_stamps"] == 20, f"full legend missing on {f['floor']}")
    t = load_json(out / "takeoff.json")
    for f1, ft in zip(s1, t["floors"]):
        doc = fitz.open(f1["out_pdf"]); meta = read_meta(doc)
        check(Counter(meta["placed_at_markup"]) == Counter(ft["counts"]), f"{ft['floor']}: takeoff != markup")
        check(meta.get("d1_legend_bbox") and ft["legend_bbox_source"] == "pdf-metadata", "legend bbox metadata")
        # B&W backdrop: page image is greyscale; text layer preserved
        imgs = doc[0].get_images(full=True)
        check(any(doc.extract_image(x[0]).get("colorspace") == 1 for x in imgs), "backdrop not greyscale")
        check(len(doc[0].get_text("words")) > 50, "text layer missing")
        st = [a for a in doc[0].annots() if a.type[1] == "Stamp" and not a.info["subject"].startswith(LEGEND_SUBJ_PREFIX)]
        mism = [(a.info["content"], d["room"]) for a, d in zip(st, ft["devices"]) if a.info["content"] != d["room"]]
        check(not mism, f"{ft['floor']}: Stage 1 room != Stage 2 geometric room {mism}")
        check(ft["stats"]["unassigned"] == 0 and ft["stats"]["unidentified"] == 0, "unassigned/unidentified devices")
        a, b = ft["stats"]["tag_vs_pixel_agreement"].split("/"); check(a == b, "tag/pixel disagreement")
        doc.close()
    r["markup"] = [{k: f[k] for k in ("floor", "rooms", "floor_stamps", "legend_stamps")} for f in s1]
    r["takeoff"] = {f["floor"]: {"devices": f["stats"]["floor_devices"], "rooms": len(f["rooms"]), "tag_vs_pixel": f["stats"]["tag_vs_pixel_agreement"],
                                 "unassigned": f["stats"]["unassigned"]} for f in t["floors"]}
    r["takeoff_total"] = t["totals"]["devices"]
    q = load_json(out / "quote.json"); tt = {k: q["tiers"][k]["totals"] for k in ("Entry", "Mid", "Premium")}
    check(0 < tt["Entry"]["subtotal_ex_vat"] < tt["Mid"]["subtotal_ex_vat"] < tt["Premium"]["subtotal_ex_vat"], "tier ordering")
    for k, v in tt.items():
        check(abs(v["labour_sell"] - v["hours_total"] * 1250) < 0.5, "labour = hours x R1250")
        check(abs(v["design_fee"] - 0.05 * v["equipment_sell"]) < 0.5, "design fee 5%")
        check(abs(v["total_incl_vat"] - v["subtotal_ex_vat"] * 1.15) < 1, "VAT 15%")
    # xlsx formulas (recalculated by LibreOffice) == json
    from openpyxl import load_workbook
    ws = load_workbook(out / "quote.xlsx", data_only=True)["Summary"]
    rows = {ws.cell(i, 1).value: [ws.cell(i, c).value for c in (2, 3, 4)] for i in range(1, 40)}
    xl = rows.get("Total excl. VAT")
    check(xl and all(abs(x - tt[k]["subtotal_ex_vat"]) < 2 for x, k in zip(xl, ("Entry", "Mid", "Premium"))), f"xlsx totals {xl}")
    r["quote_ex_vat"] = {k: round(v["subtotal_ex_vat"], 2) for k, v in tt.items()}
    r["quote_incl_vat"] = {k: round(v["total_incl_vat"], 2) for k, v in tt.items()}
    r["quote_hours"] = {k: v["hours_total"] for k, v in tt.items()}
    r["unpriced"] = [u["sku"] for u in q["unpriced"]]
    r["xlsx_formulas_match_json"] = True
    html = (out / "proposal.html").read_text()
    ext = re.findall(r'(?:src|href)\s*=\s*["\'](https?:[^"\']+)', html) + re.findall(r'url\((["\']?)https?:', html)
    check(not ext, f"external assets referenced: {ext[:3]}")
    check("fetch(" not in html and "XMLHttpRequest" not in html and "sendBeacon" not in html and "<form" not in html, "network call / form in proposal")
    data = re.sub(r"data:[a-z/+0-9-]+;base64,[A-Za-z0-9+/=]+", "", html.split("const D=")[1].split(";\nconst $=")[0]).lower()
    for word in ("/ 0.6", "/0.6", "margin_divisor", "odoo", '"cost', "cost /", "pricelist", "open:"):
        check(word not in data, f"internal pricing leaked to client page: {word}")
    r["proposal_bytes"] = len(html.encode()); r["proposal_external_refs"] = 0
    return r


# ------------------------------------------------------------------ 2. Buchu 79 icons (pixel fallback) + Stage1 import round trip
def test_buchu():
    check(BUCHU.exists(), "Buchu fixture missing")
    t = floorplan_takeoff.run([str(BUCHU)], "Buchu House", TMP / "buchu_takeoff.json", TMP / "buchu_takeoff.xlsx", ["Ground Floor"])
    f = t["floors"][0]
    check(f["stats"]["floor_devices"] == 79, f"Buchu devices {f['stats']['floor_devices']}")
    check(dict(f["counts"]) == BUCHU_REF, f"Buchu per-type mismatch {f['counts']}")
    check(f["stats"]["by_method"] == {"pixel-similarity": 79}, f"methods {f['stats']['by_method']}")
    r = {"devices": 79, "per_type_exact": True, "by_method": f["stats"]["by_method"], "legend_excluded": f["stats"]["legend_stamps_excluded"],
         "legend_source": f["legend_bbox_source"], "pixel_min_score": f["stats"]["pixel_min_score"], "pixel_min_margin": f["stats"]["pixel_min_margin"]}
    # round trip: re-issue as a D-One marked plan (B&W + full legend + tagged stamps), then take off again
    pl = [{"icon": d["type"], "cx": d["cx"], "cy": d["cy"], "room": d["room"]} for d in f["devices"]]
    out = EX / "Buchu-GF-D1-Markup-Reissued.pdf"
    rep = floorplan_markup.build(str(BUCHU), out, "Ground Floor", "Buchu House", None, None, placements=pl)
    check(rep["legend_full"], "reissued Buchu legend incomplete")
    t2 = floorplan_takeoff.run([str(out)], "Buchu House", TMP / "buchu_rt.json", None, ["Ground Floor"])["floors"][0]
    check(dict(t2["counts"]) == BUCHU_REF, f"round trip counts {t2['counts']}")
    pos1 = sorted((d["type"], round(d["cx"]), round(d["cy"])) for d in f["devices"])
    pos2 = sorted((d["type"], round(d["cx"]), round(d["cy"])) for d in t2["devices"])
    check(pos1 == pos2, "round trip positions changed")
    r["round_trip"] = {"devices": t2["stats"]["floor_devices"], "counts_exact": True, "positions_exact": True,
                       "methods": t2["stats"]["by_method"], "tag_vs_pixel": t2["stats"]["tag_vs_pixel_agreement"], "legend_stamps": rep["legend_stamps"]}
    return r


# ------------------------------------------------------------------ 3. Preview edit simulation
def _reencoded_png(annot, rng):
    """Raster of the stamp as Preview would re-save it: rendered, downscaled, JPEG-compressed, back to an image stream."""
    z = rng.uniform(2.5, 5.0)
    im = floorplan_takeoff.annot_img(annot).resize((int(annot.rect.width * z), int(annot.rect.height * z)), Image.LANCZOS)
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=rng.randint(55, 85))
    out = io.BytesIO(); Image.open(io.BytesIO(buf.getvalue())).save(out, "PNG")
    return out.getvalue()


def _reencode_all(doc, rng):
    """Replace every stamp with a fresh annotation carrying a re-encoded image (new xref, new bytes), same rect."""
    pg = doc[0]; n = 0
    for a in [x for x in pg.annots() if x.type[1] == "Stamp"]:
        r = fitz.Rect(a.rect); png = _reencoded_png(a, rng)
        pg.delete_annot(a)
        b = pg.add_stamp_annot(r, stamp=png); b.update(); n += 1
    return n


def preview_edit(src, dst, rng, strip_meta="none"):
    """move 3 floor stamps into other rooms, delete 2, duplicate 2 (re-encoded copy), strip /Subj everywhere,
    set /Contents + /Name 'Approved', re-encode every appearance image. Returns expected Counter[(type, room)]."""
    doc = fitz.open(src); pg = doc[0]; meta = read_meta(doc)
    rooms = [r for r in meta["rooms"] if r.get("box")]
    def room_at(x, y):
        c = [r for r in rooms if r["box"][0] <= x <= r["box"][2] and r["box"][1] <= y <= r["box"][3]]
        return min(c, key=lambda r: (r["box"][2] - r["box"][0]) * (r["box"][3] - r["box"][1]))["name"] if c else None
    floor = [a for a in pg.annots() if a.type[1] == "Stamp" and (a.info.get("subject") or "").startswith(SUBJ_PREFIX)
             and not a.info["subject"].startswith(LEGEND_SUBJ_PREFIX)]
    exp = {a.xref: [a.info["subject"][len(SUBJ_PREFIX):].lower(), a.info.get("content")] for a in floor}
    picks = rng.sample(floor, 7)
    moves, dels, dups = picks[:3], picks[3:5], picks[5:7]
    icon = meta["icon_pt"]
    log = {"moved": [], "deleted": [], "duplicated": []}
    for a in moves:
        cur = exp[a.xref][1]
        tgt = rng.choice([r for r in rooms if r["name"] != cur and room_at((r["box"][0] + r["box"][2]) / 2, (r["box"][1] + r["box"][3]) / 2) == r["name"]])
        bx = tgt["box"]; cx = (bx[0] + bx[2]) / 2 + rng.uniform(-0.15, 0.15) * (bx[2] - bx[0]); cy = (bx[1] + bx[3]) / 2 + rng.uniform(-0.15, 0.15) * (bx[3] - bx[1])
        a.set_rect(fitz.Rect(cx - icon / 2, cy - icon / 2, cx + icon / 2, cy + icon / 2)); a.update()
        exp[a.xref][1] = room_at(cx, cy); log["moved"].append((exp[a.xref][0], cur, exp[a.xref][1]))
    new = []
    for a in dups:
        k, room = exp[a.xref]
        bx = next(r["box"] for r in rooms if r["name"] == room)
        # paste near the original but still inside its room
        for _ in range(50):
            cx = (a.rect.x0 + a.rect.x1) / 2 + rng.uniform(-1.6, 1.6) * icon; cy = (a.rect.y0 + a.rect.y1) / 2 + rng.uniform(-1.6, 1.6) * icon
            if room_at(cx, cy) == room:
                break
        b = pg.add_stamp_annot(fitz.Rect(cx - icon / 2, cy - icon / 2, cx + icon / 2, cy + icon / 2), stamp=_reencoded_png(a, rng))
        b.update(); new.append((k, room_at(cx, cy))); log["duplicated"].append((k, room))
    for a in dels:
        log["deleted"].append(tuple(exp.pop(a.xref)))
        pg.delete_annot(a)
    # Preview-style save: strip /Subj, Contents/Name "Approved", re-encode every stamp image (legend too)
    n_re = _reencode_all(doc, rng)
    for a in [x for x in pg.annots() if x.type[1] == "Stamp"]:
        doc.xref_set_key(a.xref, "Subj", "null"); doc.xref_set_key(a.xref, "T", "null")
        doc.xref_set_key(a.xref, "Contents", "(Approved)"); doc.xref_set_key(a.xref, "Name", "/Approved")
    if strip_meta in ("info", "all"):
        ix = int(doc.xref_get_key(-1, "Info")[1].split()[0]); doc.xref_set_key(ix, META_KEY, "null")
    if strip_meta == "all":
        m = doc.metadata; m["keywords"] = ""; doc.set_metadata(m)
    doc.save(dst, garbage=3, deflate=True); doc.close()
    expected = Counter((k, r) for k, r in exp.values()) + Counter(new)
    chk = fitz.open(dst)
    check(all(not (a.info.get("subject") or "") for a in chk[0].annots()), "subj not stripped")
    chk.close()
    return expected, log, n_re


def test_preview_simulation():
    r = {}
    src = HERE / "runs/1-sunset/Level1_marked.pdf"
    for variant, seed in (("meta-kept", 11), ("info-stripped-keywords-kept", 23), ("all-metadata-stripped", 37), ("all-metadata-stripped-seed2", 41)):
        rng = random.Random(seed)
        dst = TMP / f"L1_preview_{variant}.pdf"
        strip = {"meta-kept": "none", "info-stripped-keywords-kept": "info"}.get(variant, "all")
        exp, log, n_re = preview_edit(src, dst, rng, strip)
        f = floorplan_takeoff.run([str(dst)], "1 Sunset", TMP / f"t_{variant}.json", None, ["Level 1"])["floors"][0]
        got = Counter((d["type"], d["room"]) for d in f["devices"])
        exp_counts = Counter()
        for (k, _), n in exp.items():
            exp_counts[k] += n
        counts_ok = Counter(f["counts"]) == exp_counts
        rooms_ok = got == exp
        room_acc = sum((got & exp).values()) / max(1, sum(exp.values()))
        r[variant] = {"edits": log, "images_reencoded": n_re, "expected_devices": sum(exp.values()), "found": f["stats"]["floor_devices"],
                      "counts_exact": counts_ok, "rooms_exact": rooms_ok, "room_accuracy": round(room_acc, 4),
                      "legend_source": f["legend_bbox_source"], "rooms_source": f["rooms_source"], "by_method": f["stats"]["by_method"],
                      "legend_excluded": f["stats"]["legend_stamps_excluded"], "pixel_min_score": f["stats"]["pixel_min_score"],
                      "pixel_min_margin": f["stats"]["pixel_min_margin"]}
        check(counts_ok, f"{variant}: counts {dict(f['counts'])} != {dict(exp_counts)}")
        if True:
            check(rooms_ok, f"{variant}: rooms mismatch {got - exp} / {exp - got}")
        if variant == "meta-kept":
            shutil.copy(dst, EX / "1-Sunset-L1-after-simulated-Preview-edit.pdf")
    return r


# ------------------------------------------------------------------ 4. Chrome checks + examples
def test_chrome_and_examples():
    out = HERE / "runs/1-sunset"
    res = browser_check.check(out / "proposal.html", EX)
    for vp, d in res.items():
        check(not d["console_errors"], f"{vp} console errors {d['console_errors']}")
        check(not d["external_requests"] and not d["non_get_requests"], f"{vp} network {d['external_requests']} {d['non_get_requests']}")
        check(d["no_h_overflow"] and d["scroll_width_end"] <= (1440 if vp == "desktop" else 390), f"{vp} horizontal overflow {d['scroll_width']}")
        for k in ("tier_switch_changes_total", "per_system_override_mixed", "room_breakdown_synced", "sla_row_shown", "lightbox_open", "lightbox_zoom",
                  "lightbox_pan", "lightbox_zoom_to_room", "lightbox_esc_closes", "floor_tab_switch", "payload_has_hash", "print_hides_nav"):
            check(d[k], f"{vp}: {k} failed")
        check(d["broken_images"] == 0 and d["print_shows_all_floors"] == 3, f"{vp} images/print")
        check("Nothing was sent" in d["sign_sandbox_note"], "sign-off not sandboxed")
    # examples
    shutil.copy(out / "Level1_marked.pdf", EX / "1-Sunset-L1-D1-Markup-PreviewMovable.pdf")
    for i in (2, 3):
        shutil.copy(out / f"Level{i}_marked.pdf", EX / f"1-Sunset-L{i}-D1-Markup-PreviewMovable.pdf")
    shutil.copy(out / "quote.xlsx", EX / "1-Sunset-Quote.xlsx")
    shutil.copy(out / "takeoff.xlsx", EX / "1-Sunset-Takeoff.xlsx")
    shutil.copy(out / "proposal.html", EX / "1-Sunset-Proposal.html")
    doc = fitz.open(out / "Level1_marked.pdf"); pm = doc[0].get_pixmap(matrix=fitz.Matrix(0.62, 0.62)); pm.save(EX / "sunset-L1-markup-bw-legend.png")
    lb = read_meta(doc)["d1_legend_bbox"]; z = 1.6
    doc[0].get_pixmap(matrix=fitz.Matrix(z, z), clip=fitz.Rect(*lb)).save(EX / "sunset-L1-legend-detail.png"); doc.close()
    d = fitz.open(EX / "Buchu-GF-D1-Markup-Reissued.pdf"); d[0].get_pixmap(matrix=fitz.Matrix(0.6, 0.6)).save(EX / "buchu-GF-reissued-bw-legend.png"); d.close()
    return {vp: {k: v for k, v in d.items() if k not in ("console_errors", "external_requests", "non_get_requests")} | {
        "console_errors": len(d["console_errors"]), "external_requests": len(d["external_requests"]), "non_get_requests": len(d["non_get_requests"])}
        for vp, d in res.items()}


TESTS = [test_sunset_e2e, test_buchu, test_preview_simulation, test_chrome_and_examples]

if __name__ == "__main__":
    if not _sunset_ready():
        print("SKIP fixture-backed pipeline tests: 1 Sunset PDFs are not on this machine")
        print("Self-contained markup tests: python3 tests/test_markup_fixes.py")
        sys.exit(0)
    if browser_check is None:
        TESTS[:] = [t for t in TESTS if t.__name__ != "test_chrome_and_examples"]
        print("NOTE: playwright not installed; skipping browser checks")
    ok = True
    for t in TESTS:
        t0 = time.time()
        try:
            RESULTS[t.__name__] = {"pass": True, "result": t()}
        except Exception as e:
            ok = False; RESULTS[t.__name__] = {"pass": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-1500:]}
        RESULTS[t.__name__]["seconds"] = round(time.time() - t0, 1)
        print(("PASS " if RESULTS[t.__name__]["pass"] else "FAIL ") + t.__name__, RESULTS[t.__name__]["seconds"], "s",
              "" if RESULTS[t.__name__]["pass"] else RESULTS[t.__name__]["error"], flush=True)
    save_json(RESULTS, HERE / "tests/test-results.json")
    sys.exit(0 if ok else 1)
