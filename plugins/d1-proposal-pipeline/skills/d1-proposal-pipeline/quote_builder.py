#!/usr/bin/env python3
"""Stage 3 - quote_builder: takeoff.json + rulebook.json -> quote.json + quote.xlsx (Entry / Mid / Premium, room-grouped).

Pricing (one rulebook, no invented numbers):
  equipment sell = cost / margin_divisor (cost: Odoo snapshot standard_price -> wequote pricelist.csv cost);
  wequote price_overrides.json pins are sell prices; Odoo list price only when no cost exists (flagged);
  anything else is UNPRICED: listed, excluded from totals.
  labour = install-hours-standard.csv hours (cabling / install / programming) x labour_rate;
  Savant host programming = rulebook savant_pro_hours; design fee = design_fee_percent of equipment sell; VAT shown separately.
"""
from __future__ import annotations
import argparse, csv, datetime, json, math
from collections import Counter, defaultdict
from pathlib import Path
from common import HERE, ICON_LABEL, load_json, save_json

TIERS = ("Entry", "Mid", "Premium")
SYSTEM_HANDOVER = {"CCTV": "H1", "Access & Intercom": "H2", "Network & Wi-Fi": "H3", "Audio": "H4", "Lighting Control": "H6", "System Integration": "H7"}
POE = {"wireless_access_point", "cctv_dome", "cctv_bullet", "intercom_door_station", "intercom_receiver_panel", "facial_recognition_reader", "touch_panel", "motion_sensor"}
NON_POE = {"tv", "network_point", "amplifier"}


def _resolve_price_path(p):
    if not p:
        return None
    path = Path(p)
    if not path.is_absolute():
        path = (HERE / path).resolve()
    return path if path.exists() else None


class Prices:
    def __init__(self, rb):
        import os
        ps = rb["price_sources"]
        snap = _resolve_price_path(os.environ.get("D1_ODOO_SNAPSHOT") or ps.get("odoo_snapshot"))
        self.odoo = {}
        if snap:
            self.odoo = {(p.get("default_code") or "").strip().upper(): p for p in load_json(snap)}
        pl_path = _resolve_price_path(ps.get("pricelist_csv"))
        ov_path = _resolve_price_path(ps.get("price_overrides"))
        self.pl = {r["sku"].strip().upper(): r for r in csv.DictReader(open(pl_path, newline="", encoding="utf-8"))} if pl_path else {}
        self.ov = {k.upper(): v for k, v in load_json(ov_path).items() if not str(k).startswith("_")} if ov_path else {}
        self.div = rb["margin_divisor"]
        self.used = {}

    def get(self, sku):
        s = sku.strip().upper()
        o = self.odoo.get(s); p = self.pl.get(s)
        name = (o or {}).get("name") or (p or {}).get("description", "").strip('"') or None
        r = None
        if s in self.ov:
            r = dict(sku=sku, name=name or sku, cost=None, sell=float(self.ov[s]), source="price_overrides.json pin (sell)")
        elif o and float(o.get("standard_price") or 0) > 0:
            c = float(o["standard_price"]); r = dict(sku=sku, name=name, cost=c, sell=c / self.div, source="Odoo snapshot cost / %.2f" % self.div, odoo_list=float(o.get("list_price") or 0))
        elif p and float(p.get("cost") or 0) > 0:
            c = float(p["cost"]); r = dict(sku=sku, name=name, cost=c, sell=c / self.div, source="wequote pricelist.csv cost / %.2f" % self.div)
        elif o and float(o.get("list_price") or 0) > 0:
            r = dict(sku=sku, name=name, cost=None, sell=float(o["list_price"]), source="Odoo list price (no cost on record) - FLAG")
        else:
            r = dict(sku=sku, name=name or sku, cost=None, sell=None, source="UNPRICED - not in Odoo snapshot / pricelist / overrides")
        self.used[sku] = r
        return r


