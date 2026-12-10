"""Weekly ATP and WTA singles rankings.

ATP: the full list (2,000+ players) is one HTML page on atptour.com. Its Cloudflare protection
     blocks cloud servers, so on GitHub the list comes from data/atp_rankings.json, which the
     home PC (private tennis-stats repository, atp_rankings.ps1) fetches every Monday/Tuesday.
     Run locally with --atp-live to read atptour.com directly instead.
WTA: the JSON feed behind wtatennis.com (api.wtatennis.com), 100 players a request.

Saved to the `rankings` table (one row per tour, week and player, so history builds up)
and exported to docs/rankings/atp.json and docs/rankings/wta.json for the website.

Run:  python -m scraper.rankings            (both tours)
      python -m scraper.rankings --tour atp
"""
import argparse
import json
import random
import sys
import time
from datetime import date, timedelta
from pathlib import Path

from playwright.sync_api import sync_playwright

from . import db

DOCS = Path(__file__).resolve().parent.parent / "docs" / "rankings"
ATP_FILE = Path(__file__).resolve().parent.parent / "data" / "atp_rankings.json"   # written by the home PC
DB_FILE = Path(__file__).resolve().parent.parent / "data" / "rankings.db"   # separate from tennis.db, so the
                                                                             # weekly and 30-minute jobs never collide
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

SCHEMA = """
CREATE TABLE IF NOT EXISTS rankings (
  tour        TEXT,        -- 'atp' or 'wta'
  week        TEXT,        -- ranking date (Monday), YYYY-MM-DD
  rank        INTEGER,
  tied        INTEGER,     -- 1 if the rank is shared
  player_key  TEXT,        -- the tour's own player id
  name        TEXT,
  country     TEXT,
  birth_date  TEXT,
  age         INTEGER,
  points      INTEGER,
  movement    INTEGER,     -- places up (+) or down (-) since the previous week
  tournaments INTEGER,     -- tournaments played (counting towards the ranking)
  url         TEXT,
  PRIMARY KEY (tour, week, player_key)
);
CREATE INDEX IF NOT EXISTS ix_rankings_week ON rankings(tour, week, rank);
"""

ATP_JS = r"""async () => {
  const resp = await fetch('/en/rankings/singles?rankRange=1-5000&region=all&dateWeek=Current+Week');
  const t = await resp.text();
  const doc = new DOMParser().parseFromString(t, 'text/html');
  const opt = [...doc.querySelectorAll('select option')].find(o => /^\d{4}\.\d\d\.\d\d$/.test(o.textContent.trim()));
  const week = opt ? opt.textContent.trim().replace(/\./g, '-') : null;
  const num = s => { const n = parseInt(String(s || '').replace(/[^\d-]/g, ''), 10); return isNaN(n) ? null : n; };
  const rows = [];
  for (const tr of doc.querySelectorAll('table.desktop-table tbody tr')) {
    const rk = tr.querySelector('td.rank'); if (!rk) continue;
    const a = tr.querySelector('li.name a');
    const href = a ? a.getAttribute('href') : '';
    const flag = tr.querySelector('use') ? (tr.querySelector('use').getAttribute('href') || '').split('#flag-')[1] : '';
    const mv = tr.querySelector('li.rank span.rank-up, li.rank span.rank-down');
    const rankText = rk.textContent.trim();
    rows.push({
      rank: num(rankText), tied: /T$/.test(rankText) ? 1 : 0,
      key: (href.split('/')[4] || '').toUpperCase(), name: a ? a.textContent.trim() : '',
      country: (flag || '').toUpperCase(), age: num(tr.querySelector('td.age')?.textContent),
      points: num(tr.querySelector('td.points')?.textContent),
      movement: mv ? num(mv.textContent) : 0,
      tournaments: num(tr.querySelector('td.tourns')?.textContent),
      url: href ? 'https://www.atptour.com' + href : ''
    });
  }
  return {week, rows, status: resp.status, title: doc.title, size: t.length};
}"""

