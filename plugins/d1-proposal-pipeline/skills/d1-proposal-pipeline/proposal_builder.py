#!/usr/bin/env python3
"""Stage 4 - proposal_builder: quote.json + takeoff.json + adjusted marked PDFs -> self-contained proposal.html.

Single file, zero external requests: fonts, photos and plan renders are embedded as data URIs.
Sandbox by default: "Save my selections" only downloads a local file; "Accept & sign" builds the D1Brain
sign-and-freeze payload and shows it - nothing is POSTed anywhere (live posting is not implemented in this build).
"""
from __future__ import annotations
import argparse, base64, datetime, html, io, json
from pathlib import Path
from common import fitz, Image, HERE, ICON_KEYS, ICON_LABEL, CATEGORIES, icon_png, load_json, read_meta

PROP_ASSETS = HERE.parents[2] / "d-one-proposal/skills/d-one-proposal/assets"
SYS_META = {   # system -> (approved-copy section, photo slug)
    "Network & Wi-Fi": ("Network & Wi-Fi", "network"), "Audio": ("Audio", "audio"), "Video & TV": (None, "home-theatre"),
    "CCTV": ("CCTV", "cctv"), "Access & Intercom": ("Access Control", "access-control"),
    "Lighting Control": ("Lighting Control", "lighting"), "System Integration": ("System Integration", "system-integration")}
VIDEO_COPY = {"Entry": "A TV point (three data drops) and professional wall mounting at every TV position on the plans, ready for streaming, DStv and the control system. Screens are chosen with you.",
              "Mid": "The same TV points and mounting on every level - the screens themselves are selected with you once sizes are confirmed.",
              "Premium": "The same TV points and mounting on every level. For a dedicated cinema we prepare a separate, custom design."}
TIERS = ("Entry", "Mid", "Premium")
# client-safe notes only: never expose cost, margin divisor or internal OPEN items on a client page
CLIENT_NOTES = ["Prices include supply, cabling points, installation, programming, commissioning and handover at the levels shown.",
                "Screens (TVs), lighting loads and dimming modules, blind and curtain fabric, and builder's work are excluded unless listed.",
                "Ceiling speakers are supplied in pairs. Shared equipment sits in the plant room.",
                "This is an estimated budget from the marked-up drawings; final pricing follows detailed design and site confirmation."]


def b64(data: bytes, mime: str) -> str:
    return f"data:{mime};base64," + base64.b64encode(data).decode()


def webp(im: Image.Image, q=78, max_w=None) -> bytes:
    if max_w and im.width > max_w:
        im = im.resize((max_w, int(im.height * max_w / im.width)), Image.LANCZOS)
    buf = io.BytesIO(); im.convert("RGB").save(buf, "WEBP", quality=q, method=6); return buf.getvalue()


# option photos in the d-one-proposal assets that do not show the system (flagged in REFERENCE-REVIEW.md); skipped, copy only
BAD_PHOTOS = {("audio", "Mid"): "brass light toggle switch, not an audio product", ("cctv", "Premium"): "dimensioned spec drawing, not a lifestyle photo"}


def photo(slug, tier):
    if (slug, tier) in BAD_PHOTOS:
        return None
    d = PROP_ASSETS / "images" / slug
    for ext in ("jpg", "png", "webp"):
        p = d / f"{tier.lower()}.{ext}"
        if p.exists():
            return b64(webp(Image.open(p), 70, 720), "image/webp")
    return None


def fonts_css():
    meta = load_json(HERE / "assets/fonts/fonts.json"); seen = {}; css = []
    for f in meta:
        key = (f["family"], f["style"])
        seen.setdefault(key, []).append(int(f["weight"]))
    done = set()
    for f in meta:
        key = (f["family"], f["style"])
        if key in done:
            continue
        done.add(key)
        w = seen[key]
        data = (HERE / "assets/fonts" / f["file"]).read_bytes()
        css.append(f"@font-face{{font-family:'{f['family']}';font-style:{f['style']};font-weight:{min(w)} {max(w)};font-display:swap;"
                   f"src:url({b64(data, 'font/woff2')}) format('woff2');unicode-range:{f['urange']}}}")
    return "\n".join(css)


def render_floor(pdf, crop, max_w=2800):
    doc = fitz.open(pdf); pg = doc[0]; meta = read_meta(doc)
    W, H = pg.rect.width, pg.rect.height
    dw = (meta.get("drawing_bbox") or [0, 0, W, H])
    crop = crop or dw
    clip = fitz.Rect(*crop)
    z = max_w / clip.width
    pm = pg.get_pixmap(matrix=fitz.Matrix(z, z), clip=clip, annots=True)
    im = Image.frombytes("RGB", (pm.width, pm.height), pm.samples)
    doc.close()
    return im, list(crop)


def hero_from_plan(pdfs, crops):
    """Hero backdrop = the client's own drawing, inverted to gold-on-dark linework (client-specific, no stock photo)."""
    from PIL import ImageOps
    i = 1 if len(pdfs) > 1 else 0
    im, _ = render_floor(pdfs[i], crops[i] if i < len(crops) else None, max_w=1800)
    g = ImageOps.invert(im.convert("L"))                      # lines become light on black
    g = g.point(lambda v: 0 if v < 70 else v)                  # drop faded fills / noise
    col = ImageOps.colorize(g, black="#17140F", white="#D4AE6A")
    return b64(webp(col, 62), "image/webp")


