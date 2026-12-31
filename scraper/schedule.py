"""This week's tournaments and the day-by-day schedule for the home page: docs/schedule.json.

Tournaments come from our own draws (every tour). Start times come from the Matchstat Tennis API's fixtures
(GET /tennis/v2/{atp|wta}/fixtures/{day}: start time, players, seeds, round), fetched for today and
tomorrow; ITF events there are named through the API's calendar and matched to ours by name and week.
Each scheduled match is tied to our draw where we can find it, so finished matches carry the score.

    python -m scraper.schedule            # fetch and write docs/schedule.json (needs RAPIDAPI_KEY)
"""
import json
import os
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .players import norm, rankings_lookup

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "schedule.json"
HIST = ROOT / "data" / "history"
TAB = {"M": "itf-men", "W": "itf-women", "C": "challenger", "A": "atp", "T": "wta"}
GROUP = {"A": "ATP", "C": "ATP Challenger", "M": "ITF Men", "T": "WTA", "W": "ITF Women"}
ROUNDS = ["Qualifying round 1", "Qualifying round 2", "Qualifying round 3", "Qualifying final",
          "Round of 128", "Round of 64", "Round of 32", "Round of 16", "Quarterfinals", "Semifinals", "Final"]


def fetch(api, days):
    """Fixtures for these days and this season's calendars (for ITF tournament names)."""
    out = {"fixtures": {}, "calendar": {}}
    for tour in ("atp", "wta"):
        for d in days:
            rows, page = [], 1
            while page <= 10:
                r = api.get(f"/tennis/v2/{tour}/fixtures/{d}", pageNo=page, pageSize=100) or {}
                rows += r.get("data") or []
                if not r.get("hasNextPage"):
                    break
                page += 1
            out["fixtures"][f"{tour}/{d}"] = rows
        years = sorted({d[:4] for d in days} | {str(int(d[:4]) + 1) for d in days if d[5:] >= "12-15"})   # late December: next season too
        out["calendar"][tour] = [x for y in years for x in ((api.get(f"/tennis/v2/{tour}/tournament/calendar/{y}") or {}).get("data") or [])]
    return out


def _price(market, outcome):
    p = (((market.get("outcomes") or {}).get(str(outcome)) or {}).get("players") or {}).get("0") or {}
    return p.get("price") if p.get("active") else None


def _small_copy(con, keys):
    """An in-memory database holding only these tournaments' matches and players, so matching OddsPapi's
    fixtures to ours doesn't go through every match of ten seasons."""
    from .odds import SCHEMA as ODDS_SCHEMA
    mem = sqlite3.connect(":memory:")
    for t in ("tournaments", "players", "matches"):
        mem.execute(con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()[0])
    mem.executescript(ODDS_SCHEMA)
    q = ",".join("?" * len(keys))
    for t, where in (("tournaments", f"tournament_key IN ({q})"), ("matches", f"tournament_key IN ({q})"),
                     ("players", f"player_id IN (SELECT p1_id FROM matches WHERE tournament_key IN ({q}) UNION "
                                 f"SELECT p2_id FROM matches WHERE tournament_key IN ({q}))")):
        args = keys * (2 if t == "players" else 1)
        rows = con.execute(f"SELECT * FROM {t} WHERE {where}", args).fetchall()
        if rows:
            mem.executemany(f"INSERT OR IGNORE INTO {t} VALUES ({','.join('?' * len(rows[0]))})", rows)
    mem.commit()
    return mem


