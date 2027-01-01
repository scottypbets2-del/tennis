"""Full Pinnacle moneyline timelines for the matches in the OddsPapi backfill (for steam-alert studies).

oddshist.py kept only each match's first and last price. This re-reads OddsPapi's free history
(no quota; one call per ~3 seconds) and keeps every price change before the start:
data/oddstime.db, table ml(match_id, p1, start, series) with series = [[time, price p1, price p2], ...]
in the order of `p1` (the same player order as oddspapi-<year>.db's summary). Not a season file: it isn't
downloaded by the 30-minute updates.

    python -m scraper.oddstime --minutes 330        run again to carry on
"""
import argparse
import json
import os
import sqlite3
import time
from pathlib import Path

from . import odds as O

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "oddstime.db"


def series(markets, start, swapped):
    m = markets.get("121")
    if not m:
        return None
    a, b = O._snaps(m, 121), O._snaps(m, 122)
    if not a or not b:
        return None
    ev = sorted([(s["createdAt"], 0, s) for s in a] + [(s["createdAt"], 1, s) for s in b], key=lambda e: e[0])
    cur = [None, None]
    out = []
    for t, side, s in ev:
        if start and t > start:
            break
        cur[side] = s["price"] if s.get("active") else None
        if cur[0] and cur[1]:
            k1, k2 = (cur[1], cur[0]) if swapped else (cur[0], cur[1])
            if out and out[-1][0][:16] == t[:16]:
                out[-1] = [t[:19], k1, k2]          # same minute: keep the latest
            elif not out or out[-1][1:] != [k1, k2]:
                out.append([t[:19], k1, k2])
    return out or None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", default="2026")
    ap.add_argument("--minutes", type=float, default=330)
    a = ap.parse_args()
    key = os.environ.get("ODDSPAPI_KEY", "").strip()
    if not key:
        raise SystemExit("ODDSPAPI_KEY is missing")
    deadline = time.time() + a.minutes * 60
    api = O.Api(key)
    src = sqlite3.connect(ROOT / "data" / "history" / f"oddspapi-{a.year}.db")
    out = sqlite3.connect(OUT)
    out.execute("CREATE TABLE IF NOT EXISTS ml (match_id INTEGER PRIMARY KEY, p1 INTEGER, start TEXT, series TEXT, tries INTEGER DEFAULT 0)")
    done = {r[0] for r in out.execute("SELECT match_id FROM ml WHERE series IS NOT NULL OR tries >= 2")}
    todo = [r for r in src.execute("SELECT match_id, fixture_id, start_time, swapped, odds FROM match_odds"
                                   " WHERE odds IS NOT NULL AND odds != '{}' AND fixture_id IS NOT NULL ORDER BY start_time")
            if r[0] not in done]
    print(f"oddstime: {len(todo)} matches to read ({len(done)} done before)", flush=True)
    n = got = 0
    for mid, fid, start, swapped, raw in todo:
        if time.time() > deadline:
            print("oddstime: time is up, carrying on next run", flush=True)
            break
        p1 = json.loads(raw).get("p1")
        h = api.get("historical-odds", gap=3.2, fixtureId=fid, bookmakers=O.BOOK)
        books = (h or {}).get("bookmakers") or {}
        pin = (books.get(O.BOOK) or books.get("pinnacle") or {}).get("markets") or {}
        st = (start or "").replace(" ", "T")
        s = series(pin, st + ("Z" if st and not st.endswith("Z") else ""), swapped) if pin else None
        out.execute("INSERT INTO ml (match_id, p1, start, series, tries) VALUES (?,?,?,?,1)"
                    " ON CONFLICT(match_id) DO UPDATE SET series=COALESCE(excluded.series, ml.series), tries=ml.tries+1",
                    (mid, p1, start, json.dumps(s, separators=(",", ":")) if s else None))
        n += 1
        got += bool(s)
        if n % 200 == 0:
            out.commit()
            print(f"oddstime: {n}/{len(todo)} read, {got} with a timeline", flush=True)
    out.commit()
    left = len(todo) - n
    print(f"oddstime: {got} timelines this run; {left} matches left", flush=True)
    Path(os.environ.get("GITHUB_OUTPUT", "/dev/null")).open("a").write(f"more={'1' if left else '0'}\n")


if __name__ == "__main__":
    main()
