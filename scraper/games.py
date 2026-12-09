"""Game-by-game records from the ITF point-by-point data, and the "missed break chance"
follow-ups built from them.

A missed break chance: a (non-tiebreak) game in which the returner had at least one break
point but the server held. The follow-up is the returner's next service game in the match
(carrying into the next set): did he hold, and how many break points did he face?
"""
import unicodedata

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
  match_id     INTEGER REFERENCES matches(match_id),
  set_no       INTEGER,
  game_no      INTEGER,
  server_id    INTEGER REFERENCES players(player_id),
  returner_id  INTEGER REFERENCES players(player_id),
  server_won   INTEGER,          -- 1 = held, 0 = broken
  bp_chances   INTEGER,          -- break points the returner had in this game
  tiebreak     INTEGER,
  points       TEXT,             -- 'S'/'R' per point: won by server / returner
  PRIMARY KEY (match_id, set_no, game_no)
);
CREATE TABLE IF NOT EXISTS bp_followups (
  match_id      INTEGER REFERENCES matches(match_id),
  player_id     INTEGER REFERENCES players(player_id),   -- the returner who missed the chance
  opponent_id   INTEGER REFERENCES players(player_id),
  set_no        INTEGER,
  game_no       INTEGER,
  bps_missed    INTEGER,
  next_set      INTEGER,         -- his next service game (NULL if the match ended first)
  next_game     INTEGER,
  next_held     INTEGER,
  next_bp_faced INTEGER,
  PRIMARY KEY (match_id, player_id, set_no, game_no)
);
CREATE TABLE IF NOT EXISTS bp_saved_followups (
  match_id       INTEGER REFERENCES matches(match_id),
  player_id      INTEGER REFERENCES players(player_id),  -- the server who saved break point(s) and held
  opponent_id    INTEGER REFERENCES players(player_id),
  set_no         INTEGER,
  game_no        INTEGER,
  bps_saved      INTEGER,
  next_set       INTEGER,        -- the opponent's next service game (NULL if the match ended first)
  next_game      INTEGER,
  next_broke     INTEGER,        -- 1 = he broke serve in that game
  next_bp_chances INTEGER,       -- break points he had in that game
  PRIMARY KEY (match_id, player_id, set_no, game_no)
);
"""


def migrate(con):
    con.executescript(SCHEMA)


def norm(name):
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    return " ".join(s.lower().replace("-", " ").split())


def break_points(seq):
    """seq: 'S'/'R' per point. Returns how many break points the returner had (ad scoring)."""
    sv = rt = bps = 0
    for w in seq:
        if rt >= 3 and rt > sv:
            bps += 1
        if w == "S":
            sv += 1
        else:
            rt += 1
    return bps


def collapse_point_games(games):
    """Split the compact records, folding a match tiebreak back into one game.

    The ITF feed stores a match tiebreak (e.g. [13-11] in place of a 3rd set) as one
    "game" per point. A set where every game has a single point is that case: it is
    turned into one tiebreak game (server = first server, points = winner side per point).
    """
    rows = []
    for g in games:
        parts = str(g).split("|")
        if len(parts) == 6:
            rows.append(parts)
    out, by_set = [], {}
    for r in rows:
        by_set.setdefault(r[0], []).append(r)
    for set_no, rs in by_set.items():
        if len(rs) > 1 and all(len(r[5]) == 1 for r in rs):
            rs.sort(key=lambda r: int(r[1]))
            pts = "".join(r[5] for r in rs)
            a, b = pts.count("1"), pts.count("2")
            win = "1" if a > b else "2" if b > a else "0"
            out.append([set_no, "1", rs[0][2], win, "1", pts])
        else:
            out.extend(rs)
    return out


def ingest_match(con, match_id, p1, p2, pbp):
    """Store one match's games from the compact point-by-point record."""
    games = (pbp or {}).get("games") or []
    if isinstance(games, str):
        games = [games]
    if not games:
        return 0
    # side order -> our player id: by name when the names match, else 1 = top line of the draw
    names = (pbp or {}).get("names") or {}
    ours = {}
    for pid in (p1, p2):
        r = con.execute("SELECT name FROM players WHERE player_id=?", (pid,)).fetchone() if pid else None
        if r:
            ours[norm(r[0])] = pid
    side = {}
    for order in ("1", "2"):
        side[order] = ours.get(norm(names.get(order))) or (p1 if order == "1" else p2)
    if side["1"] == side["2"]:
        side = {"1": p1, "2": p2}
    con.execute("DELETE FROM games WHERE match_id=?", (match_id,))
    n = 0
    for set_no, game_no, srv, win, tb, pts in collapse_point_games(games):
        server, returner = side.get(srv), side.get("2" if srv == "1" else "1")
        tb = int(tb)
        seq = "".join("S" if c == srv else "R" for c in pts) if not tb else pts
        con.execute("INSERT OR REPLACE INTO games VALUES (?,?,?,?,?,?,?,?,?)",
                    (match_id, int(set_no), int(game_no), server, returner,
                     None if win == "0" else int(win == srv), 0 if tb else break_points(seq), tb, seq))
        n += 1
    return n


def compute_followups(con):
    """Rebuild bp_followups from the games table."""
    con.execute("DELETE FROM bp_followups")
    con.execute("DELETE FROM bp_saved_followups")
    matches = [r[0] for r in con.execute("SELECT DISTINCT match_id FROM games")]
    total = 0
    for mid in matches:
        gs = con.execute("""SELECT set_no, game_no, server_id, returner_id, server_won, bp_chances
                            FROM games WHERE match_id=? AND tiebreak=0 ORDER BY set_no, game_no""", (mid,)).fetchall()
        for i, (s, g, server, returner, held, bps) in enumerate(gs):
            if not bps or held != 1 or returner is None:
                continue
            nxt = next((x for x in gs[i + 1:] if x[2] == returner), None)
            con.execute("INSERT OR REPLACE INTO bp_followups VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (mid, returner, server, s, g, bps,
                         nxt[0] if nxt else None, nxt[1] if nxt else None,
                         nxt[4] if nxt else None, nxt[5] if nxt else None))
            total += 1
        # the opposite angle: he saved break point(s) and held -> did he break in the opponent's next service game?
        for i, (s, g, server, returner, held, bps) in enumerate(gs):
            if not bps or held != 1 or server is None:
                continue
            nxt = next((x for x in gs[i + 1:] if x[3] == server), None)
            con.execute("INSERT OR REPLACE INTO bp_saved_followups VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (mid, server, returner, s, g, bps,
                         nxt[0] if nxt else None, nxt[1] if nxt else None,
                         (1 - nxt[4]) if nxt and nxt[4] is not None else None, nxt[5] if nxt else None))
    con.commit()
    return total
