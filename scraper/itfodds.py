"""Closing odds for ITF matches, from the Matchstat Tennis API.

Our ITF draws come from the ITF itself; the Tennis API has the same events under its own ids. For each
ITF event in its calendar we find ours (same M/W prize level, same city, same week), load its draw, and
link each finished match to ours by the two players' names. Then, as scraper/msodds.py does for the
tours, we ask for each linked match's odds: Pinnacle's and Marathonbet's closing prices.

The draws also carry each match's statistics (aces, serve and return points ...), kept as stats_wide.

Stored per season in data/history/itfodds-<year>.db:
  itf_events   Tennis API event -> our tournament, and whether its draw is done
  itf_links    our ITF match id -> the Tennis API match key, and the API id of our p1
  ms_odds      as in odds-<year>.db (prices in our player order); combine.py reads both

    python -m scraper.itfodds --years 2026,2025 --minutes 300    # backfill
    python -m scraper.itfodds --current                          # this week's and last week's events
"""
import argparse
import os
import re
import sqlite3
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

from .msodds import SCHEMA as ODDS_SCHEMA, TRIES, WORKERS, rows_for
from .tennisapi import EXTRA as API_EXTRA, WIDE, Api, stats_rows

ROOT = Path(__file__).resolve().parent.parent
HIST = ROOT / "data" / "history"
LIVE = ROOT / "data" / "tennis.db"
SCHEMA = ODDS_SCHEMA + """
CREATE TABLE IF NOT EXISTS itf_events (tour TEXT, api_tid INTEGER, our_key TEXT, links INTEGER, complete INTEGER,
  PRIMARY KEY (tour, api_tid)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS itf_links (match_id INTEGER PRIMARY KEY, tour TEXT, mkey TEXT, p1_api TEXT) WITHOUT ROWID;
""" + API_EXTRA.split("CREATE TABLE IF NOT EXISTS api_loaded")[0]      # stats_wide: the draws' match statistics
RESERVE = 150_000                                  # stop backfilling below this many requests left this month
LEVEL = re.compile(r"^([MW])(\d+)")
SKIP = {"jr", "jnr", "de", "del", "la", "le", "di", "da", "van", "von", "der", "dos", "das"}


