"""Look inside an old (January 2026) ITF draw: is there any live-scoring id we could use for stats?"""
import json, os, re, sys
from datetime import date
sys.path.insert(0, os.getcwd())
from playwright.sync_api import sync_playwright
from scraper import parse
from scraper.run import Site, START_PAGE
GUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
with sync_playwright() as pw:
    b = pw.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
    ctx = b.new_context(user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36", locale="en-US")
    page = ctx.new_page(); page.goto(START_PAGE, wait_until="domcontentloaded", timeout=60000); page.wait_for_timeout(5000)
    site = Site(page)
    for circuit in ("MT", "WT"):
        cal = site.calendar(date(2026, 1, 12), circuit)
        print(circuit, "Jan 12 2026 week:", len(cal), "tournaments", [c.get("tournamentName") for c in cal][:6])
        if not cal: continue
        it = cal[0]
        tid = it.get("tournamentKey")
        f = site.filters(tid)
        print("  filters:", json.dumps(f)[:300])
        codes = parse.draw_codes(f) if hasattr(parse, "draw_codes") else None
        print("  draw codes:", codes)
        ds = site.drawsheet(f.get("tournamentId"), "M")
        txt = json.dumps(ds)
        print("  drawsheet chars:", len(txt), "guids found:", len(set(GUID.findall(txt))))
        m = None
        def find(o):
            global m
            if isinstance(o, dict):
                if "matchId" in o and m is None: m = o
                for v in o.values(): find(v)
            elif isinstance(o, list):
                for v in o: find(v)
        find(ds)
        print("  first match object:", json.dumps(m)[:1500] if m else None)
    b.close()
