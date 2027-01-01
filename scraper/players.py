"""Player profiles, Tennis Abstract style, from our own database.

docs/players/index.json      every player: id, name, country, matches, ranking
docs/players/<id>.json       one player: bio, ranking, recent results with serve stats,
                             splits (surface / draw / category), head-to-heads

Serve and return figures come from the ITF live-scoring stats, so they cover only
matches the ITF scored point by point; win/loss, sets and games cover every match.
"""
import bisect
import functools
import json
import re
import sqlite3
import unicodedata
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "players"
RANKINGS_DB = ROOT / "data" / "rankings.db"
HIST_DIR = ROOT / "data" / "history"
BIOS = ROOT / "data" / "atp_bios.json"      # birth dates etc., fetched from atptour.com by the home PC

NEED = ["Aces", "Double Faults", "First Serve Percentage", "First Serve Points Won", "Second Serve Points Won",
        "Serve Points Played", "First Serve Return Points Won", "Second Serve Return Points Won",
        "Return Points Played", "Break Point Opportunities", "Break Points Conversions",
        "Serve Games Won", "Serve Games Played", "Return Games Won", "Return Games Played"]


def table(rows):
    """List of dicts -> {"cols": [...], "rows": [[...]]}."""
    cols = []
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    return {"cols": cols, "rows": [[r.get(k) for k in cols] for r in rows]}


TOUR_FIELDS = ("t", "cat", "surf", "wk")   # "wk": the week file (docs/weeks*/<wk>.json) holding the draw and match stats


def compact(rows):
    """Result rows -> {"cols", "rows", "tourns"}: each field name written once, statistics flattened
    into "st.<name>" columns, and each tournament's name / category / surface stored once (by tid)."""
    tourns, flat = {}, []
    for r in rows:
        r = dict(r)
        if r.get("tid"):
            tourns.setdefault(r["tid"], [r.get(k) for k in TOUR_FIELDS])
            for k in TOUR_FIELDS:
                r.pop(k, None)
        st = r.pop("st", None) or {}
        for k, v in st.items():
            r["st." + k] = v
        flat.append(r)
    cols = []
    for r in flat:
        for k, v in r.items():
            if v is not None and k not in cols:
                cols.append(k)
    return {"cols": cols, "rows": [[r.get(k) for k in cols] for r in flat], "tourns": tourns, "tcols": list(TOUR_FIELDS)}


RESULTS_SHOWN = None         # every finished match is listed (the page builds its tables from them)
PAGE_STATS = ("spw", "rpw")   # per-match numbers the Performance tables use (full stats load from the week file)


def week_of(day_iso):
    d = date.fromisoformat(day_iso[:10])
    return (d - timedelta(days=d.weekday())).isoformat()


@functools.lru_cache(maxsize=None)
def norm(name):
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    return " ".join(s.lower().replace("-", " ").replace("'", "").split())


def parse_score(score):
    """'6-4 3-6 [10-7]' (winner's side) -> list of (w_games, l_games, kind) with kind in set/tb/mtb."""
    out = []
    for s in (score or "").split():
        m = re.match(r"^\[?(\d+)-(\d+)\]?(?:\((\d+)\))?$", s)
        if not m:
            continue
        a, b = int(m.group(1)), int(m.group(2))
        kind = "mtb" if s.startswith("[") else ("tb" if {a, b} == {6, 7} else "set")
        out.append((a, b, kind))
    return out


def flip_score(score):
    """Winner's-side score -> loser's side, keeping tiebreak points with the set."""
    parts = []
    for s in (score or "").split():
        m = re.match(r"^(\[?)(\d+)-(\d+)(\]?)(\(\d+\))?$", s)
        parts.append(f"{m.group(1)}{m.group(3)}-{m.group(2)}{m.group(4)}{m.group(5) or ''}" if m else s)
    return " ".join(parts)


SURF_ORDER = ["Hard", "Indoor Hard", "Clay", "Indoor Clay", "Grass"]


def surf_label(surface, io):
    """'Hard' + 'Indoor' -> 'Indoor Hard'; outdoor courts keep the plain name."""
    if not surface:
        return None
    return f"Indoor {surface}" if (io or "").lower().startswith("indoor") else surface


