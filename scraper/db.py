"""SQLite storage for the tennis database (data/tennis.db)."""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "tennis.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS tournaments (
  tournament_key    TEXT PRIMARY KEY,     -- e.g. M-ITF-SGP-2026-005
  itf_tournament_id INTEGER,
  name              TEXT,
  tour              TEXT,                 -- ITF / CHALLENGER / ATP
  category          TEXT,                 -- M15, M25, ...
  prize_money       TEXT,
  nation            TEXT,
  city              TEXT,
  surface           TEXT,
  indoor_outdoor    TEXT,
  start_date        TEXT,
  end_date          TEXT,
  url               TEXT
);
CREATE TABLE IF NOT EXISTS draws (
  tournament_key TEXT REFERENCES tournaments(tournament_key),
  draw           TEXT,                    -- Q = qualifying, M = main draw
  event_id       INTEGER,
  rounds         INTEGER,                 -- number of rounds in the bracket
  first_round_matches INTEGER,
  updated_at     TEXT,
  PRIMARY KEY (tournament_key, draw)
);
CREATE TABLE IF NOT EXISTS players (
  player_id   INTEGER PRIMARY KEY,        -- ITF player id
  name        TEXT,
  nationality TEXT
);
CREATE TABLE IF NOT EXISTS matches (
  match_id        INTEGER PRIMARY KEY,    -- ITF match id
  tournament_key  TEXT REFERENCES tournaments(tournament_key),
  draw            TEXT,                   -- Q / M
  round           INTEGER,
  round_name      TEXT,
  draw_position   INTEGER,
  status          TEXT,                   -- PC played, IP in progress, TP to be played, NP not played
  result_note     TEXT,                   -- BYE, WO (walkover), RET (retired), ...
  p1_id INTEGER REFERENCES players(player_id), p1_seed INTEGER, p1_entry TEXT,
  p2_id INTEGER REFERENCES players(player_id), p2_seed INTEGER, p2_entry TEXT,
  winner_id INTEGER REFERENCES players(player_id),
  score           TEXT,                   -- from the winner's side, e.g. 6-4 3-6 [10-7]
  updated_at      TEXT
);
CREATE INDEX IF NOT EXISTS ix_matches_t  ON matches(tournament_key, draw, round);
CREATE INDEX IF NOT EXISTS ix_matches_p1 ON matches(p1_id);
CREATE INDEX IF NOT EXISTS ix_matches_p2 ON matches(p2_id);
CREATE TABLE IF NOT EXISTS runs (
  started_at TEXT, finished_at TEXT, tournaments INTEGER, draws INTEGER,
  matches INTEGER, errors INTEGER, note TEXT
);

CREATE VIEW IF NOT EXISTS match_list AS
SELECT m.match_id, t.name AS tournament, t.category, t.surface, t.start_date,
       CASE m.draw WHEN 'Q' THEN 'Qualifying' ELSE 'Main draw' END AS draw,
       m.round_name, m.draw_position, m.status, m.result_note,
       p1.name AS player1, p1.nationality AS p1_nat, m.p1_seed, m.p1_entry,
       p2.name AS player2, p2.nationality AS p2_nat, m.p2_seed, m.p2_entry,
       w.name AS winner, m.score
FROM matches m
JOIN tournaments t USING (tournament_key)
LEFT JOIN players p1 ON p1.player_id = m.p1_id
LEFT JOIN players p2 ON p2.player_id = m.p2_id
LEFT JOIN players w  ON w.player_id  = m.winner_id;
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path=DB_PATH):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    migrate_players(con)
    return con


def upsert_tournament(con, t):
    con.execute(
        """INSERT INTO tournaments VALUES (:tournament_key,:itf_tournament_id,:name,:tour,:category,:prize_money,
             :nation,:city,:surface,:indoor_outdoor,:start_date,:end_date,:url)
           ON CONFLICT(tournament_key) DO UPDATE SET
             itf_tournament_id=COALESCE(excluded.itf_tournament_id, itf_tournament_id),
             name=excluded.name, category=excluded.category, prize_money=excluded.prize_money,
             nation=excluded.nation, city=excluded.city, surface=excluded.surface,
             indoor_outdoor=excluded.indoor_outdoor, start_date=excluded.start_date,
             end_date=excluded.end_date, url=excluded.url""",
        t,
    )


def upsert_draw(con, d):
    con.execute(
        """INSERT INTO draws VALUES (:tournament_key,:draw,:event_id,:rounds,:first_round_matches,:updated_at)
           ON CONFLICT(tournament_key, draw) DO UPDATE SET event_id=excluded.event_id, rounds=excluded.rounds,
             first_round_matches=excluded.first_round_matches, updated_at=excluded.updated_at""",
        d,
    )


def upsert_player(con, pid, name, nat, link=None):
    con.execute(
        """INSERT INTO players (player_id, name, nationality, profile_link) VALUES (?,?,?,?)
           ON CONFLICT(player_id) DO UPDATE SET name=excluded.name, nationality=excluded.nationality,
             profile_link=COALESCE(excluded.profile_link, players.profile_link)""",
        (pid, name, nat, link),
    )


def migrate_players(con):
    """Columns added after the first version of the database."""
    have = {r[1] for r in con.execute("PRAGMA table_info(players)")}
    for col, typ in (("profile_link", "TEXT"), ("age", "INTEGER"), ("age_checked", "TEXT")):
        if col not in have:
            con.execute(f"ALTER TABLE players ADD COLUMN {col} {typ}")
    con.commit()


def upsert_match(con, m):
    con.execute(
        """INSERT INTO matches VALUES (:match_id,:tournament_key,:draw,:round,:round_name,:draw_position,:status,
             :result_note,:p1_id,:p1_seed,:p1_entry,:p2_id,:p2_seed,:p2_entry,:winner_id,:score,:updated_at)
           ON CONFLICT(match_id) DO UPDATE SET round=excluded.round, round_name=excluded.round_name,
             draw_position=excluded.draw_position, status=excluded.status, result_note=excluded.result_note,
             p1_id=excluded.p1_id, p1_seed=excluded.p1_seed, p1_entry=excluded.p1_entry,
             p2_id=excluded.p2_id, p2_seed=excluded.p2_seed, p2_entry=excluded.p2_entry,
             winner_id=excluded.winner_id, score=excluded.score,
             updated_at=CASE WHEN matches.status IS excluded.status AND matches.score IS excluded.score
                              AND matches.winner_id IS excluded.winner_id
                              AND matches.p1_id IS excluded.p1_id AND matches.p2_id IS excluded.p2_id
                             THEN matches.updated_at ELSE excluded.updated_at END""",
        m,
    )
