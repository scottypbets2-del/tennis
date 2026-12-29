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
import re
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
TRIES = int(os.environ.get("PBP_TRIES", "3"))   # a catch-up run raises this to retry matches given up on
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


def parse(match_id, reply, ids, official=None):
    """Tennis API point-by-point reply -> rows for the games table. ids: api id -> our player id.

    Inside a reply, the server numbers, the running game score ("finalScore") and the point scores all
    use one order of the two players, and each game's winner is read from those. Which real player is
    "1" is not reliable in the reply (its names are sometimes the other way round), so both ways are
    tried against the official score: official = (p1, p2, winner, score). Returns [] when neither fits.
    """
    if not isinstance(reply, dict):
        return None
    meta, res = reply.get("meta") or {}, reply.get("result") or {}
    sets = res.get("sets") or []
    if not sets:
        return []
    p = {"1": meta.get("player1") or {}, "2": meta.get("player2") or {}}
    names = {k: norm(v.get("name")) for k, v in p.items()}
    other = {"1": "2", "2": "1"}
    found = []
    for st in sets:
        set_no = st.get("setNumber")
        if set_no is None:
            continue
        prev = (0, 0)
        for g in st.get("games") or []:
            srv = str(g.get("server") or "")
            if srv not in ("1", "2"):
                continue
            tb = 1 if g.get("tiebreak") else 0
            sts = [x for x in (state(q) for q in (g.get("fifteens_content") or "").split(",")) if x is not None]
            m = re.match(r"\s*(\d+)-(\d+)", g.get("finalScore") or "")
            cur = (int(m.group(1)), int(m.group(2))) if m else None
            winner = None
            if cur and not tb:                         # running game score: whose count went up
                d = (cur[0] - prev[0], cur[1] - prev[1])
                winner = "1" if d == (1, 0) else "2" if d == (0, 1) else None
            if tb and cur and cur[0] != cur[1]:        # "6-7(1)"
                winner = "1" if cur[0] > cur[1] else "2"
            if winner is None and sts and sts[-1][0] != sts[-1][1]:   # who led before the last point
                winner = "1" if sts[-1][0] > sts[-1][1] else "2"
            if winner is None:
                w = norm(g.get("winnerName"))
                winner = "1" if w and w == names["1"] else "2" if w and w == names["2"] else None
            prev = cur or prev
            _, seq = game_points(g.get("fifteens_content"), tb, winner)
            sts = sts if sts and sts[0] == (0, 0) else [(0, 0)] + sts
            if not tb:
                CHECK["games"] += 1
                CHECK["agree"] += bp_count(sts, srv) == (g.get("fifteens_content") or "").count("BP")
            pts = "".join("S" if c == srv else "R" for c in seq) if not tb else "".join(seq)
            found.append((int(set_no), int(g.get("gameNumber") or 0), srv, winner,
                          0 if tb else bp_count(sts, srv), tb, pts))

    def build(swap):
        side = {d: ids.get(p[other[d] if swap else d].get("id")) for d in ("1", "2")}
        rows, last = [], {}
        for set_no, gn, srv, winner, bps, tb, pts in found:
            gn = gn or last.get(set_no, 0) + 1
            last[set_no] = gn
            rows.append((match_id, set_no, gn, side[srv], side[other[srv]],
                         None if winner is None else int(winner == srv), bps, tb, pts))
        return rows

    if official is None:
        return build(False)
    for swap in (False, True):
        rows = build(swap)
        if agrees(rows, *official):
            return rows
    return []


def agrees(rows, p1, p2, winner, score):
    """Do the games each player won, set by set, agree with the official score? The feed often leaves
    out the last game of a set, so one game missing per set is fine; anything else means the record
    is unreliable (or the players are the wrong way round)."""
    if winner not in (p1, p2) or not score:
        return False
    loser = p2 if winner == p1 else p1
    parts = score.split()
    sets = [m for m in (re.match(r"^(\d+)-(\d+)", x) for x in parts) if m]
    ret = any(x.upper() in ("RET", "DEF", "ABD") for x in parts)
    checked = 0
    for i, m in enumerate(sets, 1):
        if ret and i == len(sets):
            continue
        won = {p1: 0, p2: 0}
        for r in rows:
            if r[1] == i and r[5] is not None and r[3] in won and r[4] in won:
                won[r[3] if r[5] else r[4]] += 1
        dw, dl = won[winner] - int(m.group(1)), won[loser] - int(m.group(2))
        if dw > 0 or dl > 0 or dw + dl < -1:
            return False
        checked += 1
    return checked > 0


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
    q = """SELECT m.match_id, l.live_id, m.p1_id, m.p2_id, m.winner_id, m.score FROM a.matches m JOIN a.match_links l USING(match_id)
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
        mid, live = item[:2]
        parts = live.split(":", 2)
        tour = parts[1] if len(parts) == 3 else "atp"
        key = parts[2].split("-") if len(parts) == 3 else []
        if len(key) != 4:
            return mid, tour, None
        return mid, tour, api.get("/tennis/v2/extend/api/event/pbp/" + "/".join(key))

    done = found = rejected = 0
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with ThreadPoolExecutor(WORKERS) as pool:
        for i in range(0, len(todo), 600):
            if time.time() > deadline:
                print(f"{year}: time is up", flush=True)
                break
            info = {r[0]: r[2:] for r in todo[i:i + 600]}
            for mid, tour, reply in pool.map(fetch, todo[i:i + 600]):
                tmap = ids.get(tour, {})
                rows = parse(mid, reply, {k: tmap.get(k, API_PLAYER.get(tour, 0) + k) for k in _ids(reply)}, info[mid])
                if not rows and isinstance(reply, dict) and (reply.get("result") or {}).get("sets"):
                    rejected += 1
                ok = 1 if rows else 0
                if rows:
                    con.execute("DELETE FROM games WHERE match_id=?", (mid,))
                    con.executemany("INSERT OR REPLACE INTO games VALUES (?,?,?,?,?,?,?,?,?)", rows)
                    found += 1
                con.execute("""INSERT INTO pbp_loaded VALUES (?,?,1,?) ON CONFLICT(match_id) DO UPDATE
                               SET ok=excluded.ok, tries=tries+1, loaded_at=excluded.loaded_at""", (mid, ok, stamp))
                done += 1
            con.commit()
            print(f"{year}: {done}/{len(todo)} fetched, {found} with point-by-point "
                  f"({rejected} left out: games disagree with the score), {api.used} requests", flush=True)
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
        for y in sorted({date.today().year, (date.today() - timedelta(days=14)).year, (date.today() + timedelta(days=10)).year}):
            season(api, y, deadline, since=since)
    else:
        for y in [int(x) for x in a.years.split(",") if x.strip()]:
            season(api, y, deadline)
    print(f"requests used this run: {api.used}", flush=True)


if __name__ == "__main__":
    main()
