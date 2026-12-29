#!/usr/bin/env python3
"""Box replacement for SKILL.md Step B2-B4 (the Claude vision call is NOT used).
Input: plan_data.json in the exact schema the original vision prompt returned:
  {"project_name":..., "quote_ref":..., "floors":[{"level":"L2 GROUND","rooms":[{"name":"Lounge","icons":[{"type":"ceiling_speaker","count":2}]}]}]}
The assistant fills plan_data.json itself (own vision on the flattened PNG, or from the
floorplan-icons placements it generated). This script applies the Icon -> Device lookup
(references/device_specs.md section 2) deterministically and writes conduit_data.json.
Usage: plan_to_conduit.py plan_data.json conduit_data.json
"""
import json, sys
ICON = {
 "wireless_access_point": ("WiFi AP","25","Head-End","CAT6","4×4","POE"),
 "tv": ("TV Point","2×25","Head-End","3× CAT6","4×4","Yes"),
 "ceiling_speaker": ("In-Ceiling Speaker","25","AV Receiver","Speaker Cable 2-core","(ceiling void)","No"),
 "wall_speaker": ("Outdoor / Wall Speaker","25","AV Receiver","Speaker Cable 2-core","In-wall cavity","No"),
 "network_point": ("Network Point","25","Head-End","CAT6","4×4","No"),
 "intercom_door_station": ("Door Intercom (Door Station)","25","Head-End","CAT6","Flush round outdoor","No"),
 "facial_recognition_reader": ("Facial Recognition Reader","25","Head-End","CAT6","Flush round outdoor","POE"),
 "intercom_receiver_panel": ("Intercom Receiver Panel","25","Head-End","CAT6","Flush round","No"),
 "amplifier": ("AV Receiver / Amplifier","25","Head-End","CAT6","4×4 deep","Yes"),
 "motion_sensor": ("Motion Sensor 360","25","Lighting DB","4-core Mylar","Surface round","No"),
 "light_switch_keypad": ("Lutron Keypad","25","Lighting DB","4-core Mylar","2×4","No"),
 "cctv_bullet": ("IP Camera (Exterior)","25","Head-End","CAT6","Deep round","POE"),
 "cctv_dome": ("IP Camera (Interior)","25","Head-End","CAT6","Deep round","POE"),
 "motorised_blind": ("Motorised Blind","25","Lighting DB","4-core Mylar","—","No"),
 "motorised_curtain": ("Motorised Curtain","25","Lighting DB","4-core Mylar","—","No"),
 "touch_panel": ("Touch Panel","25","Head-End","CAT6","4×4","Yes"),
 "exit_button": ("Exit Button","25","Head-End","2-core","Flush round","No"),
 "audible_sounder": ("Audible Sounder","25","Head-End","CAT6","Surface round","No"),
}
SKIP = {"server_cabinet", "spotlight"}
def row(spec, n=None):
    p,c,d,cab,bb,pw = spec
    return {"point": f"{p} {n}" if n else p, "conduit": c, "destination": d, "cable": cab, "backbox": bb, "power": pw}
def main(src, dst):
    pd = json.load(open(src)); unknown = []
    out = {"project_name": pd.get("project_name") or "Project", "quote_ref": pd.get("quote_ref", ""), "sections": []}
    for fl in pd["floors"]:
        sec = {"level": fl["level"].upper(), "areas": []}
        for rm in fl["rooms"]:
            cnt = {}
            for ic in rm.get("icons", []):
                cnt[ic["type"]] = cnt.get(ic["type"], 0) + int(ic.get("count", 1))
            # tv + network_point in same room -> merged TV Point rows
            if cnt.get("tv") and cnt.get("network_point"):
                cnt["network_point"] = max(0, cnt["network_point"] - cnt["tv"])
            items = []
            for t, n in cnt.items():
                if t in SKIP or n <= 0: continue
                if t not in ICON:
                    unknown.append(t); spec = (t.replace("_"," ").title(),"25","Head-End","CAT6","4×4","No")
                else: spec = ICON[t]
                for i in range(1, n + 1):
                    items.append(row(spec, i if n > 1 else None))
            if items: sec["areas"].append({"name": rm["name"], "items": items})
        if sec["areas"]: out["sections"].append(sec)
    json.dump(out, open(dst, "w"), indent=1, ensure_ascii=False)
    rows = sum(len(a["items"]) for s in out["sections"] for a in s["areas"])
    print(f"conduit_data.json: {len(out['sections'])} levels, {sum(len(s['areas']) for s in out['sections'])} areas, {rows} rows")
    if unknown: print("Unknown icon types defaulted to 25mm/CAT6/Head-End/4×4:", sorted(set(unknown)))
    assert not any(i["conduit"] == "20" for s in out["sections"] for a in s["areas"] for i in a["items"])
if __name__ == "__main__": main(*sys.argv[1:3])
