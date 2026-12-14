"""Scrape ITF men's World Tennis Tour draws from world.tennis into data/tennis.db,
then export the website data (docs/data.json).

The site sits behind bot protection, so this drives a real (headless) Chromium:
it opens a normal page first, then calls the site's own JSON feeds from inside
that page, slowly, retrying if the protection steps in.

Run:  python -m scraper.run            (normal run)
      python -m scraper.run --headed   (watch the browser, for debugging)
"""
import argparse
import json
import random
import re
from pathlib import Path
import sys
import time
from datetime import date, timedelta

from playwright.sync_api import sync_playwright

from . import challenger, db, odds, parse, stats
from .export import export

BASE = "https://www.world.tennis"
START_PAGE = BASE + "/en/tournament-calendar/mens-world-tennis-tour-calendar/"
API = "/tennis/api/TournamentApi"
PAUSE = (2.0, 3.5)          # seconds between requests: be gentle with the site


class Blocked(Exception):
    pass


class Site:
    def __init__(self, page):
        self.page = page

    def get(self, path, tries=4):
        for attempt in range(tries):
            time.sleep(random.uniform(*PAUSE))
            res = self.page.evaluate(
                """async (u) => { const r = await fetch(u, {headers: {'Accept': 'application/json'}});
                                   return [r.status, await r.text()]; }""",
                path,
            )
            status, text = res
            if status == 200:
                try:
                    return json.loads(text)
                except json.JSONDecodeError:
                    pass                       # got the bot-check page instead of data
            wait = 10 * (attempt + 1)
            print(f"  blocked or bad response ({status}) on {path[:80]}... waiting {wait}s", flush=True)
            time.sleep(wait)
            self.page.reload(wait_until="domcontentloaded")
            self.page.wait_for_timeout(4000)
        raise Blocked(path)

    def get_text(self, path):
        """An HTML page from the site (for player profiles). Returns (status, text)."""
        time.sleep(random.uniform(*PAUSE))
        status, text = self.page.evaluate(
            "async (u) => { const r = await fetch(u); return [r.status, await r.text()]; }", path)
        if status == 200 and "player-hero" not in text:
            return 0, ""                              # bot-check page instead of the profile
        return status, text

    def calendar(self, day, circuit="MT"):
        """circuit: MT = men's World Tennis Tour, WT = women's."""
        d = day.isoformat()
        q = (f"{API}/GetCalendar?circuitCode={circuit}&searchString=&skip=0&take=100&nationCodes=&zoneCodes="
             f"&dateFrom={d}&dateTo={d}&indoorOutdoor=&categories=&isOrderAscending=true"
             f"&orderField=startDate&surfaceCodes=&singlesDrawFormat=")
        return self.get(q).get("items") or []

    def filters(self, key):
        return self.get(f"{API}/GetEventFilters?tournamentKey={key}")

    def drawsheet(self, tid, draw):
        return self.get(f"{API}/GetDrawsheet?eventClassificationCode={draw}&matchTypeCode=S"
                        f"&tourType=N&tournamentId={tid}&weekNumber=0")


def load_tournament(con, site, key, t):
    """Fetch one tournament's qualifying and main draws into the database. Returns (draws, matches)."""
    f = site.filters(key)
    t["itf_tournament_id"] = f.get("tournamentId")
    db.upsert_tournament(con, t)
    n_d = n_m = 0
    for code in sorted(parse.draw_codes(f), reverse=True):   # Q before M
        sheet = site.drawsheet(t["itf_tournament_id"], code)
        stamp = db.now()
        draw_row, players, rows = parse.drawsheet_rows(key, code, sheet, stamp)
        if not rows:
            continue
        for pid, (name, nat, link) in players.items():
            db.upsert_player(con, pid, name, nat, link)
        db.upsert_draw(con, draw_row)
        for r in rows:
            db.upsert_match(con, r)
        n_d += 1
        n_m += len(rows)
    con.commit()
    return n_d, n_m


BACKFILL = Path(__file__).resolve().parent.parent / "data" / "backfill.json"


def backfill(con, site, budget_s=360):
    """Past weeks, a few tournaments per run, from data/backfill.json:
    {"weeks": ["2026-11-30", ...] (Mondays, worked through in order), "done": {"2026-11-30": [keys]}}.
    Stops after `budget_s` seconds so the regular 30-minute update stays on time."""
    try:
        q = json.loads(BACKFILL.read_text())
    except (OSError, ValueError):
        return
    t0 = time.time()
    loaded = 0
    while q.get("weeks") and time.time() - t0 < budget_s:
        week = q["weeks"][0]
        done = set(q.setdefault("done", {}).get(week, []))
        items = {}
        for circuit in CIRCUITS:
            for it in site.calendar(date.fromisoformat(week), circuit):
                if (it.get("startDate") or "")[:10] >= week and it["tournamentKey"] not in done:
                    items[it["tournamentKey"]] = it
        for key, it in items.items():
            if time.time() - t0 >= budget_s:
                break
            t = parse.tournament_row(it)
            if t["start_date"] and not (week <= t["start_date"] < (date.fromisoformat(week) + timedelta(days=7)).isoformat()):
                done.add(key)
                continue
            load_tournament(con, site, key, t)
            done.add(key)
            loaded += 1
            print(f"  backfill {week}: {t['name']} ok", flush=True)
        q["done"][week] = sorted(done)
        if not [k for k in items if k not in done]:
            q["weeks"].pop(0)
            q.setdefault("finished", []).append(week)
            q["done"].pop(week, None)
            print(f"backfill: week of {week} complete", flush=True)
        BACKFILL.write_text(json.dumps(q, indent=1))
    if loaded:
        print(f"backfill: {loaded} past tournaments loaded, {len(q.get('weeks', []))} weeks still queued", flush=True)


