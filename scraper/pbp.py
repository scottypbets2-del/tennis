"""Point-by-point (game by game) records for the Tennis API matches (ATP Challenger, ATP Tour, WTA),
from Matchstat's Tennis API, one file per season: data/history/pbp-<year>.db.

GET /tennis/v2/extend/api/event/pbp/{player1}/{player2}/{tournament}/{round} gives every game with its
server, winner and the score before each point ("0:0, 15:0, 15:15, 15:40 BP, 30:40 BP"; player 1 first).
Each game becomes a row of the `games` table (same layout as the ITF live-scoring games), and the
missed-break-chance follow-ups (MBC-H, SBP-B) are rebuilt from them, so the site's splits and
Recent results get these columns for every level.

    python -m scraper.pbp --years 2026,2025 --minutes 300     # backfill (skips matches already done)
    python -m scraper.pbp --current                           # matches from the last 14 days (hourly)
"""
import argparse
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import games
from .tennisapi import API_PLAYER, Api, norm

ROOT = Path(__file__).resolve().parent.parent
HIST = ROOT / "data" / "history"
WORKERS = 12
TRIES = 3
EXTRA = """
CREATE TABLE IF NOT EXISTS pbp_loaded (
  match_id INTEGER PRIMARY KEY, ok INTEGER, tries INTEGER, loaded_at TEXT
) WITHOUT ROWID;
"""
CHECK = {"games": 0, "agree": 0}     # our break-point count vs the feed's own "BP" marks
VAL = {"0": 0, "15": 1, "30": 2, "40": 3, "A": 4, "AD": 4}


def state(s):
    """'15:40 BP' / '*0:1' / '0:3*' -> (1, 3); None if unreadable."""
    s = s.replace("BP", "").replace("*", "").strip()
    if ":" not in s:
        return None
    a, b = (x.strip().upper() for x in s.split(":", 1))
    try:
        return (VAL[a] if a in VAL else int(a)), (VAL[b] if b in VAL else int(b))
    except ValueError:
        return None


def game_points(content, tiebreak, winner):
    """Score states -> sequence of '1' / '2' (who won each point). The last point goes to the game's winner."""
    sts = [x for x in (state(p) for p in (content or "").split(",")) if x is not None]
    if not sts or sts[0] != (0, 0):
        sts.insert(0, (0, 0))
    seq = []
    for (a, b), (c, d) in zip(sts, sts[1:]):
        if not tiebreak and (a, b) in ((4, 3), (3, 4)) and (c, d) == (3, 3):      # advantage lost
            seq.append("2" if a == 4 else "1")
            continue
        da, db_ = c - a, d - b
        if da > 0 and db_ <= 0:
            seq.extend("1" * da)
        elif db_ > 0 and da <= 0:
            seq.extend("2" * db_)
        elif da > 0 and db_ > 0:                   # a point is missing from the feed: keep both, order unknown
            seq.extend("1" * da + "2" * db_)
    if winner in ("1", "2"):
        seq.append(winner)
    return sts, seq


def bp_count(sts, server):
    """Points played with the returner one point from the game (break points)."""
    n = 0
    for a, b in sts:
        sv, rt = (a, b) if server == "1" else (b, a)
        if (rt == 3 and sv < 3) or rt == 4:
            n += 1
    return n


def parse(match_id, reply, ids):
    """Tennis API point-by-point reply -> rows for the games table. ids: api id -> our player id."""
    if not isinstance(reply, dict):
        return None
    meta, res = reply.get("meta") or {}, reply.get("result") or {}
    sets = res.get("sets") or []
    if not sets:
        return []
    p = {"1": meta.get("player1") or {}, "2": meta.get("player2") or {}}
    side = {k: ids.get(v.get("id")) for k, v in p.items()}
    names = {k: norm(v.get("name")) for k, v in p.items()}
    rows = []
    for st in sets:
        set_no = st.get("setNumber")
        prev = (0, 0)
        for g in st.get("games") or []:
            srv = str(g.get("server") or "")
            if srv not in ("1", "2") or set_no is None:
                continue
            tb = 1 if g.get("tiebreak") else 0
            w = norm(g.get("winnerName"))
            winner = "1" if w and w == names["1"] else "2" if w and w == names["2"] else None
            fs = (g.get("finalScore") or "").split("(")[0].split("-")
            try:
                cur = (int(fs[0]), int(fs[1]))
            except (ValueError, IndexError):
                cur = None
            if winner is None and cur:
                winner = "1" if cur[0] > prev[0] else "2" if cur[1] > prev[1] else None
            if tb and winner is None and cur:          # "6-7(1)": the set score says who took the tiebreak
                winner = "1" if cur[0] > cur[1] else "2"
            prev = cur or prev
            sts, seq = game_points(g.get("fifteens_content"), tb, winner)
            ret = "2" if srv == "1" else "1"
            if not tb:
                CHECK["games"] += 1
                CHECK["agree"] += bp_count(sts, srv) == (g.get("fifteens_content") or "").count("BP")
            pts = "".join("S" if c == srv else "R" for c in seq) if not tb else "".join(seq)
            rows.append((match_id, int(set_no), int(g.get("gameNumber") or len(rows) + 1), side[srv], side[ret],
                         None if winner is None else int(winner == srv), 0 if tb else bp_count(sts, srv), tb, pts))
    return rows