WTA_JS = r"""async (at) => {
  const rows = []; let week = null;
  for (let page = 0; page < 40; page++) {
    const r = await fetch(`https://api.wtatennis.com/tennis/players/ranked?metric=SINGLES&type=rankSingles&sort=asc&at=${at}&pageSize=100&page=${page}`);
    if (!r.ok) throw new Error('WTA feed answered ' + r.status);
    const j = await r.json();
    if (!Array.isArray(j) || !j.length) break;
    for (const x of j) {
      const p = x.player || {};
      week = week || (x.rankedAt || '').slice(0, 10);
      rows.push({rank: x.ranking, tied: 0, key: String(p.id || ''), name: p.fullName || `${p.firstName || ''} ${p.lastName || ''}`.trim(),
                 country: p.countryCode || '', birth: p.dateOfBirth || null, points: x.points, movement: x.movement || 0,
                 tournaments: x.tournamentsPlayed,
                 url: p.id ? `https://www.wtatennis.com/players/${p.id}/${(p.fullName || '').toLowerCase().replace(/[^a-z0-9]+/g, '-')}` : ''});
    }
    if (j.length < 100) break;
    await new Promise(r => setTimeout(r, 700 + Math.random() * 600));
  }
  return {week, rows};
}"""


def age_on(birth, on):
    try:
        b = date.fromisoformat(birth[:10])
    except (TypeError, ValueError):
        return None
    return on.year - b.year - ((on.month, on.day) < (b.month, b.day))


def wta_monday(today):
    return date.fromordinal(today.toordinal() - today.weekday())


def save(con, tour, week, rows):
    for r in rows:
        if not r.get("key") or r.get("rank") is None:
            continue
        con.execute("""INSERT INTO rankings VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(tour, week, player_key) DO UPDATE SET rank=excluded.rank, tied=excluded.tied,
                         name=excluded.name, country=excluded.country, age=excluded.age, points=excluded.points,
                         movement=excluded.movement, tournaments=excluded.tournaments, url=excluded.url""",
                    (tour, week, r["rank"], r.get("tied", 0), r["key"], r["name"], r.get("country"), r.get("birth"),
                     r.get("age"), r.get("points"), r.get("movement"), r.get("tournaments"), r.get("url")))
    con.commit()


ATP_HISTORY = ATP_FILE.parent / "atp_rankings_history"     # past weeks, also from the home PC
HISTORY_FROM = date(2026, 1, 5)


def tie_and_age(rows, on):
    counts = {}
    for r in rows:
        counts[r["rank"]] = counts.get(r["rank"], 0) + 1
    for r in rows:
        if r.get("birth") and r.get("age") is None:
            r["age"] = age_on(r["birth"], on)
        r["tied"] = r.get("tied") or (1 if counts.get(r["rank"], 0) > 1 else 0)


def history(con, page, budget_s=3000):
    """Past weekly lists since HISTORY_FROM, so Rk / vRk show the ranking on each match date.
    ATP: files the home PC saved in data/atp_rankings_history/. WTA: the WTA feed, top 2000 per week.
    Weeks already stored are skipped, so this is quick once filled."""
    have = {(t, w) for t, w in con.execute("SELECT DISTINCT tour, week FROM rankings")}
    added = 0
    for f in sorted(ATP_HISTORY.glob("*.json")) if ATP_HISTORY.exists() else []:
        res = json.loads(f.read_text(encoding="utf-8-sig"))
        week = res.get("week") or f.stem
        if ("atp", week) in have or len(res.get("rows") or []) < 100:
            continue
        save(con, "atp", week, res["rows"])
        have.add(("atp", week)); added += 1
    t0 = time.time()
    js = WTA_JS.replace("page < 40", "page < 20")
    opened = False
    d = HISTORY_FROM
    last = wta_monday(date.today())
    while d < last and time.time() - t0 < budget_s:
        if ("wta", d.isoformat()) not in have:
            if not opened:
                page.goto("https://www.wtatennis.com/rankings/singles", wait_until="domcontentloaded", timeout=90000)
                page.wait_for_timeout(4000)
                opened = True
            try:
                res = page.evaluate(js, d.isoformat())
            except Exception as e:
                print(f"WTA history {d}: failed ({e})", flush=True)
                d += timedelta(days=7)
                continue
            week = res.get("week") or d.isoformat()
            if len(res["rows"]) >= 100 and ("wta", week) not in have:
                tie_and_age(res["rows"], date.fromisoformat(week))
                save(con, "wta", week, res["rows"])
                have.add(("wta", week)); added += 1
                print(f"WTA history: {len(res['rows'])} players for {week}", flush=True)
            have.add(("wta", d.isoformat()))
            time.sleep(random.uniform(1.5, 3))
        d += timedelta(days=7)
    if added:
        print(f"rankings history: {added} past weeks added", flush=True)


