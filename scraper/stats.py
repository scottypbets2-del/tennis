"""Match statistics from the ITF's live-scoring service.

The ITF service refuses requests from cloud servers, so the stats are collected on a
home PC by the private "tennis-stats" repository (collect.ps1, a self-hosted runner),
which saves them as live_stats.json in the "data" release (fetched to data/live_stats.json). This module reads that
file and loads it into the database: match_links (our match <-> the ITF match page)
and match_stats (whole-match figures per player).
"""
import json
import unicodedata
from pathlib import Path

LIVE_FILE = Path(__file__).resolve().parent.parent / "data" / "live_stats.json"
MATCH_PAGE = "https://www.world.tennis/en/match/?matchId="

STATS_SCHEMA = """
CREATE TABLE IF NOT EXISTS match_stats (
  match_id      INTEGER REFERENCES matches(match_id),
  set_number    INTEGER,          -- 0 = whole match
  player_id     INTEGER REFERENCES players(player_id),
  stat          TEXT,             -- e.g. 'Aces', 'First Serve Percentage'
  value         REAL,
  value_display TEXT,
  PRIMARY KEY (match_id, set_number, player_id, stat)
);
CREATE TABLE IF NOT EXISTS match_links (
  match_id     INTEGER PRIMARY KEY REFERENCES matches(match_id),
  live_id      TEXT,             -- id in the ITF live-scoring service (and its match page)
  match_date   TEXT,
  live_status  TEXT,
  stats_tries  INTEGER DEFAULT 0,
  has_stats    INTEGER DEFAULT 0,
  checked_at   TEXT
);
"""


def migrate(con):
    con.executescript(STATS_SCHEMA)


def norm(name):
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    return " ".join(s.lower().replace("-", " ").split())


def parse_tennis_id(tid):
    """'M-ITF-PAK-2026-004-S-Q-2-32-001-<guid>' -> ('M-ITF-PAK-2026-004', 'Q', 2, 1)"""
    p = (tid or "").split("-")
    if len(p) < 10 or p[5] != "S" or p[6] not in ("Q", "M"):
        return None
    try:
        return "-".join(p[:5]), p[6], int(p[7]), int(p[9])
    except ValueError:
        return None


def value_of(display):
    try:
        return float(str(display).rstrip("%"))
    except (TypeError, ValueError):
        return None


def ingest(con, path=LIVE_FILE):
    """Load data/live_stats.json (written by the home-PC collector) into the database."""
    from . import games
    migrate(con)
    games.migrate(con)
    if not Path(path).exists():
        print("stats: no live_stats.json yet (the home-PC collector hasn't run)", flush=True)
        return 0
    doc = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    linked = with_stats = with_pbp = 0
    for live_id, rec in (doc.get("matches") or {}).items():
        key = parse_tennis_id(rec.get("tennisId"))
        if not key:
            continue
        row = con.execute("SELECT match_id, p1_id, p2_id FROM matches WHERE tournament_key=? AND draw=? AND round=? AND draw_position=?",
                          key).fetchone()
        if not row:
            continue
        match_id, p1, p2 = row
        rows = rec.get("stats") or []
        if isinstance(rows, dict):           # a single row can arrive as an object
            rows = [rows]
        con.execute(
            """INSERT INTO match_links VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(match_id) DO UPDATE SET live_id=excluded.live_id, match_date=excluded.match_date,
                 live_status=excluded.live_status, stats_tries=excluded.stats_tries,
                 has_stats=MAX(match_links.has_stats, excluded.has_stats), checked_at=excluded.checked_at""",
            (match_id, live_id, rec.get("date"), rec.get("status"), rec.get("tries") or 0,
             1 if rows else 0, rec.get("checked")))
        linked += 1
        if rec.get("pbp") and games.ingest_match(con, match_id, p1, p2, rec["pbp"]):
            with_pbp += 1
        if not rows:
            continue
        names = {}
        for pid in (p1, p2):
            r = con.execute("SELECT name FROM players WHERE player_id=?", (pid,)).fetchone() if pid else None
            if r:
                names[pid] = norm(r[0])
        for s in rows:
            who = norm(s.get("n"))
            pid = next((p for p, n in names.items() if n == who), None)
            if pid is None:                  # fall back to side order: 1 = top line of the draw
                pid = p1 if s.get("o") == 1 else p2 if s.get("o") == 2 else None
            stat = (s.get("s") or "").strip()
            if pid is None or not stat:
                continue
            con.execute(
                """INSERT INTO match_stats VALUES (?,?,?,?,?,?)
                   ON CONFLICT(match_id, set_number, player_id, stat) DO UPDATE SET
                     value=excluded.value, value_display=excluded.value_display""",
                (match_id, 0, pid, stat, value_of(s.get("v")), s.get("v")))
        with_stats += 1
    con.commit()
    followups = games.compute_followups(con)
    print(f"stats: {linked} matches linked to the ITF live-scoring service, {with_stats} with statistics, "
          f"{with_pbp} with point-by-point ({followups} missed break chances)", flush=True)
    return with_stats