AGE_RE = re.compile(r'player-hero__label">\s*Age:\s*</span>\s*<span class="player-hero__value">\s*(\d+)')


def fetch_ages(con, site, per_run=40, refresh_days=60, budget=90):
    """Players' ages from their ITF profile pages (the ITF publishes age, not birth date).
    A few dozen per run, slowly; each is re-checked after `refresh_days` since ages tick over.
    When the site's bot protection steps in, wait and retry; after repeated blocks, stop
    until the next run."""
    cutoff = (date.today() - timedelta(days=refresh_days)).isoformat()
    todo = con.execute("""SELECT player_id, profile_link FROM players
                          WHERE profile_link IS NOT NULL AND (age_checked IS NULL OR age_checked < ?)
                          ORDER BY age_checked IS NOT NULL, age_checked LIMIT ?""", (cutoff, per_run)).fetchall()
    got = checked = blocks = 0
    stop_at = time.monotonic() + budget             # a little each run keeps the update quick
    for pid, link in todo:
        if time.monotonic() > stop_at:
            break
        time.sleep(random.uniform(2.0, 4.0))          # extra pause on top of the usual one
        status, html = site.get_text(link)
        if status == 0:                                # bot-check page: back off, retry once
            blocks += 1
            if blocks >= 4:
                print("ages: blocked repeatedly, stopping until next run", flush=True)
                break
            time.sleep(20)
            site.page.reload(wait_until="domcontentloaded")
            site.page.wait_for_timeout(5000)
            status, html = site.get_text(link)
            if status == 0:
                continue
        if status not in (200, 404):
            continue
        m = AGE_RE.search(html) if status == 200 else None
        age = int(m.group(1)) if m else None
        con.execute("UPDATE players SET age = COALESCE(?, age), age_checked = ? WHERE player_id = ?",
                    (age, date.today().isoformat(), pid))
        checked += 1
        got += age is not None
    con.commit()
    left = con.execute("SELECT COUNT(*) FROM players WHERE profile_link IS NOT NULL AND age_checked IS NULL").fetchone()[0]
    print(f"ages: checked {checked} profiles, {got} with an age; {left} still to check", flush=True)


CIRCUITS = ("MT", "WT")       # ITF men's and women's World Tennis Tour


def weeks_to_check(today):
    """This week's events, plus next week's (their qualifying starts on the weekend)."""
    next_monday = today + timedelta(days=7 - today.weekday())
    return [today, next_monday]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--date", help="pretend today is YYYY-MM-DD")
    args = ap.parse_args()
    today = date.fromisoformat(args.date) if args.date else date.today()

    con = db.connect()
    started = db.now()
    n_t = n_d = n_m = errors = 0
    note = ""

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not args.headed,
                                     args=["--disable-blink-features=AutomationControlled"])
        ctx = browser.new_context(
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
            locale="en-US", viewport={"width": 1366, "height": 900})
        page = ctx.new_page()
        page.goto(START_PAGE, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(5000)
        site = Site(page)

        try:
            items = {}
            for circuit in CIRCUITS:
                for day in weeks_to_check(today):
                    for it in site.calendar(day, circuit):
                        items[it["tournamentKey"]] = it
            print(f"{len(items)} tournaments this week and next "
                  f"({sum(k.startswith('M-') for k in items)} men, {sum(k.startswith('W-') for k in items)} women)", flush=True)

            for key, it in items.items():
                t = parse.tournament_row(it)
                end = date.fromisoformat(t["end_date"]) if t["end_date"] else today
                if end < today - timedelta(days=1):
                    continue                    # finished: nothing left to update
                try:
                    d, m = load_tournament(con, site, key, t)
                    n_t += 1; n_d += d; n_m += m
                    print(f"  {t['name']}: ok", flush=True)
                except Blocked as e:
                    errors += 1
                    print(f"  {t['name']}: gave up after repeated blocks ({e})", flush=True)
                    if errors >= 3:
                        note = "stopped early: blocked repeatedly"
                        break
        except Blocked as e:
            errors += 1
            note = f"blocked on calendar: {e}"
            print(note, flush=True)

        if errors < 3:
            try:
                backfill(con, site)
            except Blocked as e:
                print(f"backfill: stopped, blocked ({e})", flush=True)

        try:
            fetch_ages(con, site)
        except Blocked as e:
            print(f"ages: stopped, blocked ({e})", flush=True)
        finally:
            browser.close()

    # Match statistics: collected on the home PC (see stats.py), loaded here
    try:
        stats.ingest(con)
    except Exception as e:                      # stats are a bonus: never lose the draws over them
        errors += 1
        print(f"stats step failed: {e}", flush=True)

    # ATP Challengers collected on the home PC (data/challenger/)
    try:
        challenger.ingest(con)
    except Exception as e:
        errors += 1
        print(f"challenger step failed: {e}", flush=True)

    # Pinnacle opening / closing lines from OddsPapi (only when the key is set)
    try:
        odds.run(con)
    except Exception as e:                      # odds are a bonus too
        errors += 1
        print(f"odds step failed: {e}", flush=True)

    con.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)",
                (started, db.now(), n_t, n_d, n_m, errors, note))
    con.commit()
    from . import combine
    full = combine.build()                      # live data plus every past season
    export(full)
    try:
        from . import schedule
        schedule.write(full)                    # home page: this week's tournaments and the schedule
    except Exception as e:                      # never let the schedule stop the update
        print(f"schedule step failed: {e}", flush=True)
    print(f"done: {n_t} tournaments, {n_d} draws, {n_m} matches, {errors} errors")
    if n_t == 0 and errors:
        sys.exit(1)                             # make the failed run visible on GitHub


if __name__ == "__main__":
    main()
