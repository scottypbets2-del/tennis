"""Load ATP Challenger tournaments collected on the home PC (data/challenger/<year>/<id>.json, see the
tennis-stats repository's challenger.py) into the same database as the ITF draws.

  tournaments   key C-ATP-<year>-<event id>, name like "CH125 Canberra", tour CHALLENGER
  players       ATP player ids are matched to existing players by name and country (so a player
                who also plays ITF events keeps one page); new ones get an id derived from the ATP id
  matches       one per draw slot (qualifying and main), with seeds, entry tags, scores, winner
  match_stats   whole-match statistics under the same names the ITF matches use
"""
import hashlib
import json
import re
import sqlite3
import unicodedata
from datetime import date, timedelta
from pathlib import Path

from . import db, parse

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / "data" / "challenger"
INDOOR = ROOT / "data" / "challenger_indoor.json"     # event ids known to be played indoors (ATP doesn't say)

SCHEMA = """
CREATE TABLE IF NOT EXISTS challenger_files (
  path TEXT PRIMARY KEY, digest TEXT              -- skip files that haven't changed since the last load
);
CREATE TABLE IF NOT EXISTS atp_players (
  atp_key    TEXT PRIMARY KEY,                       -- e.g. B0PG
  player_id  INTEGER REFERENCES players(player_id)
);
"""
SYNTHETIC = 900_000_000_000      # player ids for ATP-only players: SYNTHETIC + the ATP id read in base 36


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return " ".join(s.lower().replace("-", " ").replace(".", " ").split())


def match_id(year, ev, draw, rnd, pos):
    return 8_000_000_000_000 + (year % 100) * 10_000_000_000 + int(ev) * 100_000 + (1 if draw == "Q" else 2) * 10_000 + rnd * 100 + pos


def seed_entry(tag):
    seed = entry = None
    for part in re.split(r"[/ ]+", tag or ""):
        if part.isdigit():
            seed = int(part)
        elif part:
            entry = part.upper()
    return seed, entry


def score_of(win, lose):
    """Draw-page scores ([[games, tiebreak points], ...] per side) as '7-6(5) 6-4' from the winner's side."""
    sets = []
    for i in range(max(len(win), len(lose))):
        a = win[i] if i < len(win) else ["0"]
        b = lose[i] if i < len(lose) else ["0"]
        try:
            x, y = int(a[0]), int(b[0])
        except (ValueError, IndexError):
            continue
        s = f"{x}-{y}"
        tb = (b[1] if x > y else a[1]) if len(a) > 1 and len(b) > 1 else ""
        tb = tb or (a[1] if len(a) > 1 else "") or (b[1] if len(b) > 1 else "")
        if tb and tb.isdigit() and {x, y} in ({7, 6}, {6, 7}):
            s += f"({tb})"
        sets.append(s)
    return " ".join(sets)


def complete_set(x, y):
    return (max(x, y) >= 6 and abs(x - y) >= 2) or {x, y} == {7, 6}


class Players:
    def __init__(self, con):
        self.con = con
        con.executescript(SCHEMA)
        self.known = dict(con.execute("SELECT atp_key, player_id FROM atp_players"))
        self.by_name = {}
        for pid, name, nat in con.execute("SELECT player_id, name, nationality FROM players WHERE player_id < ?", (SYNTHETIC,)):
            self.by_name.setdefault((norm(name), (nat or "").upper()), []).append(pid)

    def id(self, key, name, country):
        if not key:
            return None
        if key in self.known:
            pid = self.known[key]
        else:
            hits = self.by_name.get((norm(name), (country or "").upper()), [])
            pid = hits[0] if len(hits) == 1 else SYNTHETIC + int(key, 36)
            self.con.execute("INSERT OR REPLACE INTO atp_players VALUES (?,?)", (key, pid))
            self.known[key] = pid
        if pid >= SYNTHETIC or not self.con.execute("SELECT 1 FROM players WHERE player_id=?", (pid,)).fetchone():
            db.upsert_player(self.con, pid, name, (country or "").upper() or None)
        return pid


