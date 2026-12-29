#!/usr/bin/env python3
"""Step 3-4: counts JSON -> branded quantities workbook (one sheet per floor + Summary, SUM formulas).
Input JSON: {"project": "X", "floors": [{"floor": "Ground Floor", "rooms": {"Lounge": {"Ceiling Speaker": 4}}}]}
(annot_count.py output can be listed directly under "floors"). Applies the amplifier ratio:
per floor, amplifiers = max(shown, ceil(speakers/2)) added to --rack-room (default "Rack / Technical").
Usage: build_takeoff_xlsx.py counts.json out.xlsx [--no-amp-rule] [--rack-room NAME]"""
import json, math, sys, argparse
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter as L
ap = argparse.ArgumentParser(); ap.add_argument("counts"); ap.add_argument("out"); ap.add_argument("--no-amp-rule", action="store_true"); ap.add_argument("--rack-room", default="Rack / Technical")
a = ap.parse_args(); d = json.load(open(a.counts)); floors = d["floors"]
SPK = lambda k: "speaker" in k.lower() and "sub" not in k.lower()
AMP = lambda k: "amplifier" in k.lower()
notes = []
for f in floors:
    if a.no_amp_rule: break
    sp = sum(n for r in f["rooms"].values() for k, n in r.items() if SPK(k)); shown = sum(n for r in f["rooms"].values() for k, n in r.items() if AMP(k))
    need = math.ceil(sp / 2)
    if need > shown:
        f["rooms"].setdefault(a.rack_room, {}); key = next((k for r in f["rooms"].values() for k in r if AMP(k)), "Amplifier")
        f["rooms"][a.rack_room][key] = f["rooms"][a.rack_room].get(key, 0) + (need - shown)
        notes.append(f"{f['floor']}: {sp} speakers -> {need} amplifiers (added {need - shown} to {a.rack_room})")
types = sorted({k for f in floors for r in f["rooms"].values() for k in r})
B = PatternFill("solid", start_color="1379C9"); ALT = PatternFill("solid", start_color="D6E8F7"); TOT = PatternFill("solid", start_color="E8E8E8")
HF = Font(name="Arial", bold=True, color="FFFFFF"); BF = Font(name="Arial"); TF = Font(name="Arial", bold=True)
wb = Workbook(); wb.remove(wb.active); tot_rows = {}
def header(ws, title):
    ws.cell(1, 1, title).font = Font(name="Arial", bold=True, size=13)
    ws.cell(2, 1, "Room").font = HF; ws.cell(2, 1).fill = B
    for j, t in enumerate(types, 2):
        c = ws.cell(2, j, t); c.font = HF; c.fill = B; c.alignment = Alignment(horizontal="center", wrap_text=True); ws.column_dimensions[L(j)].width = 13
    ws.column_dimensions["A"].width = 22; ws.freeze_panes = "B3"
for f in floors:
    ws = wb.create_sheet(f["floor"][:31]); header(ws, f"{d.get('project','Project')} — {f['floor']}"); r = 3
    for i, (room, cnt) in enumerate(f["rooms"].items()):
        ws.cell(r, 1, room).font = BF
        for j, t in enumerate(types, 2):
            c = ws.cell(r, j, cnt.get(t, 0)); c.font = BF; c.alignment = Alignment(horizontal="center")
        if i % 2 == 0:
            for j in range(1, len(types) + 2): ws.cell(r, j).fill = ALT
        r += 1
    ws.cell(r, 1, "Total").font = TF
    for j in range(1, len(types) + 2):
        if j > 1: ws.cell(r, j, f"=SUM({L(j)}3:{L(j)}{r-1})" if r > 3 else 0).font = TF
        ws.cell(r, j).fill = TOT; ws.cell(r, j).alignment = Alignment(horizontal="center")
    tot_rows[ws.title] = r
ws = wb.create_sheet("Summary", 0); header(ws, f"{d.get('project','Project')} — Summary"); r = 3
for name, tr in tot_rows.items():
    ws.cell(r, 1, name).font = BF
    for j in range(2, len(types) + 2): ws.cell(r, j, f"='{name}'!{L(j)}{tr}").alignment = Alignment(horizontal="center")
    r += 1
ws.cell(r, 1, "Grand total").font = TF
for j in range(1, len(types) + 2):
    if j > 1: ws.cell(r, j, f"=SUM({L(j)}3:{L(j)}{r-1})").font = TF
    ws.cell(r, j).fill = TOT
wb.save(a.out); print(f"Saved {a.out}: {len(floors)} floor sheet(s), {len(types)} component types"); [print("RULE:", n) for n in notes]