ITEM_LABEL = {"router": "Gateway / router", "core_switch": "Core network switch", "poe_switch": "PoE network switch", "uplinks": "Switch uplink cables",
              "patch_panel": "Patch panel", "ups": "UPS (battery backup)", "cabcon": "Rack cabling & consumables", "recorder": "Camera recorder & storage",
              "access_hub": "Door access hub", "lighting_processor": "Lighting processor", "keypad_controller": "Keypad interface",
              "control_host": "Control system host & programming",
              **{f"handover_H{i}": "Handover & training" for i in range(1, 10)}}


def load_hours(rb):
    return {r["id"]: r for r in csv.DictReader(open(HERE / rb["install_hours_csv"], newline="", encoding="utf-8"))}


def build(takeoff, rb, project=None, sku_map=None):
    project = project or {}
    sm = sku_map or load_json(HERE / "sku_map.json")
    H = load_hours(rb); P = Prices(rb); rate = rb["labour_rate"]
    outdoor_types = set(sm["outdoor_room_types"])
    rack_room = project.get("rack_room") or "Central rack"
    # flatten takeoff rooms
    rooms = []   # (floor, room, type, Counter)
    for f in takeoff["floors"]:
        for r in f["rooms"]:
            rooms.append((f["floor"], r["name"], r.get("type"), Counter(r["devices"])))
    tot = Counter(); [tot.update(c) for *_, c in rooms]
    rack_floor = next((fl for fl, rn, *_ in rooms if rn.upper() == rack_room.upper()), takeoff["floors"][0]["floor"])
    audio_zones = [(fl, rn) for fl, rn, ty, c in rooms if c.get("ceiling_speaker", 0) + c.get("wall_speaker", 0) > 0]
    flags, assumptions = [], []

    def hrs(row_id, qty, prog_override=None):
        if not row_id:
            return {"cabling": 0, "install": 0, "programming": 0}, []
        r = H[row_id]
        prog = float(r["programming_hours"]) if prog_override is None else prog_override
        return ({"cabling": float(r["cabling_hours"]) * qty, "install": float(r["install_hours"]) * qty, "programming": prog * qty},
                [f"{row_id} ({r['status'].split(' ')[0]})"])

    def add(lines, tier, floor, room, system, item, skus, qty, hours_row=None, cab_row=None, cab_qty=None, note=None, prog_override=None, unit="ea"):
        """One device/infra line. skus priced per unit; labour from the hours rows."""
        eq, srcs, names, unpriced = 0.0, [], [], []
        for s in skus:
            pr = P.get(s)
            names.append(pr["name"] or s); srcs.append(pr["source"])
            if pr["sell"] is None:
                unpriced.append(s)
            else:
                eq += pr["sell"]
        h, rows = hrs(hours_row, qty, prog_override)
        if cab_row:
            ch, cr = hrs(cab_row, cab_qty if cab_qty is not None else qty)
            for k in h:
                h[k] += ch[k]
            rows += cr
        lab = (h["cabling"] + h["install"] + h["programming"]) * rate
        ln = {"tier": tier, "floor": floor, "room": room, "system": system, "item": item, "label": ICON_LABEL.get(item) or ITEM_LABEL.get(item) or item.replace("_", " ").capitalize(),
              "skus": skus, "description": " + ".join(names) if names else "(labour / point only)", "qty": qty, "unit": unit,
              "unit_sell": round(eq, 2) if skus else 0.0, "equipment_sell": round(eq * qty, 2), "hours": {k: round(v, 2) for k, v in h.items()},
              "hours_rows": rows, "labour_sell": round(lab, 2), "price_sources": sorted(set(srcs)), "unpriced_skus": unpriced, "note": note}
        lines.append(ln)
        return ln

    tiers = {}
    for tier in TIERS:
        lines = []
        # -------- room devices
        for floor, room, rtype, c in rooms:
            for item, n in sorted(c.items()):
                if item in ("amplifier", "unidentified") or n <= 0:
                    continue
                d = sm["devices"].get(item)
                if d is None:
                    continue
                skus = d["tiers"].get(tier)
                if skus is None:   # e.g. touch panels at Entry
                    continue
                if rtype in outdoor_types and d.get("outdoor_tiers"):
                    skus = d["outdoor_tiers"][tier]; hrow = d.get("hours_outdoor", d.get("hours"))
                else:
                    hrow = d.get("hours")
                if d.get("per") == "pair":
                    pairs = math.ceil(n / 2)
                    ln = add(lines, tier, floor, room, d["system"], item, skus, pairs, None, d.get("cabling"), n, unit="pair")
                    h1, r1 = hrs(hrow, n)          # install hours are per speaker
                    for k in h1:
                        ln["hours"][k] = round(ln["hours"][k] + h1[k], 2)
                    ln["hours_rows"] = r1 + ln["hours_rows"]
                    ln["labour_sell"] = round(sum(ln["hours"].values()) * rate, 2)
                    ln["note"] = f"{n} speakers = {pairs} pair(s)" + (" (odd count rounded up to a pair)" if n % 2 else "")
                else:
                    add(lines, tier, floor, room, d["system"], item, skus, n, hrow, d.get("cabling"), note=d.get("note"))
        # -------- amplifiers: one per audio zone (wequote), never fewer than drawn
        n_amp = max(tot.get("amplifier", 0), len(audio_zones))
        if n_amp:
            d = sm["devices"]["amplifier"]
            add(lines, tier, rack_floor, rack_room, "Audio", "amplifier", d["tiers"][tier], n_amp, d["hours"],
                note=f"{len(audio_zones)} audio zones -> {n_amp} amps in the rack (drawn: {tot.get('amplifier', 0)})")
        # -------- infrastructure
        inf = sm["infrastructure"]
        poe = sum(tot.get(k, 0) for k in POE); nonpoe = sum(tot.get(k, 0) for k in NON_POE) + n_amp
        if poe + nonpoe:
            nc = inf["network_core"]["tiers"][tier]
            poe_sw = math.ceil(poe * 1.5 / 48) if poe else 0
            core = max(1, math.ceil((((poe + nonpoe) * 1.5) - poe_sw * 48) / 24))
            add(lines, tier, rack_floor, rack_room, "Network & Wi-Fi", "router", [nc["router"]], 1, "N4")
            add(lines, tier, rack_floor, rack_room, "Network & Wi-Fi", "core_switch", [nc["core_switch"]], core, "N3", note=f"{poe + nonpoe} network devices x1.5 headroom")
            if poe_sw:
                add(lines, tier, rack_floor, rack_room, "Network & Wi-Fi", "poe_switch", [nc["poe_switch"]], poe_sw, "N3", note=f"{poe} PoE devices x1.5 / 48 ports")
            add(lines, tier, rack_floor, rack_room, "Network & Wi-Fi", "uplinks", ["UACC-DAC-0.5M"], core + poe_sw, None)
            n_pts = sum(tot.get(k, 0) for k in POE | {"tv", "network_point"})
            add(lines, tier, rack_floor, rack_room, "Network & Wi-Fi", "patch_panel", ["LB-PP246"], max(1, math.ceil(n_pts / 24)), "N6")
            add(lines, tier, rack_floor, rack_room, "Network & Wi-Fi", "ups", ["UPS-2U"], 1, "N7")
            add(lines, tier, rack_floor, rack_room, "Network & Wi-Fi", "cabcon", ["NET-CABCON-ALLOWANCE"], 1, None)
        cams = tot.get("cctv_dome", 0) + tot.get("cctv_bullet", 0)
        if cams:
            add(lines, tier, rack_floor, rack_room, "CCTV", "recorder", inf["cctv_recorder"]["tiers"][tier], 1, "S5", note=f"{cams} cameras")
        if tot.get("intercom_door_station", 0) and inf["access_hub"]["tiers"][tier]:
            add(lines, tier, rack_floor, rack_room, "Access & Intercom", "access_hub", inf["access_hub"]["tiers"][tier], 1, "S10")
        kp = tot.get("light_switch_keypad", 0)
        if kp:
            add(lines, tier, rack_floor, rack_room, "Lighting Control", "lighting_processor", inf["lighting_processor"]["tiers"][tier], 1, "C3",
                note="Lighting loads / dimming & DALI modules are not on this drawing - excluded until the circuit schedule is in")
            if tier == "Mid":
                add(lines, tier, rack_floor, rack_room, "Lighting Control", "keypad_controller", [inf["lighting_processor"]["mid_keypad_controller"]], math.ceil(kp / 10), None, note="Savant SKL: 10 keypads per controller")
        hosts = int(project.get("savant_hosts", 1))
        if hosts:
            hn = ("Savant S12 host: C5 hours assumed (rulebook C5 covers Savant Pro; other hosts OPEN Q4)" if tier == "Entry"
                  else f"Savant Pro host: {rb['savant_pro_hours']} h programming (rulebook)")
            add(lines, tier, rack_floor, rack_room, "System Integration", "control_host", inf["control_host"]["tiers"][tier], hosts, "C5",
                prog_override=float(rb["savant_pro_hours"]), note=hn)
        present = {l["system"] for l in lines}
        for sysname, hid in SYSTEM_HANDOVER.items():
            if sysname in present:
                add(lines, tier, rack_floor, "Handover", sysname, f"handover_{hid}", [], 1, hid, note="Handover / training (PROPOSED row)")
        for i, l in enumerate(lines, 1):
            l["id"] = f"{tier[0]}{i:03d}"
        tiers[tier] = {"lines": lines, "totals": totals(lines, rb)}
    # -------- add-ons and SLA
    addons = []
    for a in sm["addons"]:
        if "sku" in a:
            pr = P.get(a["sku"])
            hrs_ = a.get("install_h", 0) + a.get("programming_h", 0)
            sell = (pr["sell"] or 0) + hrs_ * rate
            addons.append({"id": a["id"], "label": a["label"], "system": a["system"], "sell_ex_vat": round(sell, 2),
                           "source": f"{a['sku']}: {pr['source']} + {hrs_} h labour"})
        else:
            addons.append({"id": a["id"], "label": a["label"], "system": a["system"], "sell_ex_vat": a["sell_ex_vat"], "source": a["src"]})
    unpriced = sorted({s for t in tiers.values() for l in t["lines"] for s in l["unpriced_skus"]})
    unpriced_detail = [{"sku": s, "tiers": [t for t in TIERS if any(s in l["unpriced_skus"] for l in tiers[t]["lines"])],
                        "items": sorted({l["label"] for t in tiers.values() for l in t["lines"] if s in l["unpriced_skus"]}),
                        "qty_per_tier": {t: sum(l["qty"] for l in tiers[t]["lines"] if s in l["unpriced_skus"]) for t in TIERS}} for s in unpriced]
    no_hours = sorted({ICON_LABEL.get(k, k) for k in tot if k in sm["devices"] and sm["devices"][k].get("hours") is None and not sm["devices"][k].get("cabling")})
    if no_hours:
        flags.append("No approved install-hours row (labour NOT priced): " + ", ".join(no_hours))
    if tot.get("unidentified"):
        flags.append(f"{tot['unidentified']} stamp(s) could not be identified in the takeoff - excluded; check the PDF")
    assumptions += [
        "Sell = cost / %.2f (40%% GP). Labour R%s/h with no markup. D1Brain is the upcoming line-item pricing source." % (rb["margin_divisor"], rate),
        "Labour = approved install-hours-standard.csv hours x R%s/h (cabling points P1/P2/P3 priced as labour hours; cable materials not separately priced)." % rate,
        "Design fee %s%% of equipment sell ex VAT (Darren, 26 Dec 2026). Labour sold at R%s/h with no markup." % (rb["design_fee_percent"], rate),
        "TVs, lighting loads/dimming modules, blinds fabric and builder's work are excluded unless shown.",
        "Speaker cabling: one P3 speaker point per speaker; ceiling speakers priced in pairs.",
    ]
    q = {"schema": "d1.quote/v1", "project": takeoff["project"], "client": project.get("client", takeoff["project"]),
         "quote_code": project.get("quote_code", "Q-DRAFT"), "generated": datetime.datetime.now().isoformat(timespec="seconds"),
         "status": "draft", "currency": "ZAR", "ex_vat": True,
         "rulebook": {k: rb[k] for k in ("margin_divisor", "labour_rate", "design_fee_percent", "design_fee_basis", "savant_pro_hours", "extra_hour_rate", "vat_percent")},
         "sla": rb["sla"], "tiers": tiers, "addons": addons, "unpriced": unpriced_detail, "flags": flags, "assumptions": assumptions,
         "takeoff_counts": dict(tot), "audio_zones": [r for _, r in audio_zones], "systems": sm["systems"],
         "price_book": {s: {k: v for k, v in p.items()} for s, p in P.used.items()}}
    return q