def build(quote, takeoff, pdfs, out_html, project=None, sandbox=True):
    project = project or {}
    crops = [f.get("web_crop") for f in project.get("floors", [])] or [None] * len(pdfs)
    copy = load_json(HERE / "assets/approved_copy.json")
    floors = []
    for i, (pdf, tf) in enumerate(zip(pdfs, takeoff["floors"])):
        im, crop = render_floor(pdf, crops[i] if i < len(crops) else None)
        cw, ch = crop[2] - crop[0], crop[3] - crop[1]
        pct = lambda b: [round((b[0] - crop[0]) / cw * 100, 3), round((b[1] - crop[1]) / ch * 100, 3),
                         round((b[2] - b[0]) / cw * 100, 3), round((b[3] - b[1]) / ch * 100, 3)]
        rooms = [{"name": r["name"], "box": pct(r["box"]) if r.get("box") else None, "devices": r["devices"], "total": r["total"]}
                 for r in tf["rooms"] if r["name"] != "Unassigned"]
        devs = [{"k": d["type"], "x": round((d["cx"] - crop[0]) / cw * 100, 3), "y": round((d["cy"] - crop[1]) / ch * 100, 3), "r": d["room"]}
                for d in tf["devices"]]
        floors.append({"name": tf["floor"], "img": b64(webp(im, 80), "image/webp"), "w": im.width, "h": im.height,
                       "rooms": rooms, "devices": devs, "counts": tf["counts"], "n": tf["stats"]["floor_devices"]})
    systems = []
    for s in quote["systems"]:
        sec, slug_ = SYS_META.get(s, (None, None))
        cp = copy.get(sec) if sec else VIDEO_COPY
        has = {t: any(l["system"] == s for l in quote["tiers"][t]["lines"]) for t in TIERS}
        if not any(has.values()):
            continue
        systems.append({"name": s, "copy": {t: (cp or {}).get(t, "") for t in TIERS},
                        "img": {t: photo(slug_, t) for t in TIERS} if slug_ else {}, "same_all": s == "Video & TV"})
    lines = []
    for t in TIERS:
        for l in quote["tiers"][t]["lines"]:
            lines.append({"t": t, "f": l["floor"], "r": l["room"], "s": l["system"], "k": l["item"], "l": l["label"], "d": l["description"],
                          "q": l["qty"], "u": l["unit"], "e": round(l["equipment_sell"], 2), "lab": round(l["labour_sell"], 2),
                          "h": round(sum(l["hours"].values()), 2), "up": bool(l["unpriced_skus"]), "n": l.get("note") or ""})
    icons = {k: b64(icon_png(k, 96), "image/png") for k in ICON_KEYS}
    used = set(takeoff["totals"]["counts"])
    data = {"project": quote["project"], "client": quote["client"], "address": project.get("address", ""), "quote_code": quote["quote_code"],
            "generated": quote["generated"], "rb": {k: quote["rulebook"][k] for k in ("design_fee_percent", "vat_percent")}, "systems": systems, "lines": lines, "floors": floors,
            "icons": icons, "labels": ICON_LABEL, "categories": CATEGORIES, "used": sorted(used), "addons": [{k: a[k] for k in ("id", "label", "system", "sell_ex_vat")} for a in quote["addons"]], "sla": {k: v for k, v in quote["sla"].items() if not k.startswith("_")},
            "unpriced": [{"items": u["items"], "tiers": u["tiers"], "sku": u["sku"]} for u in quote["unpriced"]], "assumptions": CLIENT_NOTES, "sandbox": sandbox,
            "totals_devices": takeoff["totals"]["devices"], "sign_endpoint": "/d1brain/api/quoting/sign (planned)",
            "portal": "https://d-one.co.za/d1brain/admin/m.php?m=sales&p=portal&token=<issued-on-publish>"}
    logo = b64((PROP_ASSETS / "logo.png").read_bytes(), "image/png")
    hero = hero_from_plan(pdfs, crops)
    page = TEMPLATE.replace("/*FONTS*/", fonts_css()).replace("__LOGO__", logo).replace("__HERO__", hero) \
        .replace("__TITLE__", html.escape(f"{quote['client']} - Technology Proposal | D-One")) \
        .replace("__DATA__", json.dumps(data, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/"))
    Path(out_html).parent.mkdir(parents=True, exist_ok=True)
    Path(out_html).write_text(page, encoding="utf-8")
    return {"out": str(out_html), "bytes": len(page.encode()), "floors": len(floors), "systems": len(systems), "lines": len(lines)}


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="robots" content="noindex,nofollow"><meta name="referrer" content="no-referrer">
<title>__TITLE__</title>
<style>
/*FONTS*/
:root{--dark:#17140F;--dark2:#211D16;--dark3:#2B261D;--cream:#F3EDE2;--cream2:#EAE2D4;--gold:#B8944A;--gold-lt:#D4AE6A;--stone:#8C7E6B;--white:#F8F3EB;--blue:#1B72BE;--icon:#1379C9;
--serif:'Cormorant Garamond',Georgia,serif;--sans:'DM Sans',system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
*{box-sizing:border-box;margin:0;padding:0}html{scroll-behavior:smooth;-webkit-text-size-adjust:100%}
body{background:var(--dark);color:var(--white);font-family:var(--sans);font-weight:300;line-height:1.65;overflow-x:hidden}
img{max-width:100%;display:block}button{font:inherit;cursor:pointer}
.wrap{max-width:1240px;margin:0 auto;padding:0 32px}
section{padding:96px 0;scroll-margin-top:64px}.dark2{background:var(--dark2)}.cream{background:var(--cream);color:var(--dark)}
.eyebrow{font-size:12px;letter-spacing:.2em;text-transform:uppercase;color:var(--gold-lt);margin-bottom:12px;font-weight:400}
.cream .eyebrow{color:#7a5f27}
h1,h2,h3{font-family:var(--serif);font-weight:300;line-height:1.1}h1{font-size:clamp(46px,7vw,92px)}h2{font-size:clamp(34px,4.6vw,56px)}h3{font-size:28px;font-weight:400}
.rule{width:48px;height:1px;background:var(--gold);margin:28px 0}
.lead{max-width:680px;font-size:17px;color:#D9D0C0}.cream .lead{color:#4A4236}
.muted{color:var(--stone)}.small{font-size:13px}
/* nav */
nav.top{position:sticky;top:0;z-index:50;background:rgba(23,20,15,.97);border-bottom:1px solid var(--gold);backdrop-filter:blur(6px)}
nav.top .wrap{display:flex;align-items:center;gap:24px;height:60px}
nav.top img{height:26px;width:auto}nav.top .links{display:flex;gap:22px;margin-left:auto;overflow-x:auto;scrollbar-width:none}
nav.top .links::-webkit-scrollbar{display:none}
nav.top a{color:var(--stone);text-decoration:none;font-size:12px;letter-spacing:.18em;text-transform:uppercase;white-space:nowrap;padding:8px 0;border-bottom:1px solid transparent}
nav.top a:hover,nav.top a.on{color:var(--gold-lt);border-color:var(--gold-lt)}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;min-height:44px;padding:0 20px;border:1px solid var(--gold);background:transparent;color:var(--gold-lt);font-size:12px;letter-spacing:.18em;text-transform:uppercase}
.btn:hover{background:rgba(184,148,74,.12)}.btn.solid{background:var(--gold);color:var(--dark);font-weight:500}.btn.solid:hover{background:var(--gold-lt)}
.cream .btn{color:#6b5323}.cream .btn.solid{color:var(--dark)}
.btn:focus-visible,.card:focus-visible,.cell:focus-visible,.hot:focus-visible{outline:2px solid var(--gold-lt);outline-offset:2px}
.sandbox{background:#5a2a1f;color:#FBE3D9;font-size:12px;letter-spacing:.08em;text-align:center;padding:6px 12px}
/* hero */
.hero{position:relative;min-height:86vh;display:flex;align-items:flex-end;padding:0;background:#000}
.hero .bg{position:absolute;inset:0;background:center 40%/cover no-repeat;opacity:.8}
.hero::after{content:"";position:absolute;inset:0;background:linear-gradient(to top,rgba(23,20,15,1) 6%,rgba(23,20,15,.55) 55%,rgba(23,20,15,.2))}
.hero .wrap{position:relative;z-index:2;padding-top:120px;padding-bottom:64px;width:100%}
.hero .sub{font-family:var(--serif);font-style:italic;font-size:24px;color:var(--gold-lt);margin-top:10px}
.stats{display:flex;flex-wrap:wrap;gap:0;margin-top:40px;border-top:1px solid rgba(184,148,74,.35)}
.stats div{padding:18px 28px 0 0;margin-right:28px}.stats b{display:block;font-family:var(--serif);font-size:38px;font-weight:300;color:var(--white);line-height:1}
.stats span{font-size:11px;letter-spacing:.2em;text-transform:uppercase;color:var(--stone)}
/* steps */
.steps{display:grid;grid-template-columns:repeat(4,1fr);gap:20px;margin-top:40px}
.step{border-top:1px solid var(--gold);padding-top:18px}.step b{font-family:var(--serif);font-size:30px;font-weight:300;color:var(--gold-lt)}
/* tier cards */
.tiers{display:grid;grid-template-columns:repeat(3,1fr);gap:20px;margin-top:40px}
.card{position:relative;background:var(--dark2);border:1px solid rgba(184,148,74,.25);padding:28px;text-align:left;color:inherit;transition:border-color .2s,transform .2s,background .2s}
.card:hover{border-color:var(--gold);transform:translateY(-2px)}
.card.sel{border-color:var(--gold);background:var(--dark3);box-shadow:inset 3px 0 0 var(--gold),0 0 0 1px var(--gold)}
.card .dot{position:absolute;top:22px;right:22px;width:16px;height:16px;border-radius:50%;border:1px solid var(--gold)}.card.sel .dot{background:var(--gold)}
.card .price{font-family:var(--serif);font-size:40px;color:var(--white);margin:14px 0 2px}.card .vat{font-size:12px;color:var(--stone)}
.card ul{list-style:none;margin-top:18px;border-top:1px solid rgba(184,148,74,.2)}
.card li{font-size:14px;padding:8px 0;border-bottom:1px solid rgba(255,255,255,.05);display:flex;justify-content:space-between;gap:12px}
.card li span:last-child{color:var(--gold-lt);white-space:nowrap}
.mixed{margin-top:18px;font-size:13px;color:var(--gold-lt);min-height:20px}
/* matrix */
.matrix{margin-top:56px;border-top:1px solid rgba(184,148,74,.35)}
.mrow{display:grid;grid-template-columns:1.25fr repeat(3,1fr) .6fr;border-bottom:1px solid rgba(255,255,255,.07)}
.mrow.head{font-size:11px;letter-spacing:.2em;text-transform:uppercase;color:var(--stone)}.mrow.head div{padding:14px 12px}
.mname{padding:18px 12px}.mname b{font-family:var(--serif);font-size:24px;font-weight:400;display:block}.mname .small{color:var(--stone)}
.cell{background:transparent;border:0;border-left:1px solid rgba(255,255,255,.05);color:inherit;text-align:left;padding:16px 12px;position:relative}
.cell:hover{background:rgba(184,148,74,.07)}.cell.sel{background:rgba(184,148,74,.14);box-shadow:inset 0 -2px 0 var(--gold)}
.cell .p{font-family:var(--serif);font-size:22px;color:var(--white)}.cell .d{font-size:12px;color:var(--stone);display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;margin-top:4px}
.cell.none .p{font-size:15px;font-family:var(--sans);color:var(--stone)}
.cell .up{font-size:11px;color:#E9A58F;display:block;margin-top:4px}
.more{background:none;border:0;color:var(--gold-lt);font-size:12px;letter-spacing:.12em;text-transform:uppercase;margin-top:6px;padding:6px 0}
.sysdetail{grid-column:1/-1;display:none;padding:8px 12px 28px;gap:20px;grid-template-columns:repeat(3,1fr)}
.sysdetail.open{display:grid}.sysdetail figure{background:var(--dark2);border:1px solid rgba(255,255,255,.06)}
.sysdetail img{width:100%;height:170px;object-fit:cover}.sysdetail figcaption{padding:14px;font-size:13px;color:#CFC6B6}
.sysdetail figcaption b{display:block;color:var(--gold-lt);font-size:11px;letter-spacing:.2em;text-transform:uppercase;font-weight:400;margin-bottom:6px}
/* extras */
.extras{display:grid;grid-template-columns:1fr 1fr;gap:28px;margin-top:56px}
.box{border:1px solid rgba(184,148,74,.3);padding:24px}
.opt{display:flex;gap:14px;align-items:flex-start;padding:12px 0;border-bottom:1px solid rgba(255,255,255,.06);cursor:pointer}
.opt input{margin-top:5px;accent-color:var(--gold);width:18px;height:18px;flex:none}.opt .r{margin-left:auto;color:var(--gold-lt);white-space:nowrap}
/* plans */
.ptabs{display:flex;gap:10px;margin:32px 0 18px;flex-wrap:wrap}
.ptab{min-height:44px;padding:0 20px;border:1px solid var(--gold);background:transparent;color:#6b5323;font-size:12px;letter-spacing:.2em;text-transform:uppercase}
.ptab.on{background:var(--gold);color:var(--dark)}
.planwrap{display:grid;grid-template-columns:1fr 320px;gap:24px;align-items:start}
.plan{position:relative;background:#fff;border:1px solid #d8cfbf;cursor:zoom-in;overflow:hidden}
.plan img{width:100%;height:auto}
.hot{position:absolute;border:1.5px solid rgba(184,148,74,0);background:rgba(184,148,74,0);transition:.15s;border-radius:2px}
.hot:hover,.hot.on{border-color:var(--gold);background:rgba(184,148,74,.16)}
.hot span{position:absolute;left:0;top:-24px;background:var(--dark);color:var(--gold-lt);font-size:11px;letter-spacing:.08em;padding:3px 8px;white-space:nowrap;opacity:0;transition:.15s;pointer-events:none}
.hot:hover span,.hot.on span{opacity:1}
.zoomhint{position:absolute;right:12px;bottom:12px;background:rgba(23,20,15,.88);color:var(--gold-lt);font-size:11px;letter-spacing:.15em;text-transform:uppercase;padding:8px 12px;pointer-events:none}
.rlist{background:#fff;border:1px solid #d8cfbf;max-height:72vh;overflow:auto}
.rlist h4{font-family:var(--sans);font-size:11px;letter-spacing:.2em;text-transform:uppercase;color:#7a5f27;padding:14px 16px 8px;font-weight:500}
.ritem{display:block;width:100%;text-align:left;border:0;border-top:1px solid #eee5d6;background:none;padding:12px 16px;color:var(--dark)}
.ritem:hover,.ritem.on{background:#f6f0e4}.ritem b{font-weight:500;display:flex;justify-content:space-between}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}.chip{display:inline-flex;align-items:center;gap:4px;font-size:12px;color:#4A4236;background:#f3eee4;border-radius:12px;padding:2px 8px 2px 3px}
.chip img{width:18px;height:18px}.dark .chip,.dark2 .chip{background:rgba(255,255,255,.06);color:#D9D0C0}
.legend{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:4px 18px;margin-top:20px;font-size:13px;color:#4A4236}
.legend div{display:flex;align-items:center;gap:8px}.legend img{width:22px;height:22px}.legend .off{opacity:.38}
/* lightbox */
.lb{position:fixed;inset:0;z-index:100;background:rgba(10,9,7,.96);display:none;flex-direction:column}
.lb.open{display:flex}.lbbar{display:flex;align-items:center;gap:10px;padding:10px 14px;border-bottom:1px solid rgba(184,148,74,.4);flex-wrap:wrap}
.lbbar .t{font-family:var(--serif);font-size:22px;margin-right:auto}.lbbar .btn{min-height:40px;padding:0 14px}
.lbstage{position:relative;flex:1;overflow:hidden;touch-action:none;cursor:grab;background:#fff}.lbstage.drag{cursor:grabbing}
.lbin{position:absolute;left:0;top:0;transform-origin:0 0;will-change:transform}
.lbin img{max-width:none;user-select:none;-webkit-user-drag:none}
.lbin .hb{position:absolute;border:3px solid var(--gold);background:rgba(184,148,74,.12);box-shadow:0 0 0 9999px rgba(0,0,0,.18);pointer-events:none;display:none}
.lbrooms{display:flex;gap:6px;overflow-x:auto;padding:8px 14px;border-top:1px solid rgba(184,148,74,.3)}
.lbrooms button{flex:none;border:1px solid rgba(184,148,74,.5);background:none;color:var(--cream);font-size:12px;padding:6px 10px;min-height:36px}
.lbrooms button.on{background:var(--gold);color:var(--dark)}
/* rooms */
.rooms{display:grid;grid-template-columns:repeat(2,1fr);gap:20px;margin-top:28px}
.room{background:#fff;border:1px solid #ddd3c2;padding:22px;color:var(--dark)}
.room header{display:flex;justify-content:space-between;align-items:baseline;gap:12px}
.room h3{font-size:26px}.room .tot{font-family:var(--serif);font-size:24px;white-space:nowrap}
.room table{width:100%;border-collapse:collapse;margin-top:14px;font-size:13px}
.room td{padding:7px 0;border-top:1px solid #efe7da;vertical-align:top}.room td.r{text-align:right;white-space:nowrap;padding-left:10px}
.room td .s{display:block;font-size:11px;color:#8a7c66;letter-spacing:.04em}
.room .view{margin-top:14px}.floorh{font-family:var(--serif);font-size:34px;margin:56px 0 0;color:var(--dark)}
.floorh:first-of-type{margin-top:24px}
/* summary */
table.sum{width:100%;border-collapse:collapse;margin-top:28px;font-size:15px}
table.sum th{font-size:11px;letter-spacing:.2em;text-transform:uppercase;color:#7a5f27;text-align:left;padding:10px 8px;border-bottom:1px solid var(--gold);font-weight:500}
table.sum td{padding:12px 8px;border-bottom:1px solid #e2d8c6}table.sum .r{text-align:right;white-space:nowrap}
table.sum tr.tot td{font-family:var(--serif);font-size:22px;border-top:1px solid var(--dark)}table.sum tr.grand td{font-family:var(--serif);font-size:28px}
.note{font-size:13px;color:#6b604f;margin-top:16px;max-width:820px}
.flag{background:#fbf0e6;border-left:3px solid #c0703f;padding:12px 16px;font-size:13px;color:#5a3a22;margin-top:18px}
/* sign */
.sign{display:grid;grid-template-columns:1.1fr .9fr;gap:40px;margin-top:32px}
.form label{display:block;font-size:11px;letter-spacing:.2em;text-transform:uppercase;color:var(--stone);margin:18px 0 6px}
.form input[type=text],.form input[type=email]{width:100%;min-height:46px;background:transparent;border:1px solid rgba(184,148,74,.5);color:var(--white);padding:0 14px;font:inherit}
.form .chk{display:flex;gap:10px;margin-top:18px;font-size:14px;color:#D9D0C0;align-items:flex-start}.form .chk input{accent-color:var(--gold);width:18px;height:18px;margin-top:3px}
pre.payload{background:#0e0c09;border:1px solid rgba(184,148,74,.35);color:#cfc6b6;font-size:12px;padding:16px;overflow:auto;max-height:420px;white-space:pre-wrap;word-break:break-word}
.status{font-size:13px;margin-top:14px;color:var(--gold-lt)}
/* sticky total */
.dock{position:fixed;left:0;right:0;bottom:0;z-index:40;background:rgba(23,20,15,.97);border-top:1px solid var(--gold);transform:translateY(110%);transition:transform .25s}
.dock.show{transform:none}.dock .wrap{display:flex;align-items:center;gap:18px;min-height:62px;flex-wrap:wrap;padding-top:6px;padding-bottom:6px}
.dock .cfg{font-size:12px;color:var(--stone);letter-spacing:.06em}.dock .amt{margin-left:auto;font-family:var(--serif);font-size:28px}
footer{padding:56px 0 110px;background:var(--dark);color:var(--stone);font-size:13px;border-top:1px solid rgba(184,148,74,.3)}
footer img{height:28px;width:auto;margin-bottom:16px}
@media (max-width:960px){.planwrap{grid-template-columns:1fr}.rlist{max-height:none}.rooms{grid-template-columns:1fr}.sign,.extras{grid-template-columns:1fr}
 .steps{grid-template-columns:1fr 1fr}.tiers{grid-template-columns:1fr}.sysdetail.open{grid-template-columns:1fr}}
@media (max-width:720px){.wrap{padding:0 18px}section{padding:64px 0}nav.top .links{gap:16px}nav.top .prt{display:none}
 .mrow{grid-template-columns:1fr 1fr 1fr;}.mrow.head{display:none}.mname{grid-column:1/-1;padding-bottom:4px}.cell{border-left:0;border-top:1px solid rgba(255,255,255,.05)}
 .cell.none{grid-column:1/-1}.stats b{font-size:30px}.stats div{padding-right:10px;margin-right:16px}.card{padding:22px}.card .price{font-size:34px}
 .dock .amt{font-size:22px}.dock .cfg{display:none}.lbbar .t{font-size:18px;width:100%}table.sum{font-size:13px}table.sum tr.grand td{font-size:22px}
 .hide-m{display:none}
 table.sum th:nth-child(3),table.sum th:nth-child(4),table.sum tbody tr:not(.tot):not(.grand) td:nth-child(3),table.sum tbody tr:not(.tot):not(.grand) td:nth-child(4){display:none}
 table.sum td,table.sum th{padding:10px 4px;overflow-wrap:anywhere}.room h3{font-size:22px}.room .tot{font-size:20px}}
@media print{
 @page{size:A4;margin:14mm}
 body{background:#fff;color:#111}nav.top,.dock,.lb,.btn,.more,.sandbox-hide,.zoomhint,.ptabs,.lbrooms,.form,.hot span{display:none!important}
 section,.cream,.dark2{background:#fff!important;color:#111!important;padding:18px 0;break-inside:auto}
 .hero{min-height:auto;background:#fff}.hero .bg,.hero::after{display:none}.hero .wrap{padding:0}
 h1{font-size:44px;color:#111}h2{font-size:30px;color:#111;break-after:avoid}.lead,.muted,.card li,.cell .d,.stats span{color:#333!important}
 .eyebrow{color:#7a5f27!important}.card,.room,.box,.rlist,.plan{background:#fff!important;border:1px solid #bbb!important;color:#111!important;break-inside:avoid}
 .card .price,.cell .p,.stats b{color:#111!important}.tiers{grid-template-columns:repeat(3,1fr)}
 .print-floors .pfloor{display:block!important;break-before:page}.planwrap{display:none!important}
 .rooms{grid-template-columns:1fr 1fr}.sysdetail{display:none!important}#sign{break-before:page}
 a{color:#111}footer{padding:12px 0;color:#333}
 #how,.matrix,.mixed,.legend .off{display:none!important}.wrap{padding:0;max-width:none}.lead{font-size:12px}.rule{margin:10px 0}
 .card{padding:12px}.card h3{font-size:18px}.card .price{font-size:24px;margin:6px 0 0}.card li{font-size:10px;padding:3px 0}.tiers{gap:10px;margin-top:14px}
 .extras{grid-template-columns:1fr 1fr;gap:12px;margin-top:14px}.opt{padding:5px 0;font-size:11px}.box{padding:12px}
 .room{padding:12px}.room h3{font-size:18px}.room table{font-size:10px}.room td{padding:3px 0}.chips{display:none}.floorh{font-size:22px;margin-top:14px}
 table.sum{font-size:11px}table.sum td{padding:5px 8px}#plans .lead{display:none}}
.print-floors .pfloor{display:none}.print-floors img{border:1px solid #ccc;margin-top:8px}
</style></head>
<body>
<div class="sandbox sandbox-hide" id="sbx" hidden>DRAFT · TEST OUTPUT · sandbox mode: selections and sign-off stay on this device - nothing is sent to D-One</div>
<nav class="top" aria-label="Sections"><div class="wrap"><img src="__LOGO__" alt="D-One"><div class="links">
<a href="#options">Options</a><a href="#plans">Plans</a><a href="#rooms">Rooms</a><a href="#investment">Investment</a><a href="#sign">Sign-off</a></div>
<button class="btn prt" onclick="window.print()" title="Print or save as PDF">Print / PDF</button></div></nav>

<header class="hero" id="top"><div class="bg" style="background-image:url(__HERO__)"></div><div class="wrap">
<div class="eyebrow">D-One · Technology Proposal</div><h1 id="hClient"></h1><div class="sub" id="hProject"></div><div class="rule"></div>
<p class="lead">This document outlines the technology options for your home. For each system, choose the level that suits you. There are no right or wrong answers — your selections give us what we need to prepare a detailed proposal.</p>
<div class="stats" id="hStats"></div></div></header>

<section class="dark2" id="how"><div class="wrap"><div class="eyebrow">How this works</div><h2>Your home, drawn and priced room by room</h2><div class="rule"></div>
<div class="steps"><div class="step"><b>01</b><p>We marked up your architect's drawings with every device, room by room.</p></div>
<div class="step"><b>02</b><p>Pick a level for the whole home, or a different level per system.</p></div>
<div class="step"><b>03</b><p>Open the plans to see exactly where everything goes. Tap a room to zoom in.</p></div>
<div class="step"><b>04</b><p>Add support and extras, then accept. Your choice is frozen into the final quote.</p></div></div></div></section>

<section id="options"><div class="wrap"><div class="eyebrow">01 — Choose your level</div><h2>Entry, Mid or Premium</h2><div class="rule"></div>
<p class="lead">Every option covers the same rooms and the same device positions on your plans. The levels change the equipment, the finishes and how much the home does for you. Tap a level to apply it to every system, then fine-tune per system below.</p>
<div class="tiers" id="tierCards" role="radiogroup" aria-label="Level for the whole home"></div>
<div class="mixed" id="mixedNote"></div>
<div class="matrix" id="matrix"><div class="mrow head"><div>System</div><div>Entry</div><div>Mid</div><div>Premium</div><div>Not needed</div></div></div>
<div class="extras"><div class="box"><div class="eyebrow">Optional extras</div><div id="addons"></div></div>
<div class="box"><div class="eyebrow">Care plan (monthly)</div><div id="sla"></div><p class="small muted" style="margin-top:12px">Billed monthly from handover, separate from the installation total. Hours beyond the plan allowance at R<span id="xr"></span>/h ex VAT.</p></div></div>
</div></section>

<section class="cream" id="plans"><div class="wrap"><div class="eyebrow">02 — Where everything goes</div><h2>Your plans, marked up</h2><div class="rule"></div>
<p class="lead">These are your architect's drawings in black and white with D-One's devices in blue. Hover or tap a room to see what is in it; click the plan to open it full screen and zoom right in.</p>
<div class="ptabs" id="ptabs" role="tablist"></div>
<div class="planwrap"><div class="plan" id="plan" tabindex="0" aria-label="Open plan full screen"><img id="planImg" alt="Marked-up floor plan"><div id="hots"></div><div class="zoomhint">Click to zoom ⤢</div></div>
<div class="rlist" id="rlist"></div></div>
<div class="legend" id="legend"></div>
<div class="print-floors" id="printFloors"></div>
</div></section>

<section class="cream" id="rooms" style="background:var(--cream2)"><div class="wrap"><div class="eyebrow">03 — Room by room</div><h2>What each room gets</h2><div class="rule"></div>
<p class="lead">Updates with the levels you choose. Shared equipment (rack, network core, recorders, control host) sits with the plant room.</p>
<div id="roomsOut"></div></div></section>

<section class="cream" id="investment"><div class="wrap"><div class="eyebrow">04 — Investment</div><h2>Your estimated budget</h2><div class="rule"></div>
<p class="lead">All prices exclude VAT; VAT is shown separately. Supply, installation, cabling, programming, design and handover are included.</p>
<table class="sum" id="sumTable"></table><div id="sumNotes"></div>
<div style="margin-top:28px;display:flex;gap:12px;flex-wrap:wrap"><button class="btn solid" id="saveBtn">Save my selections</button><button class="btn" onclick="window.print()">Print / save as PDF</button></div>
<p class="status" id="saveNote" style="color:#7a5f27"></p></div></section>

<section id="sign"><div class="wrap"><div class="eyebrow">05 — Accept &amp; sign</div><h2>Freeze your configuration</h2><div class="rule"></div>
<p class="lead">When you accept, D-One locks this exact configuration — the levels, extras, care plan and the marked-up drawings — into a signed quote in our system. Nothing changes without a new revision.</p>
<div class="sign"><div class="form"><label for="sgName">Full name</label><input id="sgName" type="text" autocomplete="name">
<label for="sgEmail">Email</label><input id="sgEmail" type="email" autocomplete="email">
<div class="chk"><input type="checkbox" id="sgOk"><label for="sgOk" style="all:unset">I accept this configuration and the estimated budget, subject to detailed design and final scope.</label></div>
<div style="margin-top:22px;display:flex;gap:12px;flex-wrap:wrap"><button class="btn solid" id="signBtn">Accept &amp; sign</button><button class="btn" id="dlPayload">Download payload</button></div>
<p class="status" id="signNote"></p></div>
<div><div class="eyebrow">What D-One receives</div><pre class="payload" id="payload"></pre><p class="small muted" id="endpointNote"></p></div></div></div></section>

<footer><div class="wrap"><img src="__LOGO__" alt="D-One"><p>This proposal was prepared by D-One. For questions, contact darren@d-one.co.za · www.d-one.co.za</p>
<p>Prices are estimates and subject to detailed design and final scope.</p><p id="fMeta" class="small" style="margin-top:10px"></p></div></footer>

<div class="dock" id="dock"><div class="wrap"><div><div class="eyebrow" style="margin:0">Your configuration</div><div class="cfg" id="dockCfg"></div></div><div class="amt" id="dockAmt"></div><a class="btn solid" href="#investment">Review</a></div></div>

<div class="lb" id="lb" role="dialog" aria-modal="true" aria-label="Floor plan viewer"><div class="lbbar"><div class="t" id="lbT"></div>
<button class="btn" id="lbPrev" aria-label="Previous floor">‹ Floor</button><button class="btn" id="lbNext" aria-label="Next floor">Floor ›</button>
<button class="btn" id="zOut" aria-label="Zoom out">−</button><button class="btn" id="zIn" aria-label="Zoom in">+</button><button class="btn" id="zFit">Fit</button><button class="btn solid" id="lbClose">Close ✕</button></div>
<div class="lbstage" id="lbStage"><div class="lbin" id="lbIn"><img id="lbImg" alt="Floor plan, zoomable"><div class="hb" id="lbHb"></div></div></div>
<div class="lbrooms" id="lbRooms"></div></div>

<script>
"use strict";
const D=__DATA__;
const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];
const T=["Entry","Mid","Premium"];
const R=n=>"R "+Math.round(n).toLocaleString("en-ZA").replace(/[\u00a0,]/g," ");
const esc=s=>String(s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const SYS=D.systems.map(s=>s.name);
const state={sel:Object.fromEntries(SYS.map(s=>[s,"Mid"])),addons:{},sla:"none",floor:0,room:null};
try{const h=new URLSearchParams(location.hash.slice(1));if(h.get("cfg")){Object.assign(state.sel,JSON.parse(atob(h.get("cfg"))))}}catch(e){}
if(D.sandbox)$("#sbx").hidden=false;
// ---------- totals
function sysTotal(s,t){let e=0,l=0,up=0;for(const x of D.lines)if(x.s===s&&x.t===t){e+=x.e;l+=x.lab;if(x.up)up++}return{e,l,up}}
function totals(sel){let e=0,l=0,up=0;for(const s of SYS){const t=sel[s];if(t==="none")continue;const v=sysTotal(s,t);e+=v.e;l+=v.l;up+=v.up}
 const design=e*D.rb.design_fee_percent/100;let add=0;for(const a of D.addons)if(state.addons[a.id])add+=a.sell_ex_vat;
 const ex=e+l+design+add,vat=ex*D.rb.vat_percent/100;return{e,l,design,add,ex,vat,inc:ex+vat,up}}
function allTier(t){return Object.fromEntries(SYS.map(s=>[s,t]))}
// ---------- hero
$("#hClient").textContent=D.client;$("#hProject").textContent=D.address||D.project;
const nRooms=D.floors.reduce((a,f)=>a+f.rooms.length,0);
$("#hStats").innerHTML=[[D.floors.length,"Floors"],[nRooms,"Rooms"],[D.totals_devices,"Devices placed"],[SYS.length,"Systems"]].map(([n,l])=>`<div><b>${n}</b><span>${l}</span></div>`).join("");
$("#fMeta").textContent=`Quote ${D.quote_code} · generated ${D.generated.replace("T"," ")} · draft`;
$("#xr").textContent=D.sla.over_allowance_rate;
// ---------- tier cards
function highlights(t){return SYS.map(s=>{const v=sysTotal(s,t);return`<li><span>${esc(s)}</span><span>${v.up?"price on request":R(v.e+v.l)}</span></li>`}).join("")}
function renderCards(){const cur=SYS.every(s=>state.sel[s]===state.sel[SYS[0]])?state.sel[SYS[0]]:null;
 $("#tierCards").innerHTML=T.map(t=>{const v=totals(allTier(t));return`<button class="card ${cur===t?"sel":""}" role="radio" aria-checked="${cur===t}" data-t="${t}"><span class="dot"></span><div class="eyebrow">${t}</div><h3>${{Entry:"Considered essentials",Mid:"Refined, the D-One standard",Premium:"Uncompromising"}[t]}</h3><div class="price">${R(v.ex)}</div><div class="vat">ex VAT · ${R(v.inc)} incl. VAT</div><ul>${highlights(t)}</ul></button>`}).join("");
 $$("#tierCards .card").forEach(c=>c.onclick=()=>{state.sel=allTier(c.dataset.t);update()});
 $("#mixedNote").textContent=cur?"":"Mixed levels selected — your total below reflects each system's level.";}
// ---------- matrix
function renderMatrix(){const m=$("#matrix");$$("#matrix .sysr").forEach(n=>n.remove());
 for(const s of D.systems){const row=document.createElement("div");row.className="mrow sysr";
  let h=`<div class="mname"><b>${esc(s.name)}</b><span class="small">${s.same_all?"Same on every level":"Tap a level"}</span><br><button class="more" data-s="${esc(s.name)}">Compare levels ▾</button></div>`;
  for(const t of T){const v=sysTotal(s.name,t);h+=`<button class="cell ${state.sel[s.name]===t?"sel":""}" data-s="${esc(s.name)}" data-t="${t}" aria-pressed="${state.sel[s.name]===t}"><span class="hide-m eyebrow" style="display:none">${t}</span><div class="p">${R(v.e+v.l)}</div><div class="d">${esc((s.copy[t]||"").split(". ")[0])}</div>${v.up?`<span class="up">${v.up} item(s) priced on request</span>`:""}</button>`}
  h+=`<button class="cell none ${state.sel[s.name]==="none"?"sel":""}" data-s="${esc(s.name)}" data-t="none" aria-pressed="${state.sel[s.name]==="none"}"><div class="p">Not needed</div></button>`;
  h+=`<div class="sysdetail" id="det-${slug(s.name)}">${T.map(t=>`<figure>${s.img&&s.img[t]?`<img loading="lazy" src="${s.img[t]}" alt="${esc(s.name)} ${t}">`:""}<figcaption><b>${t}</b>${esc(s.copy[t]||"")}</figcaption></figure>`).join("")}</div>`;
  row.innerHTML=h;m.appendChild(row)}
 $$("#matrix .cell").forEach(c=>c.onclick=()=>{state.sel[c.dataset.s]=c.dataset.t;update()});
 $$("#matrix .more").forEach(b=>b.onclick=()=>{const d=$("#det-"+slug(b.dataset.s));d.classList.toggle("open");b.textContent=d.classList.contains("open")?"Hide ▴":"Compare levels ▾"});
 if(innerWidth<=720)$$("#matrix .cell .eyebrow").forEach(e=>e.style.display="block");}
function slug(s){return s.toLowerCase().replace(/[^a-z0-9]+/g,"-")}
// ---------- addons + sla
$("#addons").innerHTML=D.addons.map(a=>`<label class="opt"><input type="checkbox" data-a="${a.id}"><span>${esc(a.label)}<br><span class="small muted">${esc(a.system)}</span></span><span class="r">${R(a.sell_ex_vat)}</span></label>`).join("");
$$("#addons input").forEach(i=>i.onchange=()=>{state.addons[i.dataset.a]=i.checked;update()});
const SL=["Bronze","Silver","Gold"];
$("#sla").innerHTML=`<label class="opt"><input type="radio" name="sla" value="none" checked><span>No care plan<br><span class="small muted">Call-outs billed per visit</span></span><span class="r">—</span></label>`+SL.map(n=>{const s=D.sla[n];return`<label class="opt"><input type="radio" name="sla" value="${n}"><span>${n} · ${esc(s.offer_name)}<br><span class="small muted">${s.visits_per_year} maintenance visits a year (${s.hours_per_visit} h each) · response ${s.respond_hours} business hours · solved within ${s.schedule_or_solve_hours} h</span></span><span class="r">${R(s.monthly)}/mo</span></label>`}).join("");
$$("#sla input").forEach(i=>i.onchange=()=>{state.sla=i.value;update()});
// ---------- plans
function devChips(dev){return Object.entries(dev).filter(([k])=>D.icons[k]).map(([k,n])=>`<span class="chip" title="${esc(D.labels[k])}"><img src="${D.icons[k]}" alt="">${n} ${esc(D.labels[k])}</span>`).join("")}
function renderPlan(){const f=D.floors[state.floor];$("#planImg").src=f.img;$("#planImg").width=f.w;$("#planImg").height=f.h;
 $("#ptabs").innerHTML=D.floors.map((x,i)=>`<button class="ptab ${i===state.floor?"on":""}" role="tab" aria-selected="${i===state.floor}" data-i="${i}">${esc(x.name)} · ${x.n}</button>`).join("");
 $$("#ptabs .ptab").forEach(b=>b.onclick=()=>{state.floor=+b.dataset.i;state.room=null;renderPlan()});
 $("#hots").innerHTML=f.rooms.filter(r=>r.box).map((r,i)=>`<button class="hot ${state.room===r.name?"on":""}" data-r="${esc(r.name)}" style="left:${r.box[0]}%;top:${r.box[1]}%;width:${r.box[2]}%;height:${r.box[3]}%" aria-label="${esc(r.name)}"><span style="${r.box[0]>60?"left:auto;right:0":""}">${esc(r.name)} · ${r.total}</span></button>`).join("");
 $$("#hots .hot").forEach(h=>h.onclick=e=>{e.stopPropagation();openLB(state.floor,h.dataset.r)});
 $("#rlist").innerHTML=`<h4>${esc(f.name)} · ${f.rooms.length} rooms · ${f.n} devices</h4>`+f.rooms.map(r=>`<button class="ritem ${state.room===r.name?"on":""}" data-r="${esc(r.name)}"><b><span>${esc(r.name)}</span><span>${r.total}</span></b><div class="chips">${devChips(r.devices)}</div></button>`).join("");
 $$("#rlist .ritem").forEach(b=>{b.onclick=()=>openLB(state.floor,b.dataset.r);b.onmouseenter=()=>hl(b.dataset.r,true);b.onmouseleave=()=>hl(b.dataset.r,false)});}
function hl(r,on){$$("#hots .hot").forEach(h=>h.classList.toggle("on",on&&h.dataset.r===r))}
$("#plan").onclick=()=>openLB(state.floor,null);$("#plan").onkeydown=e=>{if(e.key==="Enter")openLB(state.floor,null)};
$("#legend").innerHTML=D.categories.map(([c,ks])=>ks.map(k=>`<div class="${D.used.includes(k)?"":"off"}"><img src="${D.icons[k]}" alt="">${esc(D.labels[k])}</div>`).join("")).join("");
$("#printFloors").innerHTML=D.floors.map(f=>`<div class="pfloor"><h3 style="color:#111">${esc(f.name)}</h3><img src="${f.img}" alt="${esc(f.name)} plan"></div>`).join("");
// ---------- lightbox (pan / zoom / pinch / zoom-to-room)
const lb={s:1,x:0,y:0,f:0,pts:new Map()};const stage=$("#lbStage"),inner=$("#lbIn"),lbImg=$("#lbImg");
function apply(){inner.style.transform=`translate(${lb.x}px,${lb.y}px) scale(${lb.s})`}
function fit(){const f=D.floors[lb.f],W=stage.clientWidth,H=stage.clientHeight;lb.s=Math.min(W/f.w,H/f.h);lb.x=(W-f.w*lb.s)/2;lb.y=(H-f.h*lb.s)/2;apply()}
function zoomAt(k,cx,cy){const ns=Math.min(Math.max(lb.s*k,minS()),6);lb.x=cx-(cx-lb.x)*ns/lb.s;lb.y=cy-(cy-lb.y)*ns/lb.s;lb.s=ns;apply()}
function minS(){const f=D.floors[lb.f];return Math.min(stage.clientWidth/f.w,stage.clientHeight/f.h)*.5}
function toRoom(name){const f=D.floors[lb.f],r=f.rooms.find(x=>x.name===name),hb=$("#lbHb");
 $$("#lbRooms button").forEach(b=>b.classList.toggle("on",b.dataset.r===name));
 if(!r||!r.box){hb.style.display="none";fit();return}
 const bx=r.box[0]/100*f.w,by=r.box[1]/100*f.h,bw=r.box[2]/100*f.w,bh=r.box[3]/100*f.h;
 Object.assign(hb.style,{display:"block",left:bx+"px",top:by+"px",width:bw+"px",height:bh+"px"});
 const W=stage.clientWidth,H=stage.clientHeight;lb.s=Math.min(W/(bw*1.6),H/(bh*1.6),4);lb.x=W/2-(bx+bw/2)*lb.s;lb.y=H/2-(by+bh/2)*lb.s;apply();
 $("#lbT").textContent=`${f.name} · ${name}`}
function openLB(fi,room){lb.f=fi;const f=D.floors[fi];lbImg.src=f.img;lbImg.width=f.w;lbImg.height=f.h;$("#lbT").textContent=f.name;
 $("#lbRooms").innerHTML=`<button data-r="">Whole floor</button>`+f.rooms.map(r=>`<button data-r="${esc(r.name)}">${esc(r.name)} (${r.total})</button>`).join("");
 $$("#lbRooms button").forEach(b=>b.onclick=()=>b.dataset.r?toRoom(b.dataset.r):($("#lbHb").style.display="none",fit(),$("#lbT").textContent=f.name));
 $("#lb").classList.add("open");document.body.style.overflow="hidden";requestAnimationFrame(()=>{room?toRoom(room):($("#lbHb").style.display="none",fit())});state.lbOpen=true}
function closeLB(){$("#lb").classList.remove("open");document.body.style.overflow="";state.lbOpen=false}
$("#lbClose").onclick=closeLB;addEventListener("keydown",e=>{if(!state.lbOpen)return;if(e.key==="Escape")closeLB();if(e.key==="+"||e.key==="=")zoomAt(1.25,stage.clientWidth/2,stage.clientHeight/2);if(e.key==="-")zoomAt(.8,stage.clientWidth/2,stage.clientHeight/2)});
$("#zIn").onclick=()=>zoomAt(1.4,stage.clientWidth/2,stage.clientHeight/2);$("#zOut").onclick=()=>zoomAt(1/1.4,stage.clientWidth/2,stage.clientHeight/2);$("#zFit").onclick=fit;
$("#lbPrev").onclick=()=>openLB((lb.f+D.floors.length-1)%D.floors.length,null);$("#lbNext").onclick=()=>openLB((lb.f+1)%D.floors.length,null);
stage.addEventListener("wheel",e=>{e.preventDefault();const r=stage.getBoundingClientRect();zoomAt(Math.exp(-e.deltaY*.0015),e.clientX-r.left,e.clientY-r.top)},{passive:false});
stage.addEventListener("dblclick",e=>{const r=stage.getBoundingClientRect();zoomAt(1.8,e.clientX-r.left,e.clientY-r.top)});
let last=null,pinch=null;
stage.addEventListener("pointerdown",e=>{stage.setPointerCapture(e.pointerId);lb.pts.set(e.pointerId,{x:e.clientX,y:e.clientY});stage.classList.add("drag");if(lb.pts.size===2){const[a,b]=[...lb.pts.values()];pinch=Math.hypot(a.x-b.x,a.y-b.y)}else last={x:e.clientX,y:e.clientY}});
stage.addEventListener("pointermove",e=>{if(!lb.pts.has(e.pointerId))return;lb.pts.set(e.pointerId,{x:e.clientX,y:e.clientY});
 if(lb.pts.size===2&&pinch){const[a,b]=[...lb.pts.values()],d=Math.hypot(a.x-b.x,a.y-b.y),r=stage.getBoundingClientRect();zoomAt(d/pinch,(a.x+b.x)/2-r.left,(a.y+b.y)/2-r.top);pinch=d}
 else if(last){lb.x+=e.clientX-last.x;lb.y+=e.clientY-last.y;last={x:e.clientX,y:e.clientY};apply()}});
const up=e=>{lb.pts.delete(e.pointerId);if(lb.pts.size<2)pinch=null;if(!lb.pts.size){last=null;stage.classList.remove("drag")}else{const p=[...lb.pts.values()][0];last={x:p.x,y:p.y}}};
stage.addEventListener("pointerup",up);stage.addEventListener("pointercancel",up);addEventListener("resize",()=>{if(state.lbOpen)fit()});
// ---------- rooms
function renderRooms(){let h="";const seen=new Set();
 const order=[];for(const f of D.floors){for(const r of f.rooms)order.push([f.name,r.name,r.devices])}
 for(const x of D.lines)if(!order.some(o=>o[0]===x.f&&o[1]===x.r))order.push([x.f,x.r,null]);
 let curF=null;
 for(const [fl,rn,dev] of order){const key=fl+"|"+rn;if(seen.has(key))continue;seen.add(key);
  const ls=D.lines.filter(x=>x.f===fl&&x.r===rn&&state.sel[x.s]!=="none"&&x.t===state.sel[x.s]);
  if(!ls.length&&!dev)continue;
  if(fl!==curF){if(curF!==null)h+=`</div>`;h+=`<div class="floorh">${esc(fl)}</div><div class="rooms">`;curF=fl}
  const tot=ls.reduce((a,x)=>a+x.e+x.lab,0);
  const fi=D.floors.findIndex(f=>f.name===fl),hasBox=fi>=0&&D.floors[fi].rooms.some(r=>r.name===rn&&r.box);
  h+=`<article class="room" id="room-${slug(fl+"-"+rn)}"><header><h3>${esc(rn)}</h3><div class="tot">${R(tot)}</div></header>${dev?`<div class="chips">${devChips(dev)}</div>`:""}
  <table>${ls.map(x=>`<tr><td>${esc(x.l)}${x.q>1?` × ${x.q}${x.u==="pair"?" pairs":""}`:""}<span class="s">${esc(x.s)} · ${state.sel[x.s]} · ${esc(x.d.slice(0,80))}</span></td><td class="r">${x.up?"on request":R(x.e+x.lab)}</td></tr>`).join("")||`<tr><td class="muted">Nothing selected for this room</td><td></td></tr>`}</table>
  ${hasBox?`<button class="btn view" data-f="${fi}" data-r="${esc(rn)}">View on plan ⤢</button>`:""}</article>`}
 if(curF!==null)h+=`</div>`;$("#roomsOut").innerHTML=h;
 $$("#roomsOut .view").forEach(b=>b.onclick=()=>openLB(+b.dataset.f,b.dataset.r));}
// ---------- summary
function renderSummary(){const v=totals(state.sel);let rows="";
 for(const s of SYS){const t=state.sel[s];if(t==="none"){rows+=`<tr><td>${esc(s)}</td><td>Not needed</td><td class="r">—</td><td class="r">—</td><td class="r">—</td></tr>`;continue}
  const x=sysTotal(s,t);rows+=`<tr><td>${esc(s)}</td><td>${t}</td><td class="r">${R(x.e)}</td><td class="r">${R(x.l)}</td><td class="r">${R(x.e+x.l)}</td></tr>`}
 for(const a of D.addons)if(state.addons[a.id])rows+=`<tr><td>${esc(a.label)}</td><td>Extra</td><td class="r"></td><td class="r"></td><td class="r">${R(a.sell_ex_vat)}</td></tr>`;
 rows+=`<tr><td>Design &amp; engineering (${D.rb.design_fee_percent}% of equipment)</td><td></td><td></td><td></td><td class="r">${R(v.design)}</td></tr>`;
 rows+=`<tr class="tot"><td colspan="4">Total excluding VAT</td><td class="r">${R(v.ex)}</td></tr><tr><td colspan="4">VAT (${D.rb.vat_percent}%)</td><td class="r">${R(v.vat)}</td></tr><tr class="grand"><td colspan="4">Total including VAT</td><td class="r">${R(v.inc)}</td></tr>`;
 if(state.sla!=="none"){const s=D.sla[state.sla];rows+=`<tr><td colspan="4">Care plan: ${state.sla} (${esc(s.offer_name)}) — monthly, from handover</td><td class="r">${R(s.monthly)}/mo</td></tr>`}
 $("#sumTable").innerHTML=`<thead><tr><th>System</th><th>Level</th><th class="r">Equipment</th><th class="r">Install &amp; programming</th><th class="r">Total</th></tr></thead><tbody>${rows}</tbody>`;
 const ups=D.unpriced.filter(u=>u.tiers.some(t=>SYS.some(s=>state.sel[s]===t)));
 $("#sumNotes").innerHTML=(v.up?`<div class="flag">${v.up} line(s) in your selection are <b>priced on request</b> (not yet in D-One's price list): ${ups.map(u=>esc(u.items.join("/"))+" ("+esc(u.sku)+")").join(", ")}. They are excluded from the total above.</div>`:"")+
  `<p class="note">${D.assumptions.map(esc).join(" ")}</p>`;
 const cfg=SYS.map(s=>`${s}: ${state.sel[s]==="none"?"—":state.sel[s]}`).join(" · ");$("#dockCfg").textContent=cfg;$("#dockAmt").textContent=R(v.ex)+" ex VAT";return v}
// ---------- save + sign (sandboxed: local only)
function fnv(s){let h=0x811c9dc5;for(let i=0;i<s.length;i++){h^=s.charCodeAt(i);h=Math.imul(h,0x01000193)>>>0}return h.toString(16).padStart(8,"0")}
function payload(){const v=totals(state.sel);const p={quote_code:D.quote_code,project:D.project,config:state.sel,addons:Object.keys(state.addons).filter(k=>state.addons[k]),sla:state.sla,
 totals_ex_vat:Math.round(v.ex),vat:Math.round(v.vat),total_incl_vat:Math.round(v.inc),unpriced_lines:v.up,drawings:D.floors.map(f=>({floor:f.name,devices:f.n})),
 signer:{name:$("#sgName").value.trim(),email:$("#sgEmail").value.trim()},accepted:$("#sgOk").checked,client_time:new Date().toISOString()};
 p.config_hash=fnv(JSON.stringify([p.config,p.addons,p.sla,p.totals_ex_vat]));p.action="sign_and_freeze";return p}
function showPayload(){$("#payload").textContent=JSON.stringify(payload(),null,2)}
$("#endpointNote").textContent=D.sandbox?`Sandbox: on publish this would go to ${D.sign_endpoint}, which records the signature, sets the quote to frozen and links it to the CRM deal. In this test file nothing is sent.`:"";
function download(name,text,type){const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([text],{type}));a.download=name;document.body.appendChild(a);a.click();setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove()},500)}
$("#saveBtn").onclick=()=>{const v=totals(state.sel);const t=`D-One selections - ${D.client} (${D.quote_code})\n`+SYS.map(s=>`${s}: ${state.sel[s]}`).join("\n")+`\nExtras: ${Object.keys(state.addons).filter(k=>state.addons[k]).join(", ")||"none"}\nCare plan: ${state.sla}\nTotal ex VAT: ${R(v.ex)}\nTotal incl VAT: ${R(v.inc)}\n`;
 download(`D-One-selections-${D.quote_code}.txt`,t,"text/plain");$("#saveNote").textContent=D.sandbox?"Saved to this device. Sandbox mode: nothing was sent to D-One.":"Saved."};
$("#dlPayload").onclick=()=>download(`D-One-signoff-${D.quote_code}.json`,JSON.stringify(payload(),null,2),"application/json");
$("#signBtn").onclick=()=>{const p=payload();showPayload();
 if(!p.signer.name||!/^\S+@\S+\.\S+$/.test(p.signer.email)||!p.accepted){$("#signNote").textContent="Please add your name and email, and tick the acceptance box.";return}
 $("#signNote").textContent=D.sandbox?`Sandbox: configuration ${p.config_hash} would be signed and frozen. Nothing was sent.`:"";};
["sgName","sgEmail","sgOk"].forEach(id=>$("#"+id).addEventListener("input",showPayload));
// ---------- nav + dock
const secs=["options","plans","rooms","investment","sign"].map(id=>document.getElementById(id));
addEventListener("scroll",()=>{const y=scrollY+120;let cur="";for(const s of secs)if(s.offsetTop<=y)cur=s.id;$$("nav.top a").forEach(a=>a.classList.toggle("on",a.getAttribute("href")==="#"+cur));
 const o=$("#options").getBoundingClientRect(),inv=$("#investment").getBoundingClientRect();$("#dock").classList.toggle("show",o.top<0&&!(inv.top<innerHeight&&inv.bottom>0))},{passive:true});
function update(){renderCards();renderMatrix();renderRooms();const v=renderSummary();showPayload();try{history.replaceState(null,"","#cfg="+btoa(JSON.stringify(state.sel)))}catch(e){}window.__lastTotals=v}
renderPlan();update();
window.__D1={state,totals,openLB,closeLB,lb};
</script></body></html>"""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("quote"); ap.add_argument("takeoff"); ap.add_argument("pdfs", nargs="+")
    ap.add_argument("--project"); ap.add_argument("--out", default="proposal.html")
    a = ap.parse_args(argv)
    print(build(load_json(a.quote), load_json(a.takeoff), a.pdfs, a.out, load_json(a.project) if a.project else None))


if __name__ == "__main__":
    main()
