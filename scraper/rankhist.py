"""Weekly ATP and WTA singles rankings for past seasons (top 2,000 each), from Matchstat's Tennis API,
one small file per year: data/history/rankings-<year>.db. Player pages use them for each player's and
opponent's ranking on the day of a match (Rk / vRk).

    python -m scraper.rankhist --years 2025,2024
"""
import argparse
import os
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from .tennisapi import Api

HIST = Path(__file__).resolve().parent.parent / "data" / "history"
SCHEMA = """
CREATE TABLE IF NOT EXISTS rk_players (tour TEXT, api_id INTEGER, name TEXT, country TEXT, PRIMARY KEY (tour, api_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS rk (tour TEXT, week TEXT, api_id INTEGER, rank INTEGER, points INTEGER,
                               PRIMARY KEY (tour, week, api_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS rk_weeks (tour TEXT, asked TEXT, week TEXT, n INTEGER, PRIMARY KEY (tour, asked)) WITHOUT ROWID;
"""
DEPTH = 2000


def mondays(year):
    d = date(year, 1, 1)
    d += timedelta(days=(7 - d.weekday()) % 7)
    while d.year == year:
        yield d
        d += timedelta(days=7)


def season(api, year):
    HIST.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(HIST / f"rankings-{year}.db")
    con.executescript(SCHEMA)
    asked = {(t, a) for t, a in con.execute("SELECT tour, asked FROM rk_weeks")}
    for tour in ("atp", "wta"):
        n_weeks = 0
        for d in mondays(year):
            if (tour, d.isoformat()) in asked or d > date.today():
                continue
            rows, page, week = [], 1, None
            while len(rows) < DEPTH:
                got = api.get(f"/tennis/v2/ranking/{tour}", date=d.isoformat(), group="singles", page=page, limit=500)
                if not isinstance(got, list) or not got:
                    break
                rows += got
                if len(got) < 500:
                    break
                page += 1
            for r in rows:
                p = r.get("player") or {}
                if not p.get("id") or r.get("position") is None:
                    continue
                week = week or (r.get("date") or "")[:10]
                con.execute("INSERT OR REPLACE INTO rk_players VALUES (?,?,?,?)", (tour, p["id"], p.get("name"), p.get("countryAcr")))
                con.execute("INSERT OR REPLACE INTO rk VALUES (?,?,?,?,?)",
                            (tour, (r.get("date") or d.isoformat())[:10], p["id"], r["position"], r.get("pts")))
            con.execute("INSERT OR REPLACE INTO rk_weeks VALUES (?,?,?,?)", (tour, d.isoformat(), week, len(rows)))
            con.commit()
            n_weeks += 1
        print(f"{year} {tour}: {n_weeks} weeks fetched, {api.used} requests used so far", flush=True)
    con.execute("VACUUM")
    con.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", required=True)
    a = ap.parse_args()
    api = Api(os.environ["RAPIDAPI_KEY"].strip())
    for y in [int(x) for x in a.years.split(",") if x.strip()]:
        season(api, y)
    print(f"requests used: {api.used}", flush=True)


if __name__ == "__main__":
    main()