def totals(lines, rb):
    eq = sum(l["equipment_sell"] for l in lines)
    hrs = Counter()
    for l in lines:
        hrs.update(l["hours"])
    lab = sum(l["labour_sell"] for l in lines)
    design = eq * rb["design_fee_percent"] / 100.0
    sub = eq + lab + design
    vat = sub * rb["vat_percent"] / 100.0
    by_sys = defaultdict(lambda: {"equipment": 0.0, "labour": 0.0})
    by_room = defaultdict(lambda: {"equipment": 0.0, "labour": 0.0})
    for l in lines:
        by_sys[l["system"]]["equipment"] += l["equipment_sell"]; by_sys[l["system"]]["labour"] += l["labour_sell"]
        k = f"{l['floor']} / {l['room']}"
        by_room[k]["equipment"] += l["equipment_sell"]; by_room[k]["labour"] += l["labour_sell"]
    r2 = lambda d: {k: {kk: round(vv, 2) for kk, vv in v.items()} for k, v in d.items()}
    return {"equipment_sell": round(eq, 2), "hours": {k: round(v, 2) for k, v in hrs.items()}, "hours_total": round(sum(hrs.values()), 2),
            "labour_sell": round(lab, 2), "design_fee": round(design, 2), "subtotal_ex_vat": round(sub, 2), "vat": round(vat, 2),
            "total_incl_vat": round(sub + vat, 2), "by_system": r2(by_sys), "by_room": r2(by_room),
            "unpriced_lines": sum(1 for l in lines if l["unpriced_skus"])}


