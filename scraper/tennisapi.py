"""ATP Challenger, ATP Tour and WTA Tour (with WTA 125) draws from Matchstat's Tennis API (RapidAPI),
one database file per season: data/history/api-<year>.db, with the same tables as data/tennis.db.

For each season and tour it reads the calendar, then one draw per tournament
(GET /tennis/v2/tournament/{atp|wta}/{edition id}/{year}/draws?includeAll=true&fullBracket=true),
which carries qualifying and main draws, seeds, entry tags, scores and both players' match statistics.

Tournament keys: C-API-<id> (Challenger), A-API-<id> (ATP Tour, Slams, Finals), T-API-<id> (WTA Tour, WTA 125).
Players are matched to players already in our ITF data by name and country, so one person has one page;
others get an id built from their Tennis API id (men and women are numbered separately by the API).

    python -m scraper.tennisapi --years 2026            # whole season (skips finished tournaments already loaded)
    python -m scraper.tennisapi --current               # only tournaments around this week (hourly refresh)
"""
import argparse
import json
import os
import re
import sqlite3
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import db, parse
from .stats import STATS_SCHEMA

HOST = "tennis-api-atp-wta-itf.p.rapidapi.com"
ROOT = Path(__file__).resolve().parent.parent
HIST = ROOT / "data" / "history"
API_PLAYER = {"atp": 700_000_000_000, "wta": 710_000_000_000}   # men and women are numbered separately
COURTS = {1: ("Hard", "Outdoor"), 2: ("Clay", "Outdoor"), 3: ("Hard", "Indoor"), 4: ("Carpet", "Indoor"), 5: ("Grass", "Outdoor"),
          6: ("Clay", "Indoor")}
WIDE = ["Aces", "Double Faults", "First Serve Percentage", "Serve Points Played", "First Serve Points Won",
        "Second Serve Points Won", "Break Point Opportunities", "Break Points Conversions", "Points Won",
        "Return Points Played", "First Serve Return Points Won", "Second Serve Return Points Won"]
EXTRA = """
CREATE TABLE IF NOT EXISTS stats_wide (            -- one row per player per match (compact; expanded when the site is built)
  match_id INTEGER, player_id INTEGER, aces INTEGER, df INTEGER, fs_pct REAL, spp INTEGER, fsw INTEGER, ssw INTEGER,
  bpo INTEGER, bpc INTEGER, pw INTEGER, rpp INTEGER, fsrw INTEGER, ssrw INTEGER,
  PRIMARY KEY (match_id, player_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS api_loaded (
  tournament_key TEXT PRIMARY KEY, complete INTEGER, digest TEXT, loaded_at TEXT
);
CREATE TABLE IF NOT EXISTS api_players (
  api_id INTEGER, tour TEXT, player_id INTEGER, PRIMARY KEY (api_id, tour)
);
"""


class Api:
    def __init__(self, key):
        self.key = key
        self.used = 0
        self.remaining = None                    # requests left this month (RapidAPI header), once known

    def get(self, path, **q):
        url = f"https://{HOST}{path}" + ("?" + urllib.parse.urlencode(q, safe=":;,") if q else "")
        for attempt in range(5):
            self.used += 1
            req = urllib.request.Request(url, headers={"X-RapidAPI-Key": self.key, "X-RapidAPI-Host": HOST,
                                                       "User-Agent": "tennis-site"})
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    left = r.headers.get("x-ratelimit-requests-remaining")
                    if left and left.isdigit():
                        self.remaining = int(left)
                    time.sleep(0.15)
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504):
                    time.sleep(5 * (attempt + 1))
                    continue
                print(f"  HTTP {e.code} on {path}", flush=True)
                return None
            except (urllib.error.URLError, TimeoutError) as e:
                print(f"  network error on {path}: {e}", flush=True)
                time.sleep(5 * (attempt + 1))
        return None


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return " ".join(s.lower().replace("-", " ").replace(".", " ").replace("'", " ").split())


