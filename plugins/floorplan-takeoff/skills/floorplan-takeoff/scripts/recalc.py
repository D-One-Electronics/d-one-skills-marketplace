#!/usr/bin/env python3
"""Box stand-in for the xlsx skill's recalc.py (not shipped in Darren's repo).
Recalculates every formula with headless LibreOffice, then scans cached values for
Excel errors. Usage: recalc.py file.xlsx [timeout_s]. Exit 1 if any error cell."""
import subprocess, sys, tempfile, shutil, os
from pathlib import Path
from openpyxl import load_workbook
src = Path(sys.argv[1]).resolve(); timeout = int(sys.argv[2]) if len(sys.argv) > 2 else 60
with tempfile.TemporaryDirectory() as td:
    prof = f"-env:UserInstallation=file://{td}/lo"
    r = subprocess.run(["soffice", prof, "--headless", "--calc", "--convert-to", "xlsx:Calc MS Excel 2007 XML", "--outdir", td, str(src)],
                       capture_output=True, text=True, timeout=timeout)
    out = Path(td) / src.name
    if not out.exists(): sys.exit(f"LibreOffice recalc failed: {r.stderr.strip()[:300]}")
    wb = load_workbook(out, data_only=True)
    errs = [(ws.title, c.coordinate, c.value) for ws in wb for row in ws.iter_rows() for c in row
            if isinstance(c.value, str) and c.value.startswith("#") and c.value.rstrip("!?/0").upper() in
            {"#REF", "#DIV", "#VALUE", "#NAME", "#N/A", "#NUM", "#NULL"} or (isinstance(c.value, str) and c.value in
            {"#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!", "#NULL!"})]
    nform = sum(1 for ws in load_workbook(src) for row in ws.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("="))
    print(f"{src.name}: {nform} formulas, {len(errs)} errors")
    for e in errs[:30]: print("  ", *e)
    sys.exit(1 if errs else 0)
