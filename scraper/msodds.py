"""Closing Pinnacle prices for past matches, from the Matchstat Tennis API (GET /tennis/v2/matches/{key}/odds).

One price per bookmaker and match, taken shortly before the start (about the closing line). For Pinnacle
that is the moneyline, a total and a handicap in SETS (2.5 / 3.5 sets, ±1.5 sets; totals from about 2023).
Marathonbet's row, when there is one, has the total and handicap in GAMES. Both are kept.

Stored per season in data/history/odds-<year>.db, table ms_odds, one row per match and bookmaker, prices
turned to our player order (k1 = the match's p1). combine.py copies them in, and match_odds gets them where
OddsPapi (opening and closing lines, recent matches only) has nothing.

    python -m scraper.msodds --years 2026,2025 --minutes 300    # backfill
    python -m scraper.msodds --current                          # matches from the last 14 days
"""
import argparse
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

from .tennisapi import API_PLAYER, Api

ROOT = Path(__file__).resolve().parent.parent
HIST = ROOT / "data" / "history"
WORKERS = 12
TRIES = 2
BOOKS = ("Pinnacle", "Marathonbet")
SCHEMA = """
CREATE TABLE IF NOT EXISTS ms_odds (
  match_id INTEGER, book TEXT, k1 REAL, k2 REAL,
  total REAL, total_unit TEXT, k_over REAL, k_under REAL,
  hcp1 REAL, hcp_unit TEXT, k_hcp1 REAL, k_hcp2 REAL, p1_id INTEGER,
  PRIMARY KEY (match_id, book)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS ms_odds_loaded (match_id INTEGER PRIMARY KEY, ok INTEGER, tries INTEGER) WITHOUT ROWID;
"""


def rows_for(match_id, reply, p1_api, p1_id=None):
    """Reply -> ms_odds rows in our player order. p1_api: the Tennis API id of our p1 (p1_id: our id for it)."""
    out = []
    for o in (reply or {}).get("odds") or [] if isinstance(reply, dict) else []:
        book = o.get("bookmaker")
        if book not in BOOKS or o.get("k1") is None or o.get("k2") is None:
            continue
        flip = str(o.get("id1_o")) != str(p1_api)
        k1, k2 = (o["k2"], o["k1"]) if flip else (o["k1"], o["k2"])
        f1, kf1, kf2 = (o.get("f2"), o.get("kf2"), o.get("kf1")) if flip else (o.get("f1"), o.get("kf1"), o.get("kf2"))
        out.append((match_id, book, k1, k2, o.get("total"), o.get("totalUnit"), o.get("ktb"), o.get("ktm"),
                    f1, o.get("handicapUnit"), kf1, kf2, p1_id))
    return out


def season(api, year, deadline, since=None):
    src = HIST / f"api-{year}.db"
    if not src.exists():
        return
    con = sqlite3.connect(HIST / f"odds-{year}.db")
    con.executescript(SCHEMA)
    if "p1_id" not in [c[1] for c in con.execute("PRAGMA table_info(ms_odds)")]:
        con.execute("ALTER TABLE ms_odds ADD COLUMN p1_id INTEGER")   # files made before it was added
    con.execute("ATTACH DATABASE ? AS a", (str(src),))
    api_of = {}                                       # our player id -> Tennis API id
    for api_id, tour, pid in con.execute("SELECT api_id, tour, player_id FROM a.api_players"):
        api_of[(tour, pid)] = api_id
    q = """SELECT m.match_id, l.live_id, m.p1_id FROM a.matches m JOIN a.match_links l USING(match_id)
           LEFT JOIN ms_odds_loaded d USING(match_id)
           WHERE l.live_id LIKE 'api:%' AND m.winner_id IS NOT NULL
             AND (d.match_id IS NULL OR (d.ok = 0 AND d.tries < ?))"""
    args = [TRIES]
    if since:
        q += " AND l.match_date >= ?"
        args.append(since)
    todo = con.execute(q, args).fetchall()
    print(f"{year}: {len(todo)} matches to look up", flush=True)

    def fetch(item):
        mid, live, p1 = item
        _, tour, key = live.split(":", 2)
        p1_api = api_of.get((tour, p1)) or (p1 - API_PLAYER[tour] if p1 >= API_PLAYER[tour] else None)
        return mid, p1, p1_api, api.get(f"/tennis/v2/matches/{key}/odds")

    done = found = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        for i in range(0, len(todo), 600):
            if time.time() > deadline:
                print(f"{year}: time is up", flush=True)
                break
            for mid, p1, p1_api, reply in pool.map(fetch, todo[i:i + 600]):
                rows = rows_for(mid, reply, p1_api, p1)
                con.executemany("INSERT OR REPLACE INTO ms_odds VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                con.execute("""INSERT INTO ms_odds_loaded VALUES (?,?,1) ON CONFLICT(match_id)
                               DO UPDATE SET ok=excluded.ok, tries=tries+1""", (mid, 1 if rows else 0))
                found += any(r[1] == "Pinnacle" for r in rows)
                done += 1
            con.commit()
            print(f"{year}: {done}/{len(todo)} looked up, {found} with a Pinnacle price, {api.used} requests", flush=True)
    con.commit()
    if since is None:
        con.execute("DETACH DATABASE a")
        con.execute("VACUUM")
    con.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", default="")
    ap.add_argument("--current", action="store_true")
    ap.add_argument("--minutes", type=float, default=300)
    a = ap.parse_args()
    key = os.environ.get("RAPIDAPI_KEY", "").strip()
    if not key:
        raise SystemExit("RAPIDAPI_KEY is missing")
    api = Api(key)
    deadline = time.time() + a.minutes * 60
    if a.current:
        since = (date.today() - timedelta(days=14)).isoformat()
        for y in sorted({date.today().year, (date.today() - timedelta(days=14)).year, (date.today() + timedelta(days=10)).year}):
            season(api, y, deadline, since=since)
    else:
        for y in [int(x) for x in a.years.split(",") if x.strip()]:
            season(api, y, deadline)
    print(f"requests used this run: {api.used}", flush=True)


if __name__ == "__main__":
    main()