def write_xlsx(q, path):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter as L
    dark = PatternFill("solid", fgColor="17140F"); gold = PatternFill("solid", fgColor="B8944A"); cream = PatternFill("solid", fgColor="F3EDE2")
    room_f = PatternFill("solid", fgColor="EAE2D4"); red = PatternFill("solid", fgColor="F6D5CF")
    hf = Font(name="Arial", bold=True, color="F8F3EB"); bf = Font(name="Arial", bold=True); nf = Font(name="Arial")
    money = '"R" #,##0'; rate = q["rulebook"]["labour_rate"]
    wb = Workbook(); ws0 = wb.active; ws0.title = "Summary"
    tier_tot_refs = {}
    for tier in TIERS:
        ws = wb.create_sheet(tier)
        ws["A1"] = f"{q['project']} - {tier} - {q['quote_code']} (draft, ex VAT)"; ws["A1"].font = Font(name="Arial", bold=True, size=13)
        ws["A2"] = f"Labour rate R{rate}/h · sell = cost / {q['rulebook']['margin_divisor']} · design fee {q['rulebook']['design_fee_percent']}% of equipment"
        hdr = ["Floor / Room", "System", "Item", "SKU(s)", "Description", "Qty", "Unit", "Unit sell", "Equipment", "Cabling h", "Install h", "Prog h",
               "Labour", "Line total", "Hours rows", "Price source", "Notes"]
        ws.append([]); ws.append(hdr)
        for c in ws[4]:
            c.fill, c.font, c.alignment = dark, hf, Alignment(wrap_text=True, vertical="center")
        r = 5; sub_rows = []
        groups = defaultdict(list)
        for l in q["tiers"][tier]["lines"]:
            groups[f"{l['floor']} / {l['room']}"].append(l)
        for g, ls in groups.items():
            ws.cell(r, 1, g).font = bf
            for c in range(1, len(hdr) + 1):
                ws.cell(r, c).fill = room_f
            first = r + 1; r += 1
            for l in ls:
                ws.cell(r, 1, ""); ws.cell(r, 2, l["system"]); ws.cell(r, 3, l["label"]); ws.cell(r, 4, ", ".join(l["skus"]))
                ws.cell(r, 5, l["description"][:120]); ws.cell(r, 6, l["qty"]); ws.cell(r, 7, l["unit"])
                ws.cell(r, 8, l["unit_sell"]).number_format = money
                ws.cell(r, 9, f"=F{r}*H{r}").number_format = money
                ws.cell(r, 10, l["hours"]["cabling"]); ws.cell(r, 11, l["hours"]["install"]); ws.cell(r, 12, l["hours"]["programming"])
                ws.cell(r, 13, f"=(J{r}+K{r}+L{r})*{rate}").number_format = money
                ws.cell(r, 14, f"=I{r}+M{r}").number_format = money
                ws.cell(r, 15, ", ".join(l["hours_rows"])); ws.cell(r, 16, "; ".join(l["price_sources"]))
                note = (l.get("note") or "")
                if l["unpriced_skus"]:
                    note = ("UNPRICED: " + ", ".join(l["unpriced_skus"]) + " (excluded). " + note).strip()
                    for c in range(1, len(hdr) + 1):
                        ws.cell(r, c).fill = red
                ws.cell(r, 17, note)
                r += 1
            ws.cell(r, 5, f"Subtotal - {g}").font = bf
            for col in (9, 10, 11, 12, 13, 14):
                c = ws.cell(r, col, f"=SUM({L(col)}{first}:{L(col)}{r - 1})"); c.font = bf
                if col in (9, 13, 14):
                    c.number_format = money
            sub_rows.append(r); r += 2
        def sumsub(col):
            return "=" + "+".join(f"{L(col)}{x}" for x in sub_rows)
        tr = r
        rows = [("Equipment (sell)", sumsub(9)), ("Labour hours (cabling + install + programming)", f"={L(10)}{tr+7}+{L(11)}{tr+7}+{L(12)}{tr+7}"),
                ("Labour", sumsub(13)), (f"Design fee ({q['rulebook']['design_fee_percent']}% of equipment)", f"=N{tr}*{q['rulebook']['design_fee_percent']}/100"),
                ("Total excl. VAT", f"=N{tr}+N{tr+2}+N{tr+3}"), (f"VAT ({q['rulebook']['vat_percent']}%)", f"=N{tr+4}*{q['rulebook']['vat_percent']}/100"),
                ("Total incl. VAT", f"=N{tr+4}+N{tr+5}")]
        for i, (lab, fml) in enumerate(rows):
            ws.cell(tr + i, 5, lab).font = bf
            c = ws.cell(tr + i, 14, fml); c.font = bf
            if i != 1:
                c.number_format = money
            for col in range(5, 15):
                ws.cell(tr + i, col).fill = cream
        hr = tr + 7
        ws.cell(hr, 5, "Hours by phase"); ws.cell(hr, 10, sumsub(10)); ws.cell(hr, 11, sumsub(11)); ws.cell(hr, 12, sumsub(12))
        tier_tot_refs[tier] = {"eq": f"'{tier}'!N{tr}", "hours": f"'{tier}'!N{tr+1}", "lab": f"'{tier}'!N{tr+2}", "design": f"'{tier}'!N{tr+3}",
                               "ex": f"'{tier}'!N{tr+4}", "vat": f"'{tier}'!N{tr+5}", "inc": f"'{tier}'!N{tr+6}"}
        widths = [26, 18, 22, 22, 46, 6, 6, 12, 13, 9, 9, 9, 13, 13, 22, 30, 50]
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[L(i)].width = w
        ws.freeze_panes = "A5"
    # Summary
    ws = ws0
    ws["A1"] = f"{q['project']} - quote summary - {q['quote_code']} (DRAFT, test output)"; ws["A1"].font = Font(name="Arial", bold=True, size=14)
    ws["A2"] = "All figures ZAR ex VAT unless stated. Formulas reference the tier sheets."
    ws.append([]); ws.append(["", "Entry", "Mid", "Premium"])
    for c in ws[4]:
        c.fill, c.font = dark, hf
    labels = [("Equipment (sell)", "eq"), ("Labour hours", "hours"), ("Labour", "lab"), ("Design fee", "design"), ("Total excl. VAT", "ex"), ("VAT", "vat"), ("Total incl. VAT", "inc")]
    for i, (lab, k) in enumerate(labels):
        ws.cell(5 + i, 1, lab).font = bf if k in ("ex", "inc") else nf
        for j, t in enumerate(TIERS):
            c = ws.cell(5 + i, 2 + j, "=" + tier_tot_refs[t][k])
            if k != "hours":
                c.number_format = money
    r = 14
    ws.cell(r, 1, "By system (equipment + labour, ex VAT, excl. design fee)").font = bf; r += 1
    for s in q["systems"]:
        ws.cell(r, 1, s)
        for j, t in enumerate(TIERS):
            v = q["tiers"][t]["totals"]["by_system"].get(s)
            ws.cell(r, 2 + j, round(v["equipment"] + v["labour"], 2) if v else 0).number_format = money
        r += 1
    r += 1
    ws.cell(r, 1, "Support plans (monthly, ex VAT)").font = bf; r += 1
    for name in ("Bronze", "Silver", "Gold"):
        s = q["sla"][name]
        ws.cell(r, 1, f"{name} ({s['offer_name']}) - {s['visits_per_year']} visits x {s['hours_per_visit']} h, solve {s['schedule_or_solve_hours']} h")
        ws.cell(r, 2, s["monthly"]).number_format = money; r += 1
    ws.cell(r, 1, f"Hours over allowance: R{q['sla']['over_allowance_rate']}/h"); r += 2
    ws.cell(r, 1, "Optional add-ons (ex VAT)").font = bf; r += 1
    for a in q["addons"]:
        ws.cell(r, 1, a["label"]); ws.cell(r, 2, a["sell_ex_vat"]).number_format = money; ws.cell(r, 3, a["source"]); r += 1
    ws.column_dimensions["A"].width = 62
    for c in "BCD":
        ws.column_dimensions[c].width = 16
    # Flags
    wf = wb.create_sheet("Unpriced & flags")
    wf.append(["Unpriced SKU", "Items", "Qty Entry", "Qty Mid", "Qty Premium", "Action"])
    for c in wf[1]:
        c.fill, c.font = dark, hf
    for u in q["unpriced"]:
        wf.append([u["sku"], ", ".join(u["items"]), u["qty_per_tier"]["Entry"], u["qty_per_tier"]["Mid"], u["qty_per_tier"]["Premium"], "Add SKU + cost in D1Brain product list; excluded from totals until then"])
    wf.append([]); wf.append(["Flags"]); wf[wf.max_row][0].font = bf
    for f in q["flags"]:
        wf.append([f])
    wf.append([]); wf.append(["Assumptions"]); wf[wf.max_row][0].font = bf
    for a in q["assumptions"]:
        wf.append([a])
    wf.column_dimensions["A"].width = 60; wf.column_dimensions["B"].width = 40; wf.column_dimensions["F"].width = 60
    # Price book
    wp = wb.create_sheet("Price book")
    wp.append(["SKU", "Name", "Cost", "Sell (ex VAT)", "Odoo list", "Source"])
    for c in wp[1]:
        c.fill, c.font = dark, hf
    for s, p in sorted(q["price_book"].items()):
        wp.append([s, p.get("name"), p.get("cost"), p.get("sell"), p.get("odoo_list"), p.get("source")])
        for col in (3, 4, 5):
            wp.cell(wp.max_row, col).number_format = money
    for c, w in zip("ABCDEF", (24, 60, 12, 14, 12, 50)):
        wp.column_dimensions[c].width = w
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("takeoff"); ap.add_argument("--rulebook", default=str(HERE / "rulebook.json")); ap.add_argument("--project")
    ap.add_argument("--json", default="quote.json"); ap.add_argument("--xlsx", default="quote.xlsx")
    a = ap.parse_args(argv)
    q = build(load_json(a.takeoff), load_json(a.rulebook), load_json(a.project) if a.project else None)
    save_json(q, a.json); write_xlsx(q, a.xlsx)
    for t in TIERS:
        print(t, {k: v for k, v in q["tiers"][t]["totals"].items() if k not in ("by_system", "by_room")})


if __name__ == "__main__":
    main()
