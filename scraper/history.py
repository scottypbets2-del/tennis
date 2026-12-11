"""Past seasons of ITF men's and women's draws and results, one database file per year:
data/history/itf-<year>.db (same tables as data/tennis.db: tournaments, draws, players, matches).

Works week by week through the year (every Monday's calendar, men and women), loading each
tournament that started that week. Progress is kept inside the file, so a run that stops
(time limit, blocks) carries on where it left off next time. A finished year is never touched again.

    python -m scraper.history --year 2024 --minutes 330
"""
import argparse
import time
from datetime import date, timedelta
from pathlib import Path

from playwright.sync_api import sync_playwright

from . import db, parse
from .run import START_PAGE, Blocked, Site, load_tournament

HIST = Path(__file__).resolve().parent.parent / "data" / "history"
PROGRESS = """
CREATE TABLE IF NOT EXISTS history_weeks (
  week TEXT, circuit TEXT, tournaments INTEGER, done_at TEXT,
  PRIMARY KEY (week, circuit)
);
CREATE TABLE IF NOT EXISTS history_loaded (tournament_key TEXT PRIMARY KEY);
"""


def mondays(year):
    d = date(year, 1, 1)
    d -= timedelta(days=d.weekday())            # the week containing 1 January
    while d.year <= year:
        yield d
        d += timedelta(days=7)


def run(year, minutes):
    HIST.mkdir(parents=True, exist_ok=True)
    con = db.connect(HIST / f"itf-{year}.db")
    con.executescript(PROGRESS)
    done = {(w, c) for w, c in con.execute("SELECT week, circuit FROM history_weeks")}
    loaded = {k for (k,) in con.execute("SELECT tournament_key FROM history_loaded")}
    weeks = [(w, c) for w in mondays(year) for c in ("MT", "WT") if (w.isoformat(), c) not in done]
    if not weeks:
        print(f"{year}: already complete", flush=True)
        return True
    t0 = time.time()
    blocks = 0
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
        ctx = browser.new_context(
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
            locale="en-US", viewport={"width": 1366, "height": 900})
        page = ctx.new_page()
        page.goto(START_PAGE, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(5000)
        site = Site(page)
        for week, circuit in weeks:
            if time.time() - t0 > minutes * 60:
                print("time is up for this run", flush=True)
                break
            try:
                items = site.calendar(week, circuit)
            except Blocked:
                blocks += 1
                if blocks >= 5:
                    print("blocked repeatedly: stopping this run", flush=True)
                    break
                time.sleep(60)
                continue
            end = (week + timedelta(days=7)).isoformat()
            mine = [it for it in items if week.isoformat() <= (it.get("startDate") or "")[:10] < end]
            n = 0
            stopped = False
            for it in mine:
                key = it["tournamentKey"]
                if key in loaded:
                    continue
                if time.time() - t0 > minutes * 60:
                    stopped = True
                    break
                try:
                    t = parse.tournament_row(it)
                    load_tournament(con, site, key, t)
                except Blocked as e:
                    blocks += 1
                    print(f"  {it.get('tournamentName') or key}: blocked ({e})", flush=True)
                    if blocks >= 5:
                        stopped = True
                        break
                    time.sleep(60)
                    continue
                con.execute("INSERT OR IGNORE INTO history_loaded VALUES (?)", (key,))
                con.commit()
                loaded.add(key)
                n += 1
            if stopped:
                print("stopping this run part-way through a week", flush=True)
                break
            con.execute("INSERT OR REPLACE INTO history_weeks VALUES (?,?,?,?)", (week.isoformat(), circuit, len(mine), db.now()))
            con.commit()
            print(f"{week} {'men' if circuit == 'MT' else 'women'}: {len(mine)} tournaments ({n} loaded now)", flush=True)
        browser.close()
    left = sum(1 for w in mondays(year) for c in ("MT", "WT")) - con.execute("SELECT COUNT(*) FROM history_weeks").fetchone()[0]
    m = con.execute("SELECT COUNT(*) FROM matches").fetchone()[0]
    print(f"{year}: {m} matches stored, {left} week-tours still to do", flush=True)
    con.execute("VACUUM")
    con.close()
    return left == 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, required=True)
    ap.add_argument("--minutes", type=float, default=330)
    a = ap.parse_args()
    run(a.year, a.minutes)


if __name__ == "__main__":
    main()
