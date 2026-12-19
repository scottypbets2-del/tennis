"""One-time backfill of OddsPapi's Pinnacle history (opening / closing moneyline, total games, handicap)
for this season's finished matches. OddsPapi keeps history from January 2026, and historical odds are free
(no request quota; one call per 3 seconds). Linking needs the fixture lists, a few hundred quota requests.

Works on a copy of the live database (so the 30-minute updates aren't disturbed) and keeps its results in
data/history/oddspapi-<year>.db (table match_odds, same columns as the live one); combine.py reads it.

    python -m scraper.oddshist --since 2026-01-01 --minutes 330
Tour and Challenger matches go first, then ITF. Run it again to carry on where it stopped.
"""
import argparse
import json
import os
import shutil
import sqlite3
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import odds as O

ROOT = Path(__file__).resolve().parent.parent
LIVE = ROOT / "data" / "tennis.db"
WINDOW = 3                          # days of fixtures per request


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-01-01")
    ap.add_argument("--minutes", type=float, default=330)
    a = ap.parse_args()
    key = os.environ.get("ODDSPAPI_KEY", "").strip()
    if not key:
        raise SystemExit("ODDSPAPI_KEY is missing")
    deadline = time.time() + a.minutes * 60
    api = O.Api(key)
    since = date.fromisoformat(a.since)
    out = ROOT / "data" / "history" / f"oddspapi-{since.year}.db"
    keep = sqlite3.connect(out)
    keep.executescript(O.SCHEMA + "CREATE TABLE IF NOT EXISTS windows (start TEXT PRIMARY KEY, fixtures INTEGER, linked INTEGER);")

    tmp = Path(tempfile.mkdtemp()) / "work.db"
    shutil.copy(LIVE, tmp)
    con = sqlite3.connect(tmp)
    con.executescript(O.SCHEMA)
    con.commit()
    con.execute("ATTACH DATABASE ? AS k", (str(out),))     # carry over earlier progress
    con.execute("INSERT OR REPLACE INTO match_odds SELECT * FROM k.match_odds")
    con.commit()
    con.execute("DETACH DATABASE k")
    try:
        mk = json.loads(O.MARKETS.read_text())
    except (OSError, ValueError):
        mk = {}

    # 1. link: fixture lists, a few days at a time, every window once
    done = {r[0] for r in keep.execute("SELECT start FROM windows")}
    d, end = since, datetime.now(timezone.utc).date() - timedelta(days=1)
    while d <= end and time.time() < deadline:
        if d.isoformat() not in done:
            to = min(d + timedelta(days=WINDOW - 1), end)
            fx = api.get("fixtures", sportId=12, **{"from": d.isoformat(), "to": to.isoformat()})
            if fx is None:
                print(f"oddshist: no fixture list for {d}, will retry next run", flush=True)
            else:
                fx = [f for f in fx if O.wanted(f) and f.get("statusId") == 2]
                before = con.execute("SELECT COUNT(*) FROM match_odds WHERE fixture_id IS NOT NULL").fetchone()[0]
                O.link_fixtures(con, fx, {})
                after = con.execute("SELECT COUNT(*) FROM match_odds WHERE fixture_id IS NOT NULL").fetchone()[0]
                keep.execute("INSERT OR REPLACE INTO windows VALUES (?,?,?)", (d.isoformat(), len(fx), after - before))
                keep.commit()
        d += timedelta(days=WINDOW)
    con.commit()

    # 2. price histories: tour / Challenger matches (in the Tennis API files) first, then ITF
    api_ids = set()
    for f in O.recent_api_dbs():
        with sqlite3.connect(f"file:{f}?mode=ro", uri=True) as c:
            api_ids |= {r[0] for r in c.execute("SELECT match_id FROM matches")}
    todo = con.execute("""SELECT match_id, fixture_id, start_time, swapped FROM match_odds
                          WHERE odds IS NULL AND tries < ? AND fx_status = 2 AND start_time >= ?""",
                       (O.TRIES, since.isoformat())).fetchall()
    todo.sort(key=lambda r: (r[0] not in api_ids, r[2] or ""), reverse=False)
    print(f"oddshist: {len(todo)} finished matches to look up ({sum(r[0] in api_ids for r in todo)} tour / Challenger)", flush=True)
    now = datetime.now(timezone.utc)
    got = n = 0
    for row in todo:
        if time.time() > deadline:
            print("oddshist: time is up, carrying on next run", flush=True)
            break
        got += O.fetch_one(api, con, mk, row, now)
        n += 1
        if n % 200 == 0:
            con.commit()
            print(f"oddshist: {n}/{len(todo)} looked up, {got} with Pinnacle lines", flush=True)
    con.commit()

    # 3. keep the results
    con.execute("ATTACH DATABASE ? AS k", (str(out),))
    con.execute("INSERT OR REPLACE INTO k.match_odds SELECT * FROM match_odds WHERE fixture_id IS NOT NULL")
    con.commit()
    left = con.execute("""SELECT COUNT(*) FROM match_odds WHERE odds IS NULL AND tries < ? AND fx_status = 2 AND start_time >= ?""",
                       (O.TRIES, since.isoformat())).fetchone()[0]
    windows_left = sum(1 for i in range(0, (end - since).days + 1, WINDOW)
                       if (since + timedelta(days=i)).isoformat() not in {r[0] for r in keep.execute("SELECT start FROM windows")})
    print(f"oddshist: {got} matches got Pinnacle lines this run; {left} matches and {windows_left} fixture windows left", flush=True)
    Path(os.environ.get("GITHUB_OUTPUT", "/dev/null")).open("a").write(f"more={'1' if left or windows_left else '0'}\n")


if __name__ == "__main__":
    main()
