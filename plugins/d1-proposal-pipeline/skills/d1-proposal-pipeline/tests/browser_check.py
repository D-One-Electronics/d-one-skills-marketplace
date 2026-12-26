"""Headless Chrome checks for a proposal.html (desktop 1440 + mobile 390). Blocks every non-file request."""
from __future__ import annotations
from pathlib import Path
from playwright.sync_api import sync_playwright

CHROME = "/usr/bin/google-chrome"


def check(html_path, shots_dir=None, log=print):
    url = Path(html_path).resolve().as_uri()
    res = {}
    with sync_playwright() as p:
        br = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox", "--disable-gpu"])
        for name, vp, mobile in (("desktop", {"width": 1440, "height": 900}, False), ("mobile", {"width": 390, "height": 844}, True)):
            ctx = br.new_context(viewport=vp, device_scale_factor=2 if mobile else 1, is_mobile=mobile, has_touch=mobile, accept_downloads=True)
            pg = ctx.new_page()
            errs, ext, posts = [], [], []
            pg.on("console", lambda m: errs.append(f"console.{m.type}: {m.text}") if m.type in ("error", "warning") else None)
            pg.on("pageerror", lambda e: errs.append(f"pageerror: {e}"))
            def route(r):
                u = r.request.url
                if r.request.method != "GET":
                    posts.append(f"{r.request.method} {u}")
                if u.startswith(("file:", "data:", "blob:")):
                    return r.continue_()
                ext.append(u); return r.abort()
            pg.route("**/*", route)
            pg.goto(url, wait_until="load"); pg.wait_for_timeout(600)
            d = {}
            d["scroll_width"] = pg.evaluate("document.documentElement.scrollWidth")
            d["no_h_overflow"] = d["scroll_width"] <= vp["width"]
            d["broken_images"] = pg.evaluate("[...document.images].filter(i=>i.src&&i.complete&&i.naturalWidth===0).length")
            tot = lambda: pg.evaluate("window.__lastTotals.ex")
            # tier switching (global cards)
            vals = {}
            for t in ("Entry", "Mid", "Premium"):
                pg.click(f"#tierCards .card[data-t={t}]"); vals[t] = tot()
            d["tier_totals_ex_vat"] = {k: round(v) for k, v in vals.items()}
            d["tier_switch_changes_total"] = len(set(round(v) for v in vals.values())) == 3
            # per-system override + room breakdown sync
            pg.click("#tierCards .card[data-t=Mid]")
            before_room = pg.inner_text("#roomsOut")
            pg.click("#matrix .cell[data-s='Audio'][data-t='Premium']")
            after_room = pg.inner_text("#roomsOut")
            d["per_system_override_mixed"] = pg.inner_text("#mixedNote") != "" and round(tot()) != d["tier_totals_ex_vat"]["Mid"]
            d["room_breakdown_synced"] = before_room != after_room and "Premium" in after_room
            pg.click("#tierCards .card[data-t=Mid]")
            # add-on + SLA toggles
            b = tot(); pg.check("#addons input[data-a='5g_failover']"); d["addon_toggle_delta"] = round(tot() - b, 2)
            pg.uncheck("#addons input[data-a='5g_failover']")
            pg.check("#sla input[value=Silver]"); d["sla_row_shown"] = "Silver" in pg.inner_text("#sumTable")
            pg.check("#sla input[value=none]")
            # lightbox
            if shots_dir and not mobile:
                pg.add_style_tag(content=".dock{display:none!important}nav.top{position:relative!important}")
                pg.evaluate("window.scrollTo(0,0)"); pg.wait_for_timeout(200)
                h = pg.evaluate("document.querySelector('#options .matrix').getBoundingClientRect().top+scrollY")
                pg.screenshot(path=str(Path(shots_dir) / "proposal-hero-tiers.png"), full_page=True,
                              clip={"x": 0, "y": 0, "width": 1440, "height": min(h + 260, 3200)})
                el = pg.query_selector("#plans"); el.scroll_into_view_if_needed(); pg.hover("#hots .hot"); pg.wait_for_timeout(250)
                el.screenshot(path=str(Path(shots_dir) / "proposal-floorplans-section.png"))
                pg.query_selector("#rooms").screenshot(path=str(Path(shots_dir) / "proposal-room-breakdown-full.png"))
                bb = pg.evaluate("(()=>{const r=document.querySelector('#rooms');return [r.offsetTop, Math.min(r.offsetHeight,1700)]})()")
                pg.screenshot(path=str(Path(shots_dir) / "proposal-room-breakdown.png"), full_page=True,
                              clip={"x": 0, "y": bb[0], "width": 1440, "height": bb[1]})
                pg.query_selector("#investment").screenshot(path=str(Path(shots_dir) / "proposal-investment.png"))
            pg.evaluate("document.querySelector('#plans').scrollIntoView()")
            pg.click("#plan .zoomhint", force=True) if False else pg.click("#planImg")
            pg.wait_for_timeout(250)
            d["lightbox_open"] = pg.evaluate("document.querySelector('#lb').classList.contains('open')")
            s0 = pg.evaluate("window.__D1.lb.s")
            pg.click("#zIn"); s1 = pg.evaluate("window.__D1.lb.s")
            box = pg.query_selector("#lbStage").bounding_box()
            pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            if not mobile:
                pg.mouse.wheel(0, -400); pg.wait_for_timeout(100)
            s2 = pg.evaluate("window.__D1.lb.s")
            x0 = pg.evaluate("window.__D1.lb.x")
            pg.mouse.down(); pg.mouse.move(box["x"] + box["width"] / 2 - 150, box["y"] + box["height"] / 2 - 60, steps=5); pg.mouse.up()
            x1 = pg.evaluate("window.__D1.lb.x")
            d["lightbox_zoom"] = s1 > s0 and (mobile or s2 > s1)
            d["lightbox_pan"] = abs(x1 - x0) > 50
            pg.click("#lbRooms button:nth-child(2)"); pg.wait_for_timeout(150)
            d["lightbox_zoom_to_room"] = pg.evaluate("getComputedStyle(document.querySelector('#lbHb')).display") == "block"
            if shots_dir:
                pg.screenshot(path=str(Path(shots_dir) / f"proposal-lightbox-room-{name}.png"))
            pg.keyboard.press("Escape")
            d["lightbox_esc_closes"] = not pg.evaluate("document.querySelector('#lb').classList.contains('open')")
            # floor tabs
            pg.click("#ptabs .ptab[data-i='1']"); d["floor_tab_switch"] = "level 2" in pg.inner_text("#rlist").lower()
            # save + sign (sandboxed)
            with pg.expect_download() as dl:
                pg.click("#saveBtn")
            d["save_download"] = dl.value.suggested_filename
            pg.fill("#sgName", "Test Client"); pg.fill("#sgEmail", "test@example.com"); pg.check("#sgOk"); pg.click("#signBtn")
            d["sign_sandbox_note"] = pg.inner_text("#signNote")
            d["payload_has_hash"] = "config_hash" in pg.inner_text("#payload")
            if shots_dir and mobile:
                pg.evaluate("window.scrollTo(0,0)"); pg.wait_for_timeout(200)
                pg.screenshot(path=str(Path(shots_dir) / "proposal-mobile-390-top.png"))
                pg.query_selector("#options").screenshot(path=str(Path(shots_dir) / "proposal-mobile-390-options.png"))
            # print layout
            pg.emulate_media(media="print")
            d["print_hides_nav"] = pg.evaluate("getComputedStyle(document.querySelector('nav.top')).display") == "none"
            d["print_shows_all_floors"] = pg.evaluate("[...document.querySelectorAll('.pfloor')].filter(e=>getComputedStyle(e).display==='block').length")
            if shots_dir and not mobile:
                pg.pdf(path=str(Path(shots_dir) / "1-Sunset-Proposal-print.pdf"), format="A4", print_background=True)
            pg.emulate_media(media="screen")
            d["console_errors"] = errs; d["external_requests"] = ext; d["non_get_requests"] = posts
            d["scroll_width_end"] = pg.evaluate("document.documentElement.scrollWidth")
            res[name] = d
            ctx.close()
        br.close()
    return res


if __name__ == "__main__":
    import sys, json
    print(json.dumps(check(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None), indent=1))
