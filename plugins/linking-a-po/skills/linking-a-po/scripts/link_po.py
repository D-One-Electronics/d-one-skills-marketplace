#!/usr/bin/env python3
"""Box helper for the linking-a-po skill (Odoo JSON-RPC, d-one).
  link_po.py check  <PO name> <quote/SO name>      read-only: shows state, Source, Project,
                                                    stock.reference links and the exact writes needed
  link_po.py apply  <PO name> <quote/SO name> [--confirm-rfq]
        WRITES (needs DSM_ODOO_WRITE_APPROVED=1 after Darren says yes): sets origin + project_id,
        adds the SO's stock.reference to the PO's reference_ids ([4, id, False]), then verifies
        purchase_order_count went up. --confirm-rfq also confirms a draft RFQ (separate explicit
        permission needed - it locks the PO).
Credentials: ODOO_API_KEY (or ODOO_KEY), ODOO_LOGIN (default darren@d-one.co.za), ODOO_DB (d-one)."""
import json, os, sys, urllib.request
URL = os.environ.get("ODOO_URL", "https://d-one.odoo.com"); DB = os.environ.get("ODOO_DB", "d-one")
LOGIN = os.environ.get("ODOO_LOGIN") or os.environ.get("ODOO_USER") or "darren@d-one.co.za"
KEY = os.environ.get("ODOO_KEY") or os.environ.get("ODOO_API_KEY") or os.environ.get("ODOO_API_KEY_2")
def rpc(s, m, a):
    r = json.load(urllib.request.urlopen(urllib.request.Request(URL + "/jsonrpc", json.dumps({"jsonrpc": "2.0", "method": "call", "id": 1, "params": {"service": s, "method": m, "args": a}}).encode(), {"Content-Type": "application/json"}), timeout=60))
    if "error" in r: raise SystemExit(r["error"].get("data", {}).get("message", r["error"]))
    return r["result"]
UID = None
def ex(model, method, args, kw=None):
    global UID
    if UID is None:
        if not KEY: sys.exit("NO_CREDENTIALS")
        UID = rpc("common", "authenticate", [DB, LOGIN, KEY, {}]) or sys.exit("LOGIN_FAILED")
    return rpc("object", "execute_kw", [DB, UID, KEY, model, method, args, kw or {}])
def state(po_name, so_name):
    po = ex("purchase.order", "search_read", [[["name", "=", po_name]]], {"fields": ["id", "name", "state", "origin", "project_id", "reference_ids", "partner_id"]})
    so = ex("sale.order", "search_read", [[["name", "=", so_name]]], {"fields": ["id", "name", "state", "project_id", "stock_reference_ids", "purchase_order_count"]})
    if not po: sys.exit(f"PO {po_name} not found")
    if not so: sys.exit(f"Quote/SO {so_name} not found")
    return po[0], so[0]
def plan(po, so):
    refs = so["stock_reference_ids"]; todo = []
    if po["state"] in ("draft", "sent", "to approve"): todo.append(f"CONFIRM RFQ {po['name']} (state={po['state']}) - ask Darren first; it locks the PO")
    if (po["origin"] or "") != so["name"]: todo.append(f"set origin (Source) '{po['origin']}' -> '{so['name']}'")
    sp = so["project_id"] and so["project_id"][0]
    if sp and (not po["project_id"] or po["project_id"][0] != sp): todo.append(f"set project_id -> {so['project_id']}")
    if not refs: todo.append("SO has NO stock_reference_ids - stop and check manually")
    elif refs[0] not in po["reference_ids"]: todo.append(f"add stock.reference {refs[0]} to PO reference_ids ([4,{refs[0]},False])")
    return todo
def main():
    if len(sys.argv) < 4 or sys.argv[1] not in ("check", "apply"): sys.exit(__doc__)
    if sys.argv[1] == "apply" and os.environ.get("DSM_ODOO_WRITE_APPROVED") != "1":
        sys.exit("BLOCKED: apply WRITES to Odoo. Show Darren the planned changes, get a yes, re-run with DSM_ODOO_WRITE_APPROVED=1.")
    po, so = state(sys.argv[2], sys.argv[3])
    refnames = ex("stock.reference", "read", [so["stock_reference_ids"] + po["reference_ids"]], {"fields": ["name"]}) if (so["stock_reference_ids"] or po["reference_ids"]) else []
    print(json.dumps({"po": po, "so": so, "reference_names": {r["id"]: r["name"] for r in refnames}}, indent=1, default=str))
    todo = plan(po, so)
    print("ALREADY LINKED" if not todo else "Changes needed:\n  - " + "\n  - ".join(todo))
    if sys.argv[1] == "check" or not todo: return
    if os.environ.get("DSM_ODOO_WRITE_APPROVED") != "1":
        sys.exit("BLOCKED (box): apply WRITES to Odoo. Show Darren the changes above, get a yes, re-run with DSM_ODOO_WRITE_APPROVED=1.")
    if po["state"] in ("draft", "sent", "to approve"):
        if "--confirm-rfq" not in sys.argv: sys.exit("PO is still an RFQ. Ask Darren for permission to confirm, then add --confirm-rfq.")
        ex("purchase.order", "button_confirm", [[po["id"]]])
    vals = {"origin": so["name"]}
    if so["project_id"]: vals["project_id"] = so["project_id"][0]
    ex("purchase.order", "write", [[po["id"]], vals])
    ex("purchase.order", "write", [[po["id"]], {"reference_ids": [[4, so["stock_reference_ids"][0], False]]}])
    po2, so2 = state(po["name"], so["name"])
    ok = so["stock_reference_ids"][0] in po2["reference_ids"] and so2["purchase_order_count"] > so["purchase_order_count"]
    print(f"VERIFY: purchase_order_count {so['purchase_order_count']} -> {so2['purchase_order_count']}; linked={ok}")
    print(f"Quote: {URL}/odoo/sales/{so['id']}   PO: {URL}/odoo/purchase/{po['id']}")
if __name__ == "__main__": main()
