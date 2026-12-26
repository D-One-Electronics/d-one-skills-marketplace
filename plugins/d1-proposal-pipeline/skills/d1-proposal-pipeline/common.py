"""Shared paths, icon library and helpers for the D-One floorplan -> proposal pipeline.

Read-only sources (never written to):
  plugins/floorplan-icons/...   icon PNGs + manifest (D-One icon set)
  plugins/wequote-budget/...    pricelist.csv, price_overrides.json
  optional Odoo snapshot via D1_ODOO_SNAPSHOT (read-only export)
"""
from __future__ import annotations
import io, json, math, os, re, warnings
from pathlib import Path
warnings.filterwarnings("ignore")
import pymupdf as fitz  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
Image.MAX_IMAGE_PIXELS = None

HERE = Path(__file__).resolve().parent
PLUGINS = HERE.parents[2]  # plugins/<this>/skills/<this> -> plugins
ICON_SKILL = PLUGINS / "floorplan-icons/skills/floorplan-icons/Floorplan Icons"
if not ICON_SKILL.exists():
    alt = Path(os.environ.get("DSM_BOX", "")) / "floorplan-icons" / "Floorplan Icons"
    if alt.exists():
        ICON_SKILL = alt
MANIFEST = json.load(open(ICON_SKILL / "manifest.json"))
BRAND_BLUE = (19, 121, 201)          # #1379C9 - D-One icon colour (floorplan-icons skill)
ICON_KEYS = [i["key"] for i in MANIFEST["icons"]]
ICON_LABEL = {i["key"]: i["label"] for i in MANIFEST["icons"]}
SUBJ_PREFIX = "D1:"                  # /Subj tag on floor stamps  -> D1:<KEY>
LEGEND_SUBJ_PREFIX = "D1:LEGEND:"    # /Subj tag on legend stamps -> D1:LEGEND:<KEY>
META_KEY = "D1Meta"                  # custom key in the PDF Info dictionary (JSON string)

# Legend categories (every manifest icon appears exactly once -> FULL legend, always)
CATEGORIES = [
    ("Network & IT", ["wireless_access_point", "network_point", "server_cabinet"]),
    ("Audio & Video", ["ceiling_speaker", "wall_speaker", "amplifier", "tv"]),
    ("Security & Access", ["cctv_dome", "cctv_bullet", "intercom_door_station", "intercom_receiver_panel",
                           "facial_recognition_reader", "exit_button", "motion_sensor", "audible_sounder"]),
    ("Control, Lighting & Shading", ["touch_panel", "light_switch_keypad", "spotlight", "motorised_blind", "motorised_curtain"]),
]
_cat_keys = [k for _, ks in CATEGORIES for k in ks]
assert sorted(_cat_keys) == sorted(ICON_KEYS), "legend categories must cover the full manifest exactly once"
CATEGORY_OF = {k: c for c, ks in CATEGORIES for k in ks}


def load_json(p):
    return json.load(open(p, encoding="utf-8"))


def save_json(obj, p):
    Path(p).parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)


def icon_png(key: str, px: int = 256, backing: bool = True) -> bytes:
    """Brand-blue icon on a white disc with a thin blue ring, so it pops off a faded B&W plan.
    Cached under assets/icons/ (rebuildable)."""
    out = HERE / "assets/icons" / f"{key}_{px}{'_b' if backing else ''}.png"
    if out.exists():
        return out.read_bytes()
    src = Image.open(ICON_SKILL / "png_512" / f"{key}.png").convert("RGBA")
    a = src.split()[3]
    tint = Image.merge("RGBA", [Image.new("L", src.size, c) for c in BRAND_BLUE] + [a])
    S = 512
    canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    if backing:
        d = ImageDraw.Draw(canvas)
        d.ellipse((6, 6, S - 6, S - 6), fill=(255, 255, 255, 245), outline=BRAND_BLUE + (255,), width=14)
        inner = tint.resize((int(S * 0.70), int(S * 0.70)), Image.LANCZOS)
        canvas.alpha_composite(inner, ((S - inner.width) // 2, (S - inner.height) // 2))
    else:
        canvas.alpha_composite(tint.resize((S, S), Image.LANCZOS))
    canvas = canvas.resize((px, px), Image.LANCZOS)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out)
    return out.read_bytes()


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def rect_contains(b, x, y):
    return b[0] <= x <= b[2] and b[1] <= y <= b[3]


def read_meta(doc) -> dict:
    """D1 metadata: Info /D1Meta JSON first, then Keywords fallback."""
    try:
        info = doc.xref_get_key(-1, "Info")
        if info[0] == "xref":
            ix = int(info[1].split()[0])
            t, v = doc.xref_get_key(ix, META_KEY)
            if t == "string" and v:
                return json.loads(v)
    except Exception:
        pass
    kw = (doc.metadata or {}).get("keywords") or ""
    m = re.search(r"D1META=(\{.*\})", kw)
    if m:
        try:
            return json.loads(m.group(1))
        except Exception:
            pass
    return read_page_meta(doc)


PAGE_META_TAG = "D1PM"


def page_meta_subset(meta: dict) -> dict:
    keep = ("schema", "project", "floor", "drawing_bbox", "d1_legend_bbox", "icon_pt")
    m = {k: meta[k] for k in keep if k in meta}
    m["rooms"] = [{"name": r["name"], "type": r.get("type"), "box": r.get("box"), "label_bbox": r.get("label_bbox")} for r in meta.get("rooms", [])]
    m["source"] = "page-content"
    return m


def write_page_meta(page, rect, meta: dict):
    """Third copy of the metadata, as invisible text in the page content stream (inside the legend panel).
    macOS Preview rewrites annotations and can drop custom Info keys, but keeps page content - so rooms survive."""
    import base64, zlib
    blob = base64.b64encode(zlib.compress(json.dumps(page_meta_subset(meta), separators=(",", ":")).encode(), 9)).decode()
    tw = fitz.TextWriter(page.rect)
    x0, y0, x1, y1 = rect; fs = 0.6; per = int((x1 - x0 - 4) / (fs * 0.62))
    chunks = [blob[i:i + per] for i in range(0, len(blob), per)]
    for i, c in enumerate(chunks):
        tw.append((x0 + 2, y1 - 2 - (len(chunks) - i) * fs * 1.6), f"{PAGE_META_TAG}{i:02d}:{c}", fontsize=fs, font=fitz.Font("cour"))
    tw.write_text(page, render_mode=3)
    return len(chunks)


def read_page_meta(doc) -> dict:
    import base64, zlib
    try:
        txt = doc[0].get_text("text")
        parts = sorted(re.findall(PAGE_META_TAG + r"(\d{2}):([A-Za-z0-9+/=]+)", txt))
        if parts:
            return json.loads(zlib.decompress(base64.b64decode("".join(p for _, p in parts))))
    except Exception:
        pass
    return {}


def write_meta(doc, meta: dict):
    s = json.dumps(meta, separators=(",", ":"))
    md = doc.metadata or {}
    md.update({"keywords": "D1META=" + s, "creator": "D-One floorplan_markup.py", "producer": "D-One pipeline (PyMuPDF)"})
    doc.set_metadata(md)
    info = doc.xref_get_key(-1, "Info")
    if info[0] == "xref":
        ix = int(info[1].split()[0])
        doc.xref_set_key(ix, META_KEY, fitz.get_pdf_str(s))
