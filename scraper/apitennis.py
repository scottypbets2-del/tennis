"""Point-by-point from api-tennis.com, for matches our other sources miss: ITF (the Tennis API has none;
the home PC's ITF live-scoring copy starts late November 2026) and 2026 tour / Challenger matches the
Tennis API has no usable record of.

One request per day and kind of event (get_fixtures) returns every match of that day with its games:
server, game winner and the score after each point ("15 - 0" ... first player first). Each match is
linked to ours by date, level and the two names ("Y. Demin" -> Yaroslav Demin), turned into rows of the
same `games` table as scraper/pbp.py, and kept only if the games agree with our official score. The
missed-break-chance follow-ups (MBC-H, SBP-B) are then rebuilt for the file.

Stored per season in data/history/xpbp-<year>.db; combine.py copies its games and follow-ups.

    python -m scraper.apitennis --since 2024-01-01 --minutes 300     # backfill
    python -m scraper.apitennis --current                            # the last 5 days (daily)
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
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import games
from .pbp import agrees, bp_count, game_points, state

ROOT = Path(__file__).resolve().parent.parent
HIST = ROOT / "data" / "history"
LIVE = ROOT / "data" / "tennis.db"
BASE = "https://api.api-tennis.com/tennis/"
TYPES = {270: "ITF", 271: "ITF", 281: "C", 265: "A", 266: "T"}      # event type -> our key prefix family
TOUR_SINCE = "2026-01-01"            # tour / Challenger: only this season's gaps (earlier seasons are ~95% covered)
EXTRA = """
CREATE TABLE IF NOT EXISTS xpbp_days (day TEXT, type INTEGER, matches INTEGER, linked INTEGER, kept INTEGER,
  PRIMARY KEY (day, type)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS xpbp_matches (event_key INTEGER PRIMARY KEY, match_id INTEGER, ok INTEGER) WITHOUT ROWID;
"""


class Api:
    def __init__(self, key):
        self.key, self.used = key, 0

    def get(self, method, **q):
        url = BASE + "?" + urllib.parse.urlencode({"method": method, "APIkey": self.key, **q})
        for attempt in range(4):
            self.used += 1
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "tennis-site"}), timeout=120) as r:
                    return json.load(r)
            except (urllib.error.URLError, TimeoutError, ValueError) as e:
                code = getattr(e, "code", None)
                if code in (401, 403):
                    print(f"apitennis: HTTP {code} (key or plan)", flush=True)
                    return None
                time.sleep(5 * (attempt + 1))
        return None


def words(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return [w for w in re.sub(r"[^a-z ]+", " ", s.replace("-", " ")).split() if w]


def name_fits(api_name, ours):
    """'Y. Demin' / 'J. Hinojosa Gomez' against 'Yaroslav Demin': every surname word in our name, and the
    initial matching one of our first-name words."""
    m = re.match(r"^\s*([A-Za-z])[A-Za-z]*\.\s*(.+)$", api_name or "")
    ow = words(ours)
    if not ow:
        return 0
    if not m:
        aw = words(api_name)
        return 2 if aw and set(aw) <= set(ow) else 0
    init, sur = m.group(1).lower(), words(m.group(2))
    if not sur or not set(sur) <= set(ow):
        return 0
    rest = [w for w in ow if w not in sur]
    return 2 if any(w[0] == init for w in rest) else 1          # 1: surname only (initial differs or missing)


def ours(year_from, year_to):
    """Our finished matches by family (ITF / C / A / T): (match_id, p1, p2, winner, score, first day, last day, names)."""
    out = defaultdict(list)
    srcs = [LIVE] + [HIST / f"{p}-{y}.db" for y in range(year_from, year_to + 1) for p in ("itf", "api")]
    seen = set()
    for f in srcs:
        if not f.exists():
            continue
        c = sqlite3.connect(f"file:{f}?mode=ro", uri=True)
        names = dict(c.execute("SELECT player_id, name FROM players"))
        has_links = bool(c.execute("SELECT 1 FROM sqlite_master WHERE name='match_links'").fetchone())
        q = f"""SELECT m.match_id, m.tournament_key, m.p1_id, m.p2_id, m.winner_id, m.score, t.start_date, t.end_date,
                       {'l.match_date' if has_links else 'NULL'}
                FROM matches m JOIN tournaments t USING(tournament_key) {'LEFT JOIN match_links l USING(match_id)' if has_links else ''}
                WHERE m.status='PC' AND m.winner_id IS NOT NULL AND t.start_date >= ? AND t.start_date <= ?
                  AND COALESCE(m.result_note, '') NOT IN ('WO', 'W/O')"""
        for mid, k, p1, p2, w, score, sd, ed, md in c.execute(q, (f"{year_from - 1}-12-20", f"{year_to}-12-31")):
            if mid in seen or not sd:
                continue
            seen.add(mid)
            fam = "ITF" if k.startswith(("M-ITF", "W-ITF")) else k[0] if k[0] in "CAT" else None
            if not fam:
                continue
            if md:
                lo = hi = md[:10]
            else:
                lo, hi = sd, ed or (date.fromisoformat(sd) + timedelta(days=8)).isoformat()
            out[fam].append((mid, p1, p2, w, score, lo, hi, names.get(p1, ""), names.get(p2, "")))
        c.close()
    return out


def index(rows):
    """(day, name word) -> matches that player may have played that day (a day either side)."""
    ix = defaultdict(list)
    for r in rows:
        lo, hi = date.fromisoformat(r[5]) - timedelta(days=1), date.fromisoformat(r[6]) + timedelta(days=1)
        days = [(lo + timedelta(days=i)).isoformat() for i in range((hi - lo).days + 1)][:16]
        for w in set(words(r[7]) + words(r[8])):
            for dd in days:
                ix[(dd, w)].append(r)
    return ix


def covered():
    """Matches that already have game-by-game records (Tennis API point-by-point, ITF live scoring)."""
    have = set()
    for f in [LIVE] + sorted(HIST.glob("pbp-*.db")):
        try:
            c = sqlite3.connect(f"file:{f}?mode=ro", uri=True)
            have |= {r[0] for r in c.execute("SELECT DISTINCT match_id FROM games")}
            c.close()
        except sqlite3.Error:
            pass
    return have


def to_rows(match_id, ev, side):
    """One api-tennis match -> games rows; side = {"1": our id of the first player, "2": of the second}.

    Each game's winner comes from the running set score ("3 - 2" after the game), which is reliable; the
    feed's serve_winner is not (tiebreaks). An entry whose score didn't move is a repeat and is skipped.
    A tiebreak is one entry, usually without points."""
    other = {"1": "2", "2": "1"}
    def num(x):
        m = re.search(r"(\d+)", str(x or ""))
        return int(m.group(1)) if m else None
    gl = [g for g in ev.get("pointbypoint") or [] if num(g.get("set_number")) and num(g.get("number_game"))]
    gl.sort(key=lambda g: (num(g["set_number"]), num(g["number_game"])))
    rows, prev = [], {}
    for g in gl:
        set_no = num(g["set_number"])
        m = re.match(r"\s*(\d+)\s*-\s*(\d+)", g.get("score") or "")
        if not m:
            continue
        cur = (int(m.group(1)), int(m.group(2)))
        before = prev.get(set_no, (0, 0))
        d = (cur[0] - before[0], cur[1] - before[1])
        if d not in ((1, 0), (0, 1)):
            continue                                       # a repeat (or a gap): not a game we can place
        prev[set_no] = cur
        win = "1" if d == (1, 0) else "2"
        srv = "1" if g.get("player_served") == "First Player" else "2" if g.get("player_served") == "Second Player" else None
        tb = 1 if before in ((6, 6), (7, 7)) or num(g["number_game"]) == 13 else 0
        if not srv and not tb:
            continue
        srv = srv or "1"
        pts_scores = [(p.get("score") or "").strip() for p in g.get("points") or []]
        pts_scores = [x for x in pts_scores if re.search(r"\d|A", x)]
        sts = [x for x in (state(x.replace(" - ", ":").replace("-", ":")) for x in pts_scores) if x is not None]
        content = ",".join(x.replace(" - ", ":") for x in pts_scores)
        seq = game_points(content, tb, win)[1] if (sts or not tb) else []
        sts = [(0, 0)] + [x for x in sts if x != (0, 0)]
        pts = "".join("S" if c == srv else "R" for c in seq) if not tb else "".join(seq)
        rows.append((match_id, set_no, num(g["number_game"]), side[srv], side[other[srv]],
                     int(win == srv), 0 if tb else bp_count(sts, srv), tb, pts))
    return rows


def day(api, con, d, etype, pool, have):
    rep = api.get("get_fixtures", date_start=d, date_stop=d, event_type_key=etype)
    if rep is None:
        return None
    evs = [e for e in (rep.get("result") or []) if e.get("event_status") == "Finished" and e.get("pointbypoint")]
    linked = kept = 0
    for e in evs:
        a, b = e.get("event_first_player"), e.get("event_second_player")
        sa = (words(re.sub(r"^\s*[A-Za-z]+\.\s*", "", a or "")) or [""])[-1]
        cand = []
        for (mid, p1, p2, w, score, lo, hi, n1, n2) in pool.get((d, sa), []):
            f1, f2 = name_fits(a, n1) and name_fits(b, n2), name_fits(a, n2) and name_fits(b, n1)
            if f1 or f2:
                fit = (name_fits(a, n1) + name_fits(b, n2)) if f1 else (name_fits(a, n2) + name_fits(b, n1))
                cand.append((fit, mid, p1, p2, w, score, bool(f1)))
        cand.sort(reverse=True)
        if not cand or (len(cand) > 1 and cand[0][0] == cand[1][0]):
            continue
        fit, mid, p1, p2, w, score, straight = cand[0]
        linked += 1
        ok = 0
        if mid not in have:
            side = {"1": p1, "2": p2} if straight else {"1": p2, "2": p1}
            rows = to_rows(mid, e, side)
            if rows and agrees(rows, p1, p2, w, score):
                con.execute("DELETE FROM games WHERE match_id=?", (mid,))
                con.executemany("INSERT OR REPLACE INTO games VALUES (?,?,?,?,?,?,?,?,?)", rows)
                kept += 1
                ok = 1
        con.execute("INSERT OR REPLACE INTO xpbp_matches VALUES (?,?,?)", (e.get("event_key"), mid, ok))
    con.execute("INSERT OR REPLACE INTO xpbp_days VALUES (?,?,?,?,?)", (d, etype, len(evs), linked, kept))
    return len(evs), linked, kept


def open_year(y):
    HIST.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(HIST / f"xpbp-{y}.db")
    con.executescript(games.SCHEMA.replace("REFERENCES matches(match_id)", "").replace("REFERENCES players(player_id)", ""))
    con.executescript(EXTRA)
    return con


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2024-01-01")
    ap.add_argument("--until", default="")
    ap.add_argument("--current", action="store_true")
    ap.add_argument("--minutes", type=float, default=300)
    a = ap.parse_args()
    key = os.environ.get("APITENNIS_KEY", "").strip()
    if not key:
        raise SystemExit("APITENNIS_KEY is missing")
    api = Api(key)
    deadline = time.time() + a.minutes * 60
    today = datetime.now(timezone.utc).date()
    first = today - timedelta(days=5) if a.current else date.fromisoformat(a.since)
    last = date.fromisoformat(a.until) if a.until else today - timedelta(days=1)
    raw = ours(first.year, last.year)
    have = covered()
    print(f"apitennis: {sum(len(v) for v in raw.values())} of our matches to link; {len(have)} already have games", flush=True)
    pool = {fam: index(rows) for fam, rows in raw.items()}
    cons, totals = {}, defaultdict(int)
    d = last                                           # newest first
    while d >= first and time.time() < deadline:
        con = cons.get(d.year) or cons.setdefault(d.year, open_year(d.year))
        for etype, fam in TYPES.items():
            if fam != "ITF" and d.isoformat() < TOUR_SINCE:
                continue
            if not a.current and not os.environ.get("XPBP_REDO") and con.execute("SELECT 1 FROM xpbp_days WHERE day=? AND type=?", (d.isoformat(), etype)).fetchone():
                continue
            r = day(api, con, d.isoformat(), etype, pool.get(fam, {}), have)
            if r:
                totals["matches"] += r[0]; totals["linked"] += r[1]; totals["kept"] += r[2]
        con.commit()
        if d.day == 1:
            print(f"apitennis: back to {d}: {dict(totals)}, {api.used} requests", flush=True)
        d -= timedelta(days=1)
    for y, con in cons.items():
        n = games.compute_followups(con)
        con.commit()
        con.close()
        print(f"apitennis: {y}: {n} missed-break-chance follow-ups", flush=True)
    left = (d - first).days + 1 if d >= first else 0
    print(f"apitennis: {totals['matches']} matches with point-by-point, {totals['linked']} linked to ours, "
          f"{totals['kept']} added (games agree with the score); {api.used} requests; {left} days left", flush=True)
    Path(os.environ.get("GITHUB_OUTPUT", "/dev/null")).open("a").write(f"more={'1' if left else '0'}\n")


if __name__ == "__main__":
    main()