def pinnacle_now(con, today):
    """Pinnacle's current moneyline and main total-games line for upcoming matches (OddsPapi), keyed by our
    match id: {"ml": [p1, p2], "tot": [line, over, under]} in the match's p1/p2 order. {} without a key."""
    key = os.environ.get("ODDSPAPI_KEY", "").strip()
    if not key:
        return {}
    from .odds import BOOK, MARKETS, Api as OddsApi, link_fixtures, wanted
    api = OddsApi(key)
    fx = api.get("fixtures", sportId=12, **{"from": today.isoformat(), "to": (today + timedelta(days=2)).isoformat()}) or []
    up = [f for f in fx if f.get("statusId") == 0 and wanted(f)]
    if not up:
        return {}
    keys = [t["key"] for t in active(con, today)]
    con = _small_copy(con, keys)                   # this week's matches only
    from . import odds as odds_mod
    keep, odds_mod.recent_api_dbs = odds_mod.recent_api_dbs, lambda now=None: []   # this week's matches are all in the copy
    try:
        link_fixtures(con, up, {})                 # our match for each fixture
    finally:
        odds_mod.recent_api_dbs = keep
    fids = {f["fixtureId"] for f in up}
    ours = {fid: (mid, sw) for mid, fid, sw in con.execute("SELECT match_id, fixture_id, swapped FROM match_odds WHERE fixture_id IS NOT NULL")
            if fid in fids}
    try:
        mk = json.loads(MARKETS.read_text())
    except (OSError, ValueError):
        mk = {}
    totals = {mid: float(i["handicap"]) for mid, i in mk.items() if i.get("marketType") == "totals-games"
              and i.get("period") == "result" and "Participant" not in (i.get("marketName") or "") and i.get("handicap") is not None}
    out = {}
    tids = sorted({f["tournamentId"] for f in up if f["fixtureId"] in ours})
    for i in range(0, len(tids), 5):                 # OddsPapi takes at most 5 tournaments per request
        rows = api.get("odds-by-tournaments", gap=1.0, bookmaker=BOOK, tournamentIds=",".join(map(str, tids[i:i + 5]))) or []
        for f in rows if isinstance(rows, list) else []:
            hit = ours.get(f.get("fixtureId"))
            books = f.get("bookmakerOdds") or {}
            markets = ((books.get(BOOK) or books.get("pinnacle") or {}).get("markets")) or {}
            if not hit or not markets:
                continue
            mid, swapped = hit
            o = {}
            m = markets.get("121")
            if m:
                a, b = _price(m, 121), _price(m, 122)
                if a and b:
                    o["ml"] = [b, a] if swapped else [a, b]
            best = None
            for market_id, line in totals.items():
                m = markets.get(market_id)
                if not m:
                    continue
                outs = [str(x["outcomeId"]) for x in mk[market_id].get("outcomes", [])][:2]
                if len(outs) < 2:
                    continue
                ov, un = _price(m, outs[0]), _price(m, outs[1])
                if ov and un and (best is None or abs(ov - un) < best[0]):
                    best = (abs(ov - un), line, ov, un)
            if best:
                o["tot"] = list(best[1:])
            if o:
                o["start"] = f.get("startTime")
                out[mid] = o
    print(f"schedule: current Pinnacle prices for {len(out)} upcoming matches", flush=True)
    try:                                             # keep the first and latest price of each match: opening / closing lines
        from . import pinsnap
        pinsnap.record(con, out)
    except Exception as e:
        print(f"pinsnap: not recorded ({e})", flush=True)
    return out


def active(con, today):
    """Tournaments under way (or starting within a week: qualifying, and team events like the United Cup, start
    days before the week a tournament is dated), with how far each has got."""
    lo, hi = (today - timedelta(days=1)).isoformat(), (today + timedelta(days=7)).isoformat()   # yesterday's finals too
    out = []
    for key, name, cat, surf, io, start, end, city, nat in con.execute(
            """SELECT tournament_key, name, category, surface, indoor_outdoor, start_date, end_date, city, nation FROM tournaments
               WHERE end_date >= ? AND start_date <= ? ORDER BY start_date, tournament_key""", (lo, hi)):
        ms = con.execute("""SELECT draw, round_name, status, winner_id, score, p1_id, p2_id FROM matches
                            WHERE tournament_key=?""", (key,)).fetchall()
        if not ms:
            continue
        main = [m for m in ms if m[0] != "Q" and m[1] in ROUNDS]
        stage, champ = None, None
        final = [m for m in main if m[1] == "Final" and m[3]]
        if final:
            champ = final[0][3]
            stage = "Finished"
        elif main and any(m[3] or m[2] in ("IP",) for m in main):
            open_rounds = [ROUNDS.index(m[1]) for m in main if not m[3]]
            stage = ROUNDS[min(open_rounds)] if open_rounds else "Final"
        elif any(m[0] == "Q" for m in ms):
            stage = "Qualifying"
        else:
            stage = "Draw out"
        surface = (("Indoor " if (io or "").lower().startswith("indoor") else "") + (surf or "")).strip()
        out.append({"key": key, "t": name, "cat": cat, "surf": surface, "start": start, "end": end,
                    "city": city, "nat": nat, "tab": TAB.get(key[0], "itf-men"), "group": GROUP.get(key[0], "ITF Men"),
                    "stage": stage, "champ": champ})
    return out