def load_file(con, doc, players, indoor, stamp):
    year, ev = int(doc["year"]), str(doc["id"])
    key = f"C-ATP-{year}-{ev}"
    city = (doc.get("venue") or doc.get("name") or "").split(",")[0].strip()
    cat = doc.get("category")
    start = doc.get("start")
    if start and date.fromisoformat(start).weekday() == 6:      # listed from the Sunday: the week is the Monday's
        start = (date.fromisoformat(start) + timedelta(days=1)).isoformat()
    db.upsert_tournament(con, {
        "tournament_key": key, "itf_tournament_id": None, "name": f"CH{cat} {city}" if cat else f"Challenger {city}",
        "tour": "CHALLENGER", "category": f"CH{cat}" if cat else "CH", "prize_money": doc.get("prize"),
        "nation": doc.get("flag") or None, "city": city, "surface": (doc.get("surface") or "").split()[0] or None,
        "indoor_outdoor": "Indoor" if ev in indoor else "Outdoor", "start_date": start, "end_date": doc.get("end"),
        "url": f"https://www.atptour.com/en/scores/archive/{doc.get('slug')}/{ev}/{year}/draws"})
    names = doc.get("names") or {}
    stats = doc.get("stats") or {}
    for mid_, s in stats.items():                       # stats carry full names too
        for p in s["p"]:
            names.setdefault(p[0], [p[1], p[2]])
    n = 0
    for code, rounds in (doc.get("draws") or {}).items():
        n_rounds = len(rounds)
        first = len(rounds[0]["items"]) if rounds else 0
        for r in rounds:
            rnd = r["n"]
            for pos, it in enumerate(r["items"], start=1):
                sides = (it.get("sides") or []) + [{}, {}]
                ids = []
                for sd in sides[:2]:
                    k = sd.get("key")
                    nm, ctry = names.get(k, [sd.get("short"), sd.get("flag")]) if k else (None, None)
                    ids.append(players.id(k, nm or sd.get("short"), ctry or sd.get("flag")) if k else None)
                (a, b), (p1, p2) = sides[:2], ids
                s1, e1 = seed_entry(a.get("tag"))
                s2, e2 = seed_entry(b.get("tag"))
                winner = p1 if a.get("win") else p2 if b.get("win") else None
                note = score = None
                status = None
                if winner:
                    w, l = (a, b) if winner == p1 else (b, a)
                    score = score_of(w.get("scores") or [], l.get("scores") or []) or None
                    status = "PC"
                    if not score and p1 and p2:
                        note = "WO"
                    elif score:
                        last = score.split()[-1].split("(")[0].split("-")
                        if len(last) == 2 and not complete_set(int(last[0]), int(last[1])):
                            note = "RET"
                    st = stats.get(it.get("stats") or "")
                    if st and st.get("reason") and not note:
                        note = "RET" if "ret" in str(st["reason"]).lower() else note
                mid = match_id(year, ev, code, rnd, pos)
                db.upsert_match(con, {
                    "match_id": mid, "tournament_key": key, "draw": code, "round": rnd,
                    "round_name": parse.round_name(code, rnd, n_rounds, len(r["items"])), "draw_position": pos,
                    "status": status, "result_note": note,
                    "p1_id": p1, "p1_seed": s1, "p1_entry": e1, "p2_id": p2, "p2_seed": s2, "p2_entry": e2,
                    "winner_id": winner, "score": score, "updated_at": stamp})
                n += 1
                st = stats.get(it.get("stats") or "")
                if st and p1 and p2:
                    by_key = {p[0]: p for p in st["p"]}
                    for sd, pid in ((a, p1), (b, p2)):
                        rec = by_key.get(sd.get("key"))
                        if not rec:
                            continue
                        for stat, v in (rec[4] or {}).items():
                            con.execute("""INSERT INTO match_stats (match_id, set_number, player_id, stat, value, value_display)
                                           VALUES (?,0,?,?,?,?) ON CONFLICT(match_id, set_number, player_id, stat)
                                           DO UPDATE SET value=excluded.value, value_display=excluded.value_display""",
                                        (mid, pid, stat, v, str(v)))
                    con.execute("""INSERT INTO match_links (match_id, live_id, match_date, live_status, stats_tries, has_stats, checked_at)
                                   VALUES (?,?,?,?,1,1,?) ON CONFLICT(match_id) DO UPDATE SET has_stats=1, live_id=excluded.live_id""",
                                (mid, f"atp:{year}/{ev}/{it['stats'].lower()}", None, "complete", stamp))
        db.upsert_draw(con, {"tournament_key": key, "draw": code, "event_id": None, "rounds": n_rounds,
                             "first_round_matches": first, "updated_at": stamp})
    return n


def ingest(con):
    if not FOLDER.exists():
        return 0
    try:
        indoor = {str(x) for x in json.loads(INDOOR.read_text()).get("events", [])}
    except (OSError, ValueError):
        indoor = set()
    from . import stats as stats_mod                     # makes sure match_stats / match_links exist
    con.executescript(stats_mod.STATS_SCHEMA)
    players = Players(con)
    stamp = db.now()
    files = sorted(p for p in FOLDER.glob("*/*.json"))
    t = m = 0
    seen = dict(con.execute("SELECT path, digest FROM challenger_files"))
    for f in files:
        raw = f.read_bytes()
        digest = hashlib.sha1(raw + json.dumps(sorted(indoor)).encode()).hexdigest()
        rel = str(f.relative_to(FOLDER))
        if seen.get(rel) == digest:
            continue
        try:
            doc = json.loads(raw.decode("utf-8"))
        except ValueError:
            continue
        m += load_file(con, doc, players, indoor, stamp)
        con.execute("INSERT OR REPLACE INTO challenger_files VALUES (?,?)", (rel, digest))
        t += 1
    con.commit()
    if t:
        print(f"challengers: {t} tournaments, {m} draw slots loaded", flush=True)
    return t