class Acc:
    """Accumulates one split (overall, a surface, ...)."""

    def __init__(self):
        self.m = self.w = self.sw = self.sl = self.gw = self.gl = self.tbw = self.tbl = 0
        self.st = defaultdict(float)
        self.st_m = 0
        self.nh = [0, 0]          # after a missed break chance: next service game [held, played]
        self.sb = [0, 0]          # after saving break point(s): opponent's next service game [broke, played]

    def add_saved(self, broke, played):
        self.sb[0] += broke
        self.sb[1] += played

    def add_next(self, held, played):
        self.nh[0] += held
        self.nh[1] += played

    def add(self, won, sets, mine, theirs):
        self.m += 1
        self.w += 1 if won else 0
        for a, b, kind in sets:                     # a, b from this player's side
            if kind == "mtb":
                if a > b:
                    self.sw += 1
                else:
                    self.sl += 1
                self.gw, self.gl = self.gw + (a > b), self.gl + (a < b)
                continue
            if a > b:
                self.sw += 1
            elif b > a:
                self.sl += 1
            self.gw += a
            self.gl += b
            if kind == "tb":
                self.tbw += a > b
                self.tbl += a < b
        if mine and theirs and all(mine.get(k) is not None for k in ("Serve Points Played", "First Serve Percentage")):
            self.st_m += 1
            for k in NEED:
                self.st[k] += mine.get(k) or 0
            self.st["opp_bp_opp"] += theirs.get("Break Point Opportunities") or 0
            self.st["opp_bp_conv"] += theirs.get("Break Points Conversions") or 0
            self.st["first_in"] += (mine["Serve Points Played"] or 0) * (mine["First Serve Percentage"] or 0) / 100

    def row(self, label):
        pct = lambda a, b: round(100 * a / b, 1) if b else None
        s = self.st
        sp, fi, rp = s["Serve Points Played"], s["first_in"], s["Return Points Played"]
        spw = s["First Serve Points Won"] + s["Second Serve Points Won"]
        rpw = s["First Serve Return Points Won"] + s["Second Serve Return Points Won"]
        spw_p, rpw_p = pct(spw, sp), pct(rpw, rp)
        return {
            "split": label, "m": self.m, "w": self.w, "l": self.m - self.w, "win": pct(self.w, self.m),
            "sets": [self.sw, self.sl], "set": pct(self.sw, self.sw + self.sl),
            "games": [self.gw, self.gl], "game": pct(self.gw, self.gw + self.gl),
            "tb": [self.tbw, self.tbl], "tbp": pct(self.tbw, self.tbw + self.tbl),
            "stats_m": self.st_m,
            "hld": pct(s["Serve Games Won"], s["Serve Games Played"]),
            "brk": pct(s["Return Games Won"], s["Return Games Played"]),
            "ace": pct(s["Aces"], sp), "df": pct(s["Double Faults"], sp),
            "first_in": pct(fi, sp), "first_won": pct(s["First Serve Points Won"], fi),
            "second_won": pct(s["Second Serve Points Won"], sp - fi),
            "spw": spw_p, "rpw": rpw_p, "tpw": pct(spw + rpw, sp + rp),
            "dr": round(rpw_p / (100 - spw_p), 2) if spw_p is not None and rpw_p is not None and spw_p < 100 else None,
            "bp_saved": [int(s["opp_bp_opp"] - s["opp_bp_conv"]), int(s["opp_bp_opp"])],
            "bp_won": [int(s["Break Points Conversions"]), int(s["Break Point Opportunities"])],
            "nxt": list(self.nh), "nxt_p": pct(*self.nh),
            "sbn": list(self.sb), "sbn_p": pct(*self.sb),
        }


def rankings_lookup(tour="atp"):
    """Latest ATP (or WTA) ranking per player, plus each player's weekly history for 'rank on the day'.
    Keys are (normalised name, country)."""
    if not RANKINGS_DB.exists():
        return {}, {}
    r = sqlite3.connect(RANKINGS_DB)
    r.row_factory = sqlite3.Row
    latest, history = {}, defaultdict(list)
    try:
        week = r.execute("SELECT MAX(week) FROM rankings WHERE tour=?", (tour,)).fetchone()[0]
        for x in r.execute("SELECT * FROM rankings WHERE tour=? ORDER BY week", (tour,)):
            key = (norm(x["name"]), (x["country"] or "").upper())
            history[key].append((x["week"], x["rank"]))
            if x["week"] == week:
                latest[key] = dict(x)
    except sqlite3.OperationalError:
        pass
    # past seasons' weekly lists (data/history/rankings-<year>.db, top 2,000)
    for f in sorted(HIST_DIR.glob("rankings-*.db")) if HIST_DIR.exists() else []:
        try:
            h = sqlite3.connect(f)
            for week, rank, name, country in h.execute("""SELECT r.week, r.rank, p.name, p.country FROM rk r
                                                          JOIN rk_players p ON p.tour = r.tour AND p.api_id = r.api_id
                                                          WHERE r.tour = ?""", (tour,)):
                history[(norm(name), (country or "").upper())].append((week, rank))
            h.close()
        except sqlite3.Error:
            continue
    for v in history.values():
        v.sort()
    history["__weeks__"] = sorted({w for v in list(history.values()) for w, _ in v})
    return latest, history