def build(con, fx, today, prices=None):
    """con: the combined database (scraper.combine.build), fx: fetch()'s result, prices: pinnacle_now()'s."""
    prices = prices or {}
    try:
        moved = dict(con.execute("SELECT old, new FROM temp.merge_map"))
    except sqlite3.OperationalError:
        moved = {}
    api_ids = {}                                       # (tour, api id) -> our player id
    for f in sorted(HIST.glob("api-*.db"))[-2:]:
        with sqlite3.connect(f"file:{f}?mode=ro", uri=True) as c:
            for api_id, tour, pid in c.execute("SELECT api_id, tour, player_id FROM api_players"):
                api_ids[(tour, api_id)] = moved.get(pid, pid)
    names = {pid: (name, nat) for pid, name, nat in con.execute("SELECT player_id, name, nationality FROM players")}
    ranks = {t: rankings_lookup(t)[0] for t in ("atp", "wta")}
    tours = active(con, today)
    ours = {t["key"]: t for t in tours}
    by_name = {}
    for t in tours:
        by_name.setdefault(norm(t["t"]), []).append(t)
    cal = {(tour, x["id"]): x for tour, xs in fx["calendar"].items() for x in xs}

    def our_tournament(tour, tid, day):
        for pre in (("C", "A") if tour == "atp" else ("T",)):
            k = f"{pre}-API-{tid}"
            if k in ours:
                return k
        c = cal.get((tour, tid))
        if not c:
            return None
        for t in by_name.get(norm(c.get("name")), []):   # ITF: same name, same week
            if abs((date.fromisoformat(t["start"]) - date.fromisoformat(str(c["date"])[:10])).days) <= 6:
                return t["key"]
        return None

    def rank(pid, tour):
        n = names.get(pid)
        if not n:
            return None
        r = ranks[tour].get((norm(n[0]), (n[1] or "").upper()))
        return r["rank"] if isinstance(r, dict) else None

    matches = {}
    for key in ours:
        for mid, rd, draw, p1, p2, w, score, st, note in con.execute(
                """SELECT match_id, round_name, draw, p1_id, p2_id, winner_id, score, status, result_note FROM matches
                   WHERE tournament_key=?""", (key,)):
            for a, b in ((p1, p2), (p2, p1)):
                matches[(key, a, b)] = (mid, rd, draw, p1, p2, w, score, st, note)
    entrants = {}                                      # ITF: our players in a tournament, by name
    for (key, a, _b), _ in matches.items():
        if a and key[0] in "MW":
            n = names.get(a)
            if n:
                entrants.setdefault(key, {})[norm(n[0])] = a

    sched = []
    for k, rows in fx["fixtures"].items():
        tour = k.split("/")[0]
        for f in rows:
            when = f.get("startTime") or f.get("date")
            key = our_tournament(tour, f.get("tournamentId"), str(when)[:10])
            if not key:
                continue

            def side(n):
                p = f.get(f"player{n}") or {}
                pid = api_ids.get((tour, p.get("id")))
                if pid is None and key[0] in "MW":
                    pid = entrants.get(key, {}).get(norm(p.get("name")))
                name, nat = names.get(pid, (p.get("name"), p.get("countryAcr")))
                return {"id": pid, "name": name, "nat": nat, "seed": f.get(f"seed{n}"), "rank": rank(pid, tour) if pid else None}
            a, b = side(1), side(2)
            m = matches.get((key, a["id"], b["id"])) if a["id"] and b["id"] else None
            row = {"key": key, "time": when, "timed": f.get("startTimeStatus") != "notbefore", "p1": a, "p2": b,
                   "rd": m[1] if m else None, "q": bool(m and m[2] == "Q")}
            if m:
                row.update(mid=m[0], winner=m[5], score=m[6], status=m[7], note=m[8])
                pr = prices.get(m[0])
                if pr:                                 # prices are in our match's p1/p2 order; the row may be the other way
                    turn = a["id"] != m[3]
                    if pr.get("ml"):
                        row["ml"] = pr["ml"][::-1] if turn else pr["ml"]
                    if pr.get("tot"):
                        row["tot"] = pr["tot"]
            sched.append(row)
    seen, uniq = set(), []                             # a match can be listed on two days (moved)
    for r in sorted(sched, key=lambda r: r["time"] or ""):
        k = (r["key"], r["p1"]["name"], r["p2"]["name"])
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    for t in tours:
        if t["champ"]:
            n = names.get(t["champ"])
            t["champ"] = {"id": t["champ"], "name": n[0] if n else None, "nat": n[1] if n else None}
    return {"updated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "tournaments": tours, "matches": uniq}


def write(con):
    """Fetch yesterday's, today's and tomorrow's fixtures (UTC days, so every time zone's 'today' is covered)
    and write docs/schedule.json from the combined database `con`."""
    from .tennisapi import Api
    key = os.environ.get("RAPIDAPI_KEY", "").strip()
    today = datetime.now(timezone.utc).date()
    days = [(today + timedelta(days=n)).isoformat() for n in (-1, 0, 1, 2)]
    fx = fetch(Api(key), days) if key else {"fixtures": {}, "calendar": {}}
    try:
        prices = pinnacle_now(con, today)
    except Exception as e:                            # prices are a bonus; never lose the schedule over them
        print(f"schedule: no current prices ({e})", flush=True)
        prices = {}
    doc = build(con, fx, today, prices)
    OUT.write_text(json.dumps(doc, separators=(",", ":"), ensure_ascii=False))
    print(f"schedule: {len(doc['tournaments'])} tournaments, {len(doc['matches'])} scheduled matches -> {OUT}", flush=True)


def main():
    from . import combine
    write(combine.build())


if __name__ == "__main__":
    main()
