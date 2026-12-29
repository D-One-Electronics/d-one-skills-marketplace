#!/usr/bin/env python3
"""D-One floorplan -> proposal pipeline (4 stages).

  python pipeline.py projects/1-sunset/project.json                 # all stages (fresh markup)
  python pipeline.py projects/1-sunset/project.json --from-stage 2  # re-run from the (Preview-)adjusted marked PDFs

Stage 1 floorplan_markup  -> runs/<slug>/<Floor>_marked.pdf  (B&W backdrop, movable /Stamp icons, FULL legend)
   ... human adjusts icons in macOS Preview / Acrobat (move, delete, copy-paste) ...
Stage 2 floorplan_takeoff -> takeoff.json + takeoff.xlsx   (counts + rooms read back from the adjusted PDFs)
Stage 3 quote_builder     -> quote.json + quote.xlsx       (Entry/Mid/Premium, rulebook pricing)
Stage 4 proposal_builder  -> proposal.html                  (self-contained, sandboxed sign-off)
Nothing is published, posted or written to Odoo/D1Brain.
"""
from __future__ import annotations
import argparse, json, shutil, subprocess, tempfile, time
from pathlib import Path
from common import HERE, load_json, save_json, slug
import floorplan_markup, floorplan_takeoff, quote_builder, proposal_builder


def recalc_xlsx(path):
    """Give formula cells cached values (LibreOffice headless) so previews/Quick Look show numbers. Best effort."""
    soffice = shutil.which("soffice")
    if not soffice:
        return False
    with tempfile.TemporaryDirectory() as td:
        try:
            subprocess.run([soffice, "--headless", f"-env:UserInstallation=file://{td}/u", "--calc", "--convert-to",
                            "xlsx:Calc MS Excel 2007 XML", "--outdir", td, str(path)], check=True, capture_output=True, timeout=180)
            shutil.copy(Path(td) / Path(path).name, path)
            return True
        except Exception:
            return False


def file_stem(floor_name):
    return floor_name.replace(" ", "")


def run(project_json, out_dir=None, from_stage=1, recalc=True, log=print):
    pj = load_json(project_json)
    proj_dir = Path(project_json).resolve().parent
    for floor in pj.get("floors", []):
        pdf = Path(floor["pdf"])
        if not pdf.is_absolute():
            floor["pdf"] = str((proj_dir / pdf).resolve())
    out = Path(out_dir or HERE / "runs" / slug(pj["project"]))
    out.mkdir(parents=True, exist_ok=True)
    marked = [out / f"{file_stem(f['name'])}_marked.pdf" for f in pj["floors"]]
    rep = {"project": pj["project"], "out_dir": str(out), "stages": {}}
    t0 = time.time()
    if from_stage <= 1:
        s1 = []
        for f, m in zip(pj["floors"], marked):
            r = floorplan_markup.build(f["pdf"], m, f["name"], pj["project"], f.get("overrides"), pj,
                                       preview_png=(str(m).replace("_marked.pdf", "_preview.png"), 0.5))
            s1.append({k: r[k] for k in ("out_pdf", "floor", "rooms", "floor_stamps", "legend_stamps", "legend_full")})
            log(f"[1] {f['name']}: {r['rooms']} rooms, {r['floor_stamps']} stamps, legend {r['legend_stamps']}/20")
        rep["stages"]["1_markup"] = s1
    if from_stage <= 2:
        t = floorplan_takeoff.run([str(m) for m in marked], pj["project"], out / "takeoff.json", out / "takeoff.xlsx",
                                  [f["name"] for f in pj["floors"]])
        rep["stages"]["2_takeoff"] = {"devices": t["totals"]["devices"], "counts": t["totals"]["counts"],
                                      "unassigned": sum(1 for f in t["floors"] for d in f["devices"] if d["room"] == "Unassigned")}
        log(f"[2] takeoff: {t['totals']['devices']} devices {t['totals']['counts']}")
    t = load_json(out / "takeoff.json")
    if from_stage <= 3:
        q = quote_builder.build(t, load_json(HERE / "rulebook.json"), pj)
        save_json(q, out / "quote.json"); quote_builder.write_xlsx(q, out / "quote.xlsx")
        rep["stages"]["3_quote"] = {tr: round(q["tiers"][tr]["totals"]["subtotal_ex_vat"], 2) for tr in q["tiers"]}
        log(f"[3] quote ex VAT: {rep['stages']['3_quote']}")
    q = load_json(out / "quote.json")
    p = proposal_builder.build(q, t, [str(m) for m in marked], out / "proposal.html", pj, sandbox=True)
    rep["stages"]["4_proposal"] = p
    log(f"[4] proposal: {p['out']} ({p['bytes']/1e6:.2f} MB)")
    if recalc:
        rep["xlsx_recalculated"] = [recalc_xlsx(out / "takeoff.xlsx"), recalc_xlsx(out / "quote.xlsx")]
    rep["seconds"] = round(time.time() - t0, 1)
    save_json(rep, out / "pipeline-report.json")
    return rep


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("project_json"); ap.add_argument("--out"); ap.add_argument("--from-stage", type=int, default=1, choices=[1, 2, 3, 4])
    ap.add_argument("--no-recalc", action="store_true")
    a = ap.parse_args(argv)
    r = run(a.project_json, a.out, a.from_stage, not a.no_recalc)
    print(json.dumps({k: v for k, v in r.items() if k != "stages"}, indent=1))


if __name__ == "__main__":
    main()