def level(tour, tier, rank_id):
    """Which of our tours a calendar entry belongs to, and its category label; None = not ours.

    Older seasons use the old tier names ("ATP World Tour 250", WTA "International" / "Premier" /
    "Premier 5" / "125K Series"); those are mapped to today's labels so splits group them together.
    """
    t = (tier or "").strip()
    if tour == "atp":
        m = re.match(r"Challenger\s*(\d+)?", t)
        if m:
            return "C", f"CH{m.group(1) or ''}"
        if rank_id == 4:
            return "A", "GS"
        if rank_id == 3:
            return "A", "M1000"
        m = re.match(r"ATP (?:World Tour )?(250|500)$", t)
        if m:
            return "A", f"ATP{m.group(1)}"
        if rank_id in (2, 7) and t in ("Finals", "ATP World Tour Finals"):
            return "A", "Finals"
        if t in ("United Cup", "ATP Cup"):           # the mixed team event (ATP Cup 2020-22); the WTA side is listed as WTA 500
            return "A", "ATP500"
        return None
    m = re.match(r"WTA\s*(\d+)", t)
    if m:
        return "T", f"WTA{m.group(1)}"
    if rank_id == 4:
        return "T", "GS"
    if t == "Championships":
        return "T", "Finals"
    if t == "125K Series":
        return "T", "WTA125"
    if t == "International":
        return "T", "WTA250"
    if t == "Premier":
        return "T", "WTA1000" if rank_id == 3 else "WTA500"
    if t in ("Premier 5", "Premier Mandatory"):
        return "T", "WTA1000"
    return None


class Players:
    """Tennis API player id -> our player id (an ITF one when name and country match exactly once)."""

    def __init__(self, con, tour):
        self.con, self.tour = con, tour
        self.known = {a: p for a, t, p in con.execute("SELECT api_id, tour, player_id FROM api_players") if t == tour}
        self.by_name = {}
        sources = [ROOT / "data" / "tennis.db"] + sorted(HIST.glob("itf-*.db"))
        for f in sources:
            if not f.exists():
                continue
            try:
                c = sqlite3.connect(f"file:{f}?mode=ro", uri=True)
                rows = c.execute("""SELECT DISTINCT p.player_id, p.name, p.nationality FROM players p
                                    JOIN matches m ON p.player_id IN (m.p1_id, m.p2_id)
                                    WHERE m.tournament_key LIKE ? AND p.player_id < ?""",
                                 ("M-%" if tour == "atp" else "W-%", 100_000_000_000)).fetchall()
                c.close()
            except sqlite3.Error:
                continue
            for pid, name, nat in rows:
                self.by_name.setdefault((norm(name), (nat or "").upper()), set()).add(pid)

    def id(self, api_id, name, country):
        if not api_id:
            return None
        if api_id not in self.known:
            hits = self.by_name.get((norm(name), (country or "").upper()), set())
            pid = next(iter(hits)) if len(hits) == 1 else API_PLAYER[self.tour] + int(api_id)
            self.known[api_id] = pid
            self.con.execute("INSERT OR REPLACE INTO api_players VALUES (?,?,?)", (api_id, self.tour, pid))
        pid = self.known[api_id]
        db.upsert_player(self.con, pid, name, (country or "").upper() or None)
        return pid


def seed_entry(*vals):
    seed = entry = None
    for v in vals:
        for part in re.split(r"[\s/,]+", str(v or "")):
            if part.isdigit():
                seed = seed or int(part)
            elif part and part.upper() not in ("NONE", "NULL"):
                entry = entry or part.upper()
    return seed, entry


def flip(score):
    out = []
    for s in (score or "").split():
        m = re.match(r"^(\[?)(\d+)-(\d+)(\]?)(\(\d+\))?$", s)
        out.append(f"{m[1]}{m[3]}-{m[2]}{m[4]}{m[5] or ''}" if m else s)
    return " ".join(out)


def stats_rows(me, opp):
    """Inline draw statistics -> the statistic names the site uses for ITF matches."""
    if not me or not opp or me.get("firstServeOf") in (None, 0):
        return {}
    f, fo = me.get("firstServe"), me.get("firstServeOf")
    out = {"Aces": me.get("aces"), "Double Faults": me.get("doubleFaults"),
           "First Serve Percentage": round(100 * f / fo, 1) if f is not None and fo else None,
           "Serve Points Played": fo,
           "First Serve Points Won": me.get("winningOnFirstServe"),
           "Second Serve Points Won": me.get("winningOnSecondServe"),
           "Break Point Opportunities": me.get("breakPointsConvertedOf"),
           "Break Points Conversions": me.get("breakPointsConverted"),
           "Points Won": me.get("totalPointsWon")}
    of, ofo = opp.get("firstServe"), opp.get("firstServeOf")
    if None not in (of, ofo, opp.get("winningOnFirstServe"), opp.get("winningOnSecondServe")):
        out["Return Points Played"] = ofo
        out["First Serve Return Points Won"] = of - opp["winningOnFirstServe"]
        out["Second Serve Return Points Won"] = (ofo - of) - opp["winningOnSecondServe"]
    return {k: v for k, v in out.items() if v is not None}


def match_id(tour, tid, code, round_id, pos):
    return (9_000_000_000_000 if tour == "atp" else 9_500_000_000_000) + int(tid) * 100_000 + (1 if code == "Q" else 2) * 10_000 + int(round_id) * 100 + int(pos)