def words(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return [w for w in re.sub(r"[^a-z ]+", " ", s).split() if w]


def last(name):
    w = words(name)
    return w[-1] if w else ""


def tokens(name):
    return {w for w in words(name) if len(w) >= 3 and w not in SKIP}


def city_of(api_name):
    """'M25+H Palma Del Rio 1' -> {'palma', 'rio'}; 'W15 Tabarka 16' -> {'tabarka'}."""
    rest = re.sub(r"^[MW]\d+\S*\s*", "", api_name.split(" - ")[-1])
    return tokens(re.sub(r"\s+\d+$", "", rest))


def our_itf(year):
    """Our ITF tournaments starting in this season, and their finished matches with player names."""
    srcs = [f for f in (HIST / f"itf-{year}.db", LIVE) if f.exists()]
    ts, ms = {}, {}
    for f in srcs:
        c = sqlite3.connect(f)
        names = dict(c.execute("SELECT player_id, name FROM players"))
        for k, name, cat, city, start in c.execute(
                """SELECT tournament_key, name, category, city, start_date FROM tournaments
                   WHERE (tournament_key LIKE 'M-ITF-%' OR tournament_key LIKE 'W-ITF-%') AND start_date >= ? AND start_date < ?""",
                (f"{year - 1}-12-25", f"{year + 1}-01-05")):
            if k in ts:
                continue
            m = LEVEL.match(cat or name or "")
            ts[k] = {"key": k, "g": k[0], "lvl": m.group(2) if m else None, "city": tokens(city) | tokens(re.sub(LEVEL, "", name or "")),
                     "start": date.fromisoformat(start)}
            ms[k] = [(mid, names.get(p1, ""), names.get(p2, ""), p1, p2) for mid, p1, p2 in c.execute(
                "SELECT match_id, p1_id, p2_id FROM matches WHERE tournament_key=? AND status='PC' AND p1_id IS NOT NULL AND p2_id IS NOT NULL", (k,))]
        c.close()
    return ts, ms


def find_tournament(ts, g, api_name, start):
    m = LEVEL.match(api_name)
    if not m or m.group(1) != g:
        return None
    lvl, city = m.group(2), city_of(api_name)
    cand = [t for t in ts.values() if t["g"] == g and abs((t["start"] - start).days) <= 6 and city & t["city"]]
    if len(cand) > 1:
        cand = [t for t in cand if t["lvl"] == lvl]
    if len(cand) > 1:
        cand = [t for t in cand if abs((t["start"] - start).days) <= 2]
    return cand[0]["key"] if len(cand) == 1 else None


def link_draw(doc, ours, tid):
    """Finished draw rows -> [(our match id, api match key, api id of our p1)], and their statistics as
    stats_wide rows for our players."""
    data = (doc or {}).get("data", doc) or {}
    rows = [r for r in (data.get("singles") or []) + (data.get("qualifying") or [])
            if isinstance(r, dict) and (r.get("result") or "").strip() and (r.get("player1") or {}).get("name")
            and (r.get("player2") or {}).get("name")]
    by_last = {}
    for o in ours:
        by_last.setdefault(frozenset((last(o[1]), last(o[2]))), []).append(o)
    used, out, stats = set(), [], []
    for r in rows:
        a, b = r["player1"]["name"], r["player2"]["name"]
        hits = [o for o in by_last.get(frozenset((last(a), last(b))), []) if o[0] not in used]
        if len(hits) != 1:                            # names written differently: any shared name part, both sides
            ta, tb = tokens(a), tokens(b)
            hits = [o for o in ours if o[0] not in used and
                    ((ta & tokens(o[1]) and tb & tokens(o[2])) or (ta & tokens(o[2]) and tb & tokens(o[1])))]
        if len(hits) != 1:
            continue
        mid, n1, n2, p1, p2 = hits[0]
        used.add(mid)
        ta, tb, t1, t2 = tokens(a), tokens(b), tokens(n1), tokens(n2)
        keep = len(ta & t1) + len(tb & t2) + 2 * (last(a) == last(n1)) + 2 * (last(b) == last(n2))
        swap = len(ta & t2) + len(tb & t1) + 2 * (last(a) == last(n2)) + 2 * (last(b) == last(n1))
        if keep == swap:
            continue                                  # can't tell who is who: leave it out
        same = keep > swap
        p1_api = r.get("player1Id") if same else r.get("player2Id")
        key = r.get("matchKey") or f"{r.get('player1Id')}-{r.get('player2Id')}-{tid}-{r.get('roundId')}"
        if p1_api is not None:
            out.append((mid, key, str(p1_api)))
        sa, sb = (r.get("player1") or {}).get("stats"), (r.get("player2") or {}).get("stats")
        if sa and sb:
            mine, theirs = (sa, sb) if same else (sb, sa)        # mine: our p1's figures
            for pid, me, opp in ((p1, mine, theirs), (p2, theirs, mine)):
                st = stats_rows(me, opp)
                if st:
                    stats.append((mid, pid, *[st.get(k) for k in WIDE]))
    return out, stats


def season(api, year, deadline, current=False):
    ts, ms = our_itf(year)
    if not ts:
        print(f"{year}: no ITF tournaments of ours", flush=True)
        return
    HIST.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(HIST / f"itfodds-{year}.db")
    con.executescript(SCHEMA)
    if "stats" not in [c[1] for c in con.execute("PRAGMA table_info(itf_events)")]:
        con.execute("ALTER TABLE itf_events ADD COLUMN stats INTEGER")   # loaded before statistics were kept
    done = {(t, i) for t, i in con.execute("SELECT tour, api_tid FROM itf_events WHERE complete=1 AND stats=1")}
    today = date.today()
    events = []
    for tour, g in (("atp", "M"), ("wta", "W")):
        cal = (api.get(f"/tennis/v2/{tour}/tournament/calendar/{year}") or {}).get("data") or []
        for t in cal:
            name, start = t.get("name") or "", str(t.get("date") or "")[:10]
            if not LEVEL.match(name) or not start or (tour, t["id"]) in done:
                continue
            sd = date.fromisoformat(start)
            if sd > today or (current and sd < today - timedelta(days=9)):
                continue
            key = find_tournament(ts, g, name, sd)
            if key:
                events.append((tour, t["id"], key, sd))
    print(f"{year}: {len(events)} ITF events to load ({len(ts)} of ours this season)", flush=True)

    def draw(e):
        tour, tid, key, sd = e
        return e, api.get(f"/tennis/v2/tournament/{tour}/{tid}/{year}/draws", includeAll="true", fullBracket="true")

    linked = with_stats = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        for i in range(0, len(events), 120):
            if time.time() > deadline:
                print(f"{year}: time is up (draws)", flush=True)
                break
            for (tour, tid, key, sd), doc in pool.map(draw, events[i:i + 120]):
                if doc is None:
                    continue
                links, stats = link_draw(doc, ms.get(key, []), tid)
                con.executemany("INSERT OR REPLACE INTO itf_links VALUES (?,?,?,?)", [(m, tour, k, p) for m, k, p in links])
                con.executemany("INSERT OR REPLACE INTO stats_wide VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", stats)
                con.execute("INSERT OR REPLACE INTO itf_events VALUES (?,?,?,?,?,?)",
                            (tour, tid, key, len(links), 1 if sd < today - timedelta(days=9) else 0, 1))
                linked += len(links)
                with_stats += len(stats) // 2
            con.commit()
            print(f"{year}: draws {min(i + 120, len(events))}/{len(events)}, {linked} matches linked, {with_stats} with statistics, {api.used} requests", flush=True)

    todo = con.execute("""SELECT l.match_id, l.tour, l.mkey, l.p1_api FROM itf_links l LEFT JOIN ms_odds_loaded d USING(match_id)
                          WHERE d.match_id IS NULL OR (d.ok = 0 AND d.tries < ?)""", (TRIES,)).fetchall()
    p1 = {m[0]: m[3] for k in ms for m in ms[k]}
    print(f"{year}: {len(todo)} matches to look up", flush=True)

    def odds(item):
        mid, tour, key, p1_api = item
        return mid, p1_api, api.get(f"/tennis/v2/matches/{key}/odds")

    n = pin = mar = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        for i in range(0, len(todo), 600):
            if time.time() > deadline:
                print(f"{year}: time is up (odds)", flush=True)
                break
            if api.remaining is not None and api.remaining < RESERVE:
                print(f"{year}: stopping, {api.remaining} requests left this month", flush=True)
                break
            for mid, p1_api, reply in pool.map(odds, todo[i:i + 600]):
                rows = rows_for(mid, reply, p1_api, p1.get(mid))
                con.executemany("INSERT OR REPLACE INTO ms_odds VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                con.execute("""INSERT INTO ms_odds_loaded VALUES (?,?,1) ON CONFLICT(match_id)
                               DO UPDATE SET ok=excluded.ok, tries=tries+1""", (mid, 1 if rows else 0))
                pin += any(r[1] == "Pinnacle" for r in rows)
                mar += any(r[1] == "Marathonbet" for r in rows)
                n += 1
            con.commit()
            print(f"{year}: {n}/{len(todo)} looked up, {pin} Pinnacle, {mar} Marathonbet, {api.used} requests", flush=True)
    if not current:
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
        for y in sorted({date.today().year, (date.today() - timedelta(days=14)).year, (date.today() + timedelta(days=10)).year}):   # next season's calendar from late December
            season(api, y, deadline, current=True)
    else:
        for y in [int(x) for x in a.years.split(",") if x.strip()]:
            season(api, y, deadline)
    print(f"requests used this run: {api.used}; left this month: {api.remaining}", flush=True)


if __name__ == "__main__":
    main()