def open_season(year):
    api_db = HIST / f"api-{year}.db"
    if not api_db.exists():
        return None, None
    con = sqlite3.connect(HIST / f"pbp-{year}.db")
    con.executescript(games.SCHEMA.replace("REFERENCES matches(match_id)", "").replace("REFERENCES players(player_id)", ""))
    con.executescript(EXTRA)
    con.execute("ATTACH DATABASE ? AS a", (str(api_db),))
    return con, api_db


def season(api, year, deadline, since=None):
    con, _ = open_season(year)
    if con is None:
        return 0
    ids = {"atp": {}, "wta": {}}
    for api_id, tour, pid in con.execute("SELECT api_id, tour, player_id FROM a.api_players"):
        ids.setdefault(tour, {})[api_id] = pid
    q = """SELECT m.match_id, l.live_id FROM a.matches m JOIN a.match_links l USING(match_id)
           LEFT JOIN pbp_loaded p USING(match_id)
           WHERE l.live_id LIKE 'api:%' AND m.winner_id IS NOT NULL
             AND COALESCE(m.result_note, '') NOT IN ('WO', 'W/O') AND COALESCE(m.score, '') NOT LIKE '%W/O%'
             AND (p.match_id IS NULL OR (p.ok = 0 AND p.tries < ?))"""
    args = [TRIES]
    if since:
        q += " AND l.match_date >= ?"
        args.append(since)
    todo = con.execute(q + " ORDER BY l.match_date DESC", args).fetchall()
    print(f"{year}: {len(todo)} matches to fetch", flush=True)

    def fetch(item):
        mid, live = item
        parts = live.split(":", 2)
        tour = parts[1] if len(parts) == 3 else "atp"
        key = parts[2].split("-") if len(parts) == 3 else []
        if len(key) != 4:
            return mid, tour, None
        return mid, tour, api.get("/tennis/v2/extend/api/event/pbp/" + "/".join(key))

    done = found = 0
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with ThreadPoolExecutor(WORKERS) as pool:
        for i in range(0, len(todo), 600):
            if time.time() > deadline:
                print(f"{year}: time is up", flush=True)
                break
            for mid, tour, reply in pool.map(fetch, todo[i:i + 600]):
                tmap = ids.get(tour, {})
                rows = parse(mid, reply, {k: tmap.get(k, API_PLAYER.get(tour, 0) + k) for k in _ids(reply)})
                ok = 1 if rows else 0
                if rows:
                    con.execute("DELETE FROM games WHERE match_id=?", (mid,))
                    con.executemany("INSERT OR REPLACE INTO games VALUES (?,?,?,?,?,?,?,?,?)", rows)
                    found += 1
                con.execute("""INSERT INTO pbp_loaded VALUES (?,?,1,?) ON CONFLICT(match_id) DO UPDATE
                               SET ok=excluded.ok, tries=tries+1, loaded_at=excluded.loaded_at""", (mid, ok, stamp))
                done += 1
            con.commit()
            print(f"{year}: {done}/{len(todo)} fetched, {found} with point-by-point, {api.used} requests", flush=True)
    n = games.compute_followups(con)
    if since is None:
        con.execute("VACUUM")
    con.close()
    print(f"{year}: {n} missed-break-chance follow-ups; break points agree with the feed's marks in "
          f"{CHECK['agree']} of {CHECK['games']} games", flush=True)
    return done


def _ids(reply):
    meta = (reply or {}).get("meta") or {} if isinstance(reply, dict) else {}
    return [x for x in ((meta.get("player1") or {}).get("id"), (meta.get("player2") or {}).get("id")) if isinstance(x, int)]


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
        for y in sorted({date.today().year, (date.today() - timedelta(days=14)).year}):
            season(api, y, deadline, since=since)
    else:
        for y in [int(x) for x in a.years.split(",") if x.strip()]:
            season(api, y, deadline)
    print(f"requests used this run: {api.used}", flush=True)


if __name__ == "__main__":
    main()