def load_draw(con, players, tour, t, prefix, cat, doc, stamp):
    tid = t["id"]
    key = f"{prefix}-API-{tid}"
    full = t.get("name") or ""
    base, _, city = full.partition(" - ")
    city = city or re.sub(r"\s*(Challenger|Open)\s*\d*\s*$", "", base).strip() or base
    court = t.get("courtId") or (t.get("court") or {}).get("id")
    surf, io = COURTS.get(court, ((t.get("court") or {}).get("name"), None))
    start = (t.get("date") or "")[:10] or None
    if start and date.fromisoformat(start).weekday() == 6:
        start = (date.fromisoformat(start) + timedelta(days=1)).isoformat()
    name = f"{cat} {city}" if prefix == "C" else base
    db.upsert_tournament(con, {
        "tournament_key": key, "itf_tournament_id": None, "name": name, "tour": {"C": "CHALLENGER", "A": "ATP", "T": "WTA"}[prefix],
        "category": cat, "prize_money": None, "nation": ((t.get("country") or {}).get("acronym") or None),
        "city": city, "surface": surf, "indoor_outdoor": io, "start_date": start,
        "end_date": (date.fromisoformat(start) + timedelta(days=6)).isoformat() if start else None,
        "url": f"https://matchstat.com/tennis/tournament/{urllib.parse.quote(full)}"})
    data = (doc or {}).get("data", doc) or {}
    n = 0
    finished_all = True
    for code, group in (("Q", "qualifying"), ("M", "singles")):
        rows = [r for r in (data.get(group) or []) if isinstance(r, dict)]
        if not rows:
            continue
        rids = sorted({int(r.get("roundId") or 0) for r in rows})
        order = {rid: i + 1 for i, rid in enumerate(rids)}
        per_round = {}
        for r in rows:
            per_round.setdefault(int(r.get("roundId") or 0), []).append(r)
        for rid, rs in per_round.items():
            rnd = order[rid]
            rs.sort(key=lambda r: int(r.get("draw") or 0))
            for i, r in enumerate(rs, start=1):
                pos = int(r.get("draw") or i)
                a, b = r.get("player1") or {}, r.get("player2") or {}

                def pid_of(p, raw_id):
                    if not p or p.get("tbd") or p.get("bye") or (p.get("name") or "").upper() in ("TBA", "BYE", ""):
                        return None
                    return players.id(raw_id or p.get("id"), p.get("name"), p.get("countryAcr"))
                p1, p2 = pid_of(a, r.get("player1Id")), pid_of(b, r.get("player2Id"))
                s1, e1 = seed_entry(r.get("seed1"), a.get("seed"))
                s2, e2 = seed_entry(r.get("seed2"), b.get("seed"))
                result = (r.get("result") or "").strip()
                win_api = r.get("winnerId")
                winner = note = score = status = None
                if result and result.lower() not in ("bye",):
                    low = result.lower()
                    if "w/o" in low or "walkover" in low:
                        note = "WO"
                    elif "ret" in low:
                        note = "RET"
                    elif "def" in low:
                        note = "DEF"
                    clean = re.sub(r"(?i)\s*(ret\.?|retired|w/o|walkover|def\.?|default)\s*", " ", result).strip()
                    if win_api is not None:
                        winner = p1 if str(win_api) == str(r.get("player1Id")) else p2 if str(win_api) == str(r.get("player2Id")) else None
                    else:
                        winner = p1                                   # completed rows list the winner first
                    score = (clean if winner == p1 else flip(clean)) or None
                    status = "PC" if winner else None
                    if not winner:
                        finished_all = False
                elif p1 and p2:
                    finished_all = False
                if a.get("bye") or b.get("bye"):
                    status = status or None
                mid = match_id(tour, tid, code, rid, pos)
                db.upsert_match(con, {
                    "match_id": mid, "tournament_key": key, "draw": code, "round": rnd,
                    "round_name": parse.round_name(code, rnd, len(rids), len(rs)), "draw_position": pos,
                    "status": status, "result_note": note,
                    "p1_id": p1, "p1_seed": s1, "p1_entry": e1 or (r.get("winner_entry") if winner == p1 else r.get("loser_entry")) or None,
                    "p2_id": p2, "p2_seed": s2, "p2_entry": e2 or (r.get("loser_entry") if winner == p1 else r.get("winner_entry")) or None,
                    "winner_id": winner, "score": score, "updated_at": stamp})
                n += 1
                sa, sb = a.get("stats"), b.get("stats")
                if winner and p1 and p2 and sa and sb:
                    for pid, me, opp in ((p1, sa, sb), (p2, sb, sa)):
                        st = stats_rows(me, opp)
                        if st:
                            con.execute("INSERT OR REPLACE INTO stats_wide VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                        (mid, pid, *[st.get(k) for k in WIDE]))
                    lk = r.get("matchKey") or f"{r.get('player1Id')}-{r.get('player2Id')}-{tid}-{rid}"
                    con.execute("""INSERT INTO match_links (match_id, live_id, match_date, live_status, stats_tries, has_stats, checked_at)
                                   VALUES (?,?,?,?,1,1,?) ON CONFLICT(match_id) DO UPDATE SET has_stats=1, live_id=excluded.live_id,
                                   match_date=excluded.match_date""",
                                (mid, f"api:{tour}:{lk}", (r.get("date") or "")[:10] or None, "complete", stamp))
        db.upsert_draw(con, {"tournament_key": key, "draw": code, "event_id": tid, "rounds": len(rids),
                             "first_round_matches": len(per_round.get(rids[0], [])), "updated_at": stamp})
    return key, n, finished_all and n > 0


def season(api, year, only_current=False):
    HIST.mkdir(parents=True, exist_ok=True)
    con = db.connect(HIST / f"api-{year}.db")
    con.executescript(STATS_SCHEMA + EXTRA)
    if con.execute("SELECT COUNT(*) FROM match_stats").fetchone()[0]:          # older layout: move to stats_wide
        rows = {}
        for mid, pid, stat, v in con.execute("SELECT match_id, player_id, stat, value FROM match_stats WHERE set_number=0"):
            rows.setdefault((mid, pid), {})[stat] = v
        for (mid, pid), st in rows.items():
            con.execute("INSERT OR REPLACE INTO stats_wide VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (mid, pid, *[st.get(k) for k in WIDE]))
        con.execute("DELETE FROM match_stats")
        con.commit()
    loaded = {k: c for k, c in con.execute("SELECT tournament_key, complete FROM api_loaded")}
    today = date.today()
    stamp = db.now()
    total = 0
    for tour in ("atp", "wta"):
        cal = api.get(f"/tennis/v2/{tour}/tournament/calendar/{year}")
        rows = (cal or {}).get("data", cal) if isinstance(cal, dict) else (cal or [])
        if isinstance(rows, dict):
            rows = next((v for v in rows.values() if isinstance(v, list)), [])
        players = Players(con, tour)
        picked = 0
        for t in rows or []:
            lv = level(tour, t.get("tier"), t.get("rankId"))
            if not lv:
                continue
            prefix, cat = lv
            key = f"{prefix}-API-{t['id']}"
            start = (t.get("date") or "")[:10]
            if not start:
                continue
            sd = date.fromisoformat(start)
            if sd > today + timedelta(days=10):
                continue                                  # not started (qualifying included) yet
            recent = sd >= today - timedelta(days=14)
            if only_current and not recent:
                continue
            if loaded.get(key) and not recent:
                continue                                  # finished and already loaded
            doc = api.get(f"/tennis/v2/tournament/{tour}/{t['id']}/{year}/draws", includeAll="true", fullBracket="true")
            if doc is None:
                continue
            k, n, done = load_draw(con, players, tour, t, prefix, cat, doc, stamp)
            con.execute("INSERT OR REPLACE INTO api_loaded VALUES (?,?,?,?)", (k, 1 if (done and not recent) or sd < today - timedelta(days=14) else 0, None, stamp))
            con.commit()
            picked += 1
            total += n
        print(f"{year} {tour}: {picked} tournaments loaded ({total} draw slots so far), {api.used} requests used", flush=True)
    con.commit()
    m = con.execute("SELECT COUNT(*), SUM(status='PC') FROM matches").fetchone()
    st = con.execute("SELECT COUNT(DISTINCT match_id) FROM stats_wide").fetchone()[0]
    print(f"{year}: {m[0]} draw slots, {m[1] or 0} finished matches, {st} with statistics", flush=True)
    if not only_current:
        con.execute("VACUUM")
    con.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", default="")
    ap.add_argument("--current", action="store_true", help="only tournaments from the last two weeks / next ten days")
    a = ap.parse_args()
    key = os.environ.get("RAPIDAPI_KEY", "").strip()
    if not key:
        raise SystemExit("RAPIDAPI_KEY is missing")
    api = Api(key)
    if a.current:
        years = sorted({date.today().year, (date.today() - timedelta(days=14)).year, (date.today() + timedelta(days=10)).year})   # next season's calendar from late December
        for y in years:
            season(api, y, only_current=True)
    else:
        for y in [int(x) for x in a.years.split(",") if x.strip()]:
            season(api, y)
    print(f"requests used this run: {api.used}", flush=True)


if __name__ == "__main__":
    main()