def rank_on(history, key, day):
    """Rank from the latest list published on or before `day`; None if the player wasn't on that list.
    Before our first stored list, the earliest rank we have stands in."""
    weeks = history.get(key)
    if not weeks:
        return None
    lists = history.get("__weeks__", [])
    i = bisect.bisect_right(lists, day) if day else 0
    if not i:
        return weeks[0][1]
    on = history.setdefault("__dicts__", {}).get(key)
    if on is None:
        on = history["__dicts__"][key] = dict(weeks)
    return on.get(lists[i - 1])


def load_bios():
    try:
        return json.loads(BIOS.read_text(encoding="utf-8-sig")).get("bios") or {}
    except (OSError, ValueError):
        return {}


def age_today(birth, today):
    b = date.fromisoformat(birth)
    return today.year - b.year - ((today.month, today.day) < (b.month, b.day))


def bp_section(pid, rows, hold, players):
    """Missed break chances and the next service game, for the player page."""
    if not rows and not hold:
        return None
    follow = [r for r in rows if r["next_held"] is not None]
    return {
        "chances": len(rows), "bps": sum(r["bps_missed"] for r in rows),
        "followed": len(follow), "held": sum(r["next_held"] for r in follow),
        "faced": sum(1 for r in follow if (r["next_bp_faced"] or 0) > 0),
        "hold_all": hold,                               # [held, played] in matches with point-by-point
        "moments": [{"date": r["day"], "t": r["tname"], "tid": r["tournament_key"].lower(),
                     "rd": r["round_name"], "draw": r["draw"], "rn": r["round"],
                     "opp": r["opponent_id"], "opp_name": players.get(r["opponent_id"], {}).get("name"),
                     "opp_nat": players.get(r["opponent_id"], {}).get("nationality"),
                     "set": r["set_no"], "game": r["game_no"], "bps": r["bps_missed"],
                     "next": [r["next_set"], r["next_game"]] if r["next_set"] else None,
                     "held": r["next_held"], "faced": r["next_bp_faced"]} for r in rows],
    }


def total_games(score):
    """Games in a finished match; a match tiebreak ([10-7]) counts as one game, as Pinnacle settles it."""
    n = 0
    for tok in (score or "").split():
        if tok.startswith("["):
            n += 1
            continue
        m = re.match(r"(\d+)-(\d+)", tok)
        if not m:
            return None
        n += int(m[1]) + int(m[2])
    return n or None


def total_side(o, score, note):
    """[closing line, games played, 'O' / 'U' / 'P'] or None. Retirements are void, so no result."""
    t = (o or {}).get("tot") or {}
    q = t.get("c") or None
    if not q or q[0] is None:
        return None
    line = q[0]
    games = None if note in ("RET", "WO", "DEF") else total_games(score)
    res = None if games is None else "O" if games > line else "U" if games < line else "P"
    return [line, games, res]


def ml_side(o, side):
    """[opening, closing] Pinnacle moneyline (decimal) for one side of a match, or None. Past matches
    (Tennis API closing prices) have no opening price: [None, closing]."""
    ml = (o or {}).get("ml")
    if not ml or not (ml.get("o") or ml.get("c")):
        return None
    return [ml["o"][side] if ml.get("o") else None, ml["c"][side] if ml.get("c") else None]