def export(con, out=DOCS):
    out.mkdir(parents=True, exist_ok=True)
    for tour in ("atp", "wta"):
        weeks = [r[0] for r in con.execute("SELECT DISTINCT week FROM rankings WHERE tour=? ORDER BY week DESC", (tour,))]
        if not weeks:
            continue
        rows = [[r["rank"], r["tied"], r["name"], r["country"] or "", r["age"], r["points"], r["movement"],
                 r["tournaments"], r["url"] or "", r["player_key"]]
                for r in con.execute("SELECT * FROM rankings WHERE tour=? AND week=? ORDER BY rank, name", (tour, weeks[0]))]
        doc = {"tour": tour, "week": weeks[0], "weeks_stored": len(weeks), "updated": db.now(),
               "cols": ["rank", "tied", "name", "country", "age", "points", "move", "tournaments", "url", "key"], "rows": rows}
        (out / f"{tour}.json").write_text(json.dumps(doc, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
        print(f"exported {tour.upper()} rankings {weeks[0]}: {len(rows)} players")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tour", choices=["atp", "wta"], action="append")
    ap.add_argument("--atp-live", action="store_true", help="read atptour.com directly (blocked on cloud servers)")
    args = ap.parse_args()
    tours = args.tour or ["atp", "wta"]
    con = db.connect(DB_FILE)
    con.executescript(SCHEMA)
    failed = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
        ctx = browser.new_context(user_agent=UA, locale="en-US", viewport={"width": 1366, "height": 900})
        page = ctx.new_page()
        for tour in tours:
            try:
                if tour == "atp" and not args.atp_live:
                    if not ATP_FILE.exists():
                        raise RuntimeError("no data/atp_rankings.json yet (the home PC hasn't fetched the ATP rankings)")
                    res = json.loads(ATP_FILE.read_text(encoding="utf-8-sig"))
                    print(f"ATP: read {ATP_FILE.name}, collected {res.get('collected')}", flush=True)
                elif tour == "atp":
                    page.goto("https://www.atptour.com/en/rankings/singles", wait_until="domcontentloaded", timeout=90000)
                    page.wait_for_timeout(4000)
                    print(f"ATP page: {page.title()!r}", flush=True)
                    res = page.evaluate(ATP_JS)
                    print(f"ATP list request: HTTP {res.get('status')}, {res.get('size')} bytes, title {res.get('title')!r}", flush=True)
                else:
                    page.goto("https://www.wtatennis.com/rankings/singles", wait_until="domcontentloaded", timeout=90000)
                    page.wait_for_timeout(4000)
                    res = page.evaluate(WTA_JS, wta_monday(date.today()).isoformat())
                    if not res["rows"]:          # this Monday's list not out yet: take the previous one
                        prev = date.fromordinal(wta_monday(date.today()).toordinal() - 7)
                        res = page.evaluate(WTA_JS, prev.isoformat())
                    on = date.fromisoformat(res["week"]) if res["week"] else date.today()
                    counts = {}
                    for r in res["rows"]:
                        counts[r["rank"]] = counts.get(r["rank"], 0) + 1
                    for r in res["rows"]:
                        r["age"] = age_on(r.get("birth"), on)
                        r["tied"] = 1 if counts.get(r["rank"], 0) > 1 else 0
                rows, week = res["rows"], res["week"]
                if not week or len(rows) < 100:
                    raise RuntimeError(f"only {len(rows)} rows (week {week}) - page layout may have changed or access was blocked")
                save(con, tour, week, rows)
                print(f"{tour.upper()}: {len(rows)} players for {week}", flush=True)
            except Exception as e:
                failed.append(tour)
                print(f"{tour.upper()} rankings failed: {e}", flush=True)
            time.sleep(random.uniform(2, 4))
        try:
            history(con, page)
        except Exception as e:
            print(f"rankings history step failed: {e}", flush=True)
        browser.close()
    export(con)
    if failed and len(failed) == len(tours):
        sys.exit(1)


if __name__ == "__main__":
    main()