def saved_section(rows, brk, players):
    """Saved break point(s) and held, then the opponent's next service game."""
    if not rows and not brk:
        return None
    follow = [r for r in rows if r["next_broke"] is not None]
    return {
        "games": len(rows), "bps": sum(r["bps_saved"] for r in rows),
        "followed": len(follow), "broke": sum(r["next_broke"] for r in follow),
        "chances": sum(1 for r in follow if (r["next_bp_chances"] or 0) > 0),
        "brk_all": brk,                                 # [broke, return games] in matches with point-by-point
        "moments": [{"date": r["day"], "t": r["tname"], "tid": r["tournament_key"].lower(),
                     "rd": r["round_name"], "draw": r["draw"], "rn": r["round"],
                     "opp": r["opponent_id"], "opp_name": players.get(r["opponent_id"], {}).get("name"),
                     "opp_nat": players.get(r["opponent_id"], {}).get("nationality"),
                     "set": r["set_no"], "game": r["game_no"], "bps": r["bps_saved"],
                     "next": [r["next_set"], r["next_game"]] if r["next_set"] else None,
                     "broke": r["next_broke"], "ch": r["next_bp_chances"]} for r in rows],
    }


def export(con, out=OUT, elo=None):
    elo = elo or {}
    out.mkdir(parents=True, exist_ok=True)
    lookups = {t: rankings_lookup(t) for t in ("atp", "wta")}
    women = {r[0] for r in con.execute("""SELECT p1_id FROM matches WHERE tournament_key LIKE 'W-%' OR tournament_key LIKE 'T-%'
                                          UNION SELECT p2_id FROM matches WHERE tournament_key LIKE 'W-%' OR tournament_key LIKE 'T-%'""")}
    bios = load_bios()
    today = date.today()
    stats = defaultdict(dict)                       # (match_id, player_id) -> {stat: value}
    for r in con.execute("SELECT match_id, player_id, stat, value FROM match_stats WHERE set_number=0 AND stat IN (%s)"
                         % ",".join("?" * len(NEED)), NEED):
        stats[(r[0], r[1])][r[2]] = r[3]
    pbp_games = {}                                  # (match_id, player_id) -> {"Serve": [won, played], "Return": [won, played]}
    try:                                            # service / return games from point-by-point where the stats lack them
        for mid, pid, won, played, side in con.execute(
                """SELECT match_id, server_id, SUM(server_won), COUNT(*), 'Serve' FROM games
                   WHERE tiebreak=0 AND server_won IS NOT NULL GROUP BY match_id, server_id
                   UNION ALL
                   SELECT match_id, returner_id, SUM(1 - server_won), COUNT(*), 'Return' FROM games
                   WHERE tiebreak=0 AND server_won IS NOT NULL GROUP BY match_id, returner_id"""):
            pbp_games.setdefault((mid, pid), {})[side] = [won, played]
            st = stats.get((mid, pid))
            if st is not None and st.get(f"{side} Games Played") is None:
                st[f"{side} Games Won"], st[f"{side} Games Played"] = won, played
    except sqlite3.OperationalError:
        pass
    def hold_break(mid, pid, opp=None, sets=None):
        """[service games held, played, return games broken, played] for one player in one match, or None.
        From the match statistics, else point-by-point, else break points converted + the score (each player
        serving half of the non-tiebreak games: exact over many matches, within half a game in one)."""
        st, g = stats.get((mid, pid)) or {}, pbp_games.get((mid, pid)) or {}
        if not st.get("Serve Games Played") and not g and sets and opp is not None:
            mine_c, theirs_c = st.get("Break Points Conversions"), (stats.get((mid, opp)) or {}).get("Break Points Conversions")
            if mine_c is not None and theirs_c is not None:
                n = sum(a + b - (1 if k == "tb" else 0) for a, b, k in sets if k != "mtb")
                if n:
                    half = n / 2
                    return [round(half - theirs_c, 1), half, int(mine_c), half]
        sv = [st.get("Serve Games Won"), st.get("Serve Games Played")]
        rt = [st.get("Return Games Won"), st.get("Return Games Played")]
        if not sv[1]:
            sv = g.get("Serve", [None, None])
        if not rt[1]:
            rt = g.get("Return", [None, None])
        if not sv[1] or not rt[1] or sv[0] is None or rt[0] is None:
            return None
        return [int(sv[0]), int(sv[1]), int(rt[0]), int(rt[1])]

    players = {r["player_id"]: dict(r) for r in con.execute("SELECT * FROM players")}
    # missed break chances and what happened on his next service game
    bpf, hold = defaultdict(list), defaultdict(lambda: [0, 0])
    try:
        for r in con.execute("""SELECT f.*, t.name AS tname, t.tournament_key, m.round_name, m.draw, m.round,
                                       COALESCE(l.match_date, t.start_date) AS day
                                FROM bp_followups f JOIN matches m USING(match_id) JOIN tournaments t USING(tournament_key)
                                LEFT JOIN match_links l USING(match_id)
                                ORDER BY day DESC, f.match_id, f.set_no, f.game_no"""):
            bpf[r["player_id"]].append(dict(r))
        for r in con.execute("SELECT server_id, server_won FROM games WHERE tiebreak=0 AND server_won IS NOT NULL"):
            hold[r[0]][0] += r[1]
            hold[r[0]][1] += 1
    except sqlite3.OperationalError:
        pass
    sbf, brk = defaultdict(list), defaultdict(lambda: [0, 0])
    try:
        for r in con.execute("""SELECT f.*, t.name AS tname, t.tournament_key, m.round_name, m.draw, m.round,
                                       COALESCE(l.match_date, t.start_date) AS day
                                FROM bp_saved_followups f JOIN matches m USING(match_id) JOIN tournaments t USING(tournament_key)
                                LEFT JOIN match_links l USING(match_id)
                                ORDER BY day DESC, f.match_id, f.set_no, f.game_no"""):
            sbf[r["player_id"]].append(dict(r))
        for r in con.execute("SELECT returner_id, server_won FROM games WHERE tiebreak=0 AND server_won IS NOT NULL"):
            brk[r[0]][0] += 1 - r[1]
            brk[r[0]][1] += 1
    except sqlite3.OperationalError:
        pass
    matches = con.execute("""
        SELECT m.*, t.name AS tname, t.category, t.surface, t.indoor_outdoor, t.start_date, t.end_date,
               t.tournament_key, l.live_id, l.match_date
        FROM matches m JOIN tournaments t USING(tournament_key) LEFT JOIN match_links l USING(match_id)
        WHERE m.p1_id IS NOT NULL AND m.p2_id IS NOT NULL AND m.status IN ('PC','IP','TP')
        ORDER BY t.start_date DESC, m.draw DESC, m.round DESC""").fetchall()

    nxt = defaultdict(lambda: [0, 0])                # (match_id, player_id) -> [held next, followed]
    for prow in bpf.values():
        for r in prow:
            if r["next_held"] is not None:
                nxt[(r["match_id"], r["player_id"])][0] += r["next_held"]
                nxt[(r["match_id"], r["player_id"])][1] += 1

    odds = {}                                       # match_id -> Pinnacle open/close summary (odds.py)
    try:
        for r in con.execute("SELECT match_id, odds FROM match_odds WHERE odds IS NOT NULL AND odds != '{}'"):
            odds[r[0]] = json.loads(r[1])
    except sqlite3.OperationalError:
        pass
    snx = defaultdict(lambda: [0, 0])                # (match_id, player_id) -> [broke next, followed]
    for prow in sbf.values():
        for r in prow:
            if r["next_broke"] is not None:
                snx[(r["match_id"], r["player_id"])][0] += r["next_broke"]
                snx[(r["match_id"], r["player_id"])][1] += 1

    per = defaultdict(list)
    for m in matches:
        per[m["p1_id"]].append(m)
        per[m["p2_id"]].append(m)

    index = []
    for pid, ms in per.items():
        p = players.get(pid)
        if not p:
            continue
        tour = "wta" if pid in women else "atp"
        rk, hist = lookups[tour]
        ranking = rk.get((norm(p["name"]), (p["nationality"] or "").upper()))
        played = wins = 0                           # completed matches, for the players index
        results, upcoming = [], []
        mkey = (norm(p["name"]), (p["nationality"] or "").upper())
        for m in ms:
            me_first = m["p1_id"] == pid
            opp = m["p2_id"] if me_first else m["p1_id"]
            o = players.get(opp, {})
            seed = m["p1_seed"] if me_first else m["p2_seed"]
            entry = m["p1_entry"] if me_first else m["p2_entry"]
            day = m["match_date"] or m["start_date"]
            okey = (norm(o.get("name")), (o.get("nationality") or "").upper())
            base = {"t": m["tname"], "tid": m["tournament_key"].lower(), "cat": m["category"], "surf": surf_label(m["surface"], m["indoor_outdoor"]),
                    "draw": m["draw"], "rd": m["round_name"], "rn": m["round"], "date": m["match_date"] or m["start_date"],
                    "opp": opp, "opp_name": o.get("name"), "opp_nat": o.get("nationality"),
                    "opp_rank": rank_on(hist, okey, day), "rank": rank_on(hist, mkey, day), "seed": seed, "entry": entry,
                    "wk": week_of(m["start_date"]) if m["start_date"] else None, "mid": m["match_id"]}
            if m["status"] != "PC" or m["winner_id"] is None:
                upcoming.append({**base, "status": m["status"]})
                continue
            if m["result_note"] == "WO":
                results.append({**base, "res": "W" if m["winner_id"] == pid else "L", "score": "W/O"})
                continue
            won = m["winner_id"] == pid
            sets = [(a, b, k) if won else (b, a, k) for a, b, k in parse_score(m["score"])]
            mine, theirs = stats.get((m["match_id"], pid)), stats.get((m["match_id"], opp))
            played += 1
            wins += won
            one = Acc()
            one.add(won, sets, mine, theirs)
            st = one.row("") if one.st_m else None
            results.append({**base, "res": "W" if won else "L",
                            "score": ((m["score"] if won else flip_score(m["score"])) or "") + (" RET" if m["result_note"] == "RET" else " W/O" if m["result_note"] in ("WO", "W/O") and not m["score"] else ""),
                            "st": {k: st[k] for k in PAGE_STATS} if st else None,
                            "mbc": nxt.get((m["match_id"], pid)), "sbp": snx.get((m["match_id"], pid)),
                            "hb": hold_break(m["match_id"], pid, opp, sets),
                            "ml": ml_side(odds.get(m["match_id"]), 0 if me_first else 1),
                            "mlb": ((odds.get(m["match_id"]) or {}).get("ml") or {}).get("book") and "MB",
                            "tot": total_side(odds.get(m["match_id"]), m["score"], m["result_note"])})
        newest = lambda r: (r["date"] or "", r["draw"] == "M", r["rn"] or 0)   # main draw comes after qualifying
        results.sort(key=newest, reverse=True)
        upcoming.sort(key=newest)
        bio = None
        b = bios.get(ranking["player_key"]) if ranking and tour == "atp" else None
        if tour == "wta" and ranking and ranking.get("birth_date"):     # the WTA list carries birth dates
            b = {"birth_date": ranking["birth_date"]}
        if b:
            bio = {k: b.get(k) for k in ("birth_date", "birthplace", "height_cm", "plays", "backhand", "turned_pro",
                                         "career_high", "career_high_date")}
            if b.get("birth_date"):
                try:
                    bio["age"] = age_today(b["birth_date"], today)
                except ValueError:
                    pass
        doc = {
            "id": pid, "name": p["name"], "nat": p["nationality"], "bio": bio, "tour": tour,
            "itf_age": p.get("age"),
            "itf_url": ("https://www.world.tennis" + p["profile_link"]) if p.get("profile_link") else None,
            "ranking": {k: ranking[k] for k in ("rank", "tied", "points", "age", "movement", "week", "url", "player_key")} if ranking else None,
            "results": compact(results[:RESULTS_SHOWN]),
            "results_total": len(results), "upcoming": upcoming,
            **elo.get(pid, {}),
        }
        (out / f"{pid}.json").write_text(json.dumps(doc, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
        index.append([pid, p["name"], p["nationality"], played, wins, ranking["rank"] if ranking else None, tour])
    index.sort(key=lambda x: (x[5] is None, x[5] or 0, -x[3], x[1]))
    try:                                            # pages of players joined under one id (combine.merge_players) send visitors on
        for old, new in con.execute("SELECT old, new FROM temp.merge_map"):
            (out / f"{old}.json").write_text(json.dumps({"moved": new}), encoding="utf-8")
    except sqlite3.OperationalError:
        pass
    # ATP / WTA player id -> our player page, so the rankings pages can link to us
    for tour in ("atp", "wta"):
        rk = lookups[tour][0]
        tmap = {}
        for pid, p in players.items():
            if pid not in per or (pid in women) != (tour == "wta"):
                continue
            r = rk.get((norm(p["name"]), (p["nationality"] or "").upper()))
            if r:
                tmap[r["player_key"]] = pid
        (out / f"{tour}_map.json").write_text(json.dumps(tmap, separators=(",", ":")), encoding="utf-8")
    (out / "index.json").write_text(json.dumps({"cols": ["id", "name", "nat", "m", "w", "rank", "tour"], "players": index},
                                               separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    print(f"exported {len(index)} player profiles -> docs/players/")
    return {r[1]: r[0] for r in index}
