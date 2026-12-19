"""Merge the live database with the past-season files (data/history/*.db) into one temporary
database for building the site, so draws, player pages, splits and head-to-heads cover every season.

Past-season files keep match statistics compactly (stats_wide: one row per player per match);
here they are expanded into match_stats, the layout the page builders read.
The live database is never changed.
"""
import shutil
import sqlite3
import tempfile
from pathlib import Path

from . import db

ROOT = Path(__file__).resolve().parent.parent
HIST = ROOT / "data" / "history"
TABLES = ["tournaments", "draws", "players", "matches", "match_links", "match_stats",
          "games", "bp_followups", "bp_saved_followups"]
WIDE = [("aces", "Aces"), ("df", "Double Faults"), ("fs_pct", "First Serve Percentage"), ("spp", "Serve Points Played"),
        ("fsw", "First Serve Points Won"), ("ssw", "Second Serve Points Won"), ("bpo", "Break Point Opportunities"),
        ("bpc", "Break Points Conversions"), ("pw", "Points Won"), ("rpp", "Return Points Played"),
        ("fsrw", "First Serve Return Points Won"), ("ssrw", "Second Serve Return Points Won")]


def cols(con, schema, table):
    return [r[1] for r in con.execute(f"PRAGMA {schema}.table_info({table})")]


def build(live=ROOT / "data" / "tennis.db", fuzzy=True):
    """Returns a connection to the merged database (a temporary file)."""
    tmp = Path(tempfile.mkdtemp()) / "export.db"
    src = sqlite3.connect(live)
    dst = sqlite3.connect(tmp)
    src.backup(dst)                                # consistent copy of the live database
    src.close()
    dst.row_factory = sqlite3.Row
    from .stats import STATS_SCHEMA
    dst.executescript(STATS_SCHEMA)
    from . import games
    games.migrate(dst)
    files = sorted(HIST.glob("*.db")) if HIST.exists() else []
    added = 0
    for f in files:
        dst.execute("ATTACH DATABASE ? AS h", (str(f),))
        have = {r[0] for r in dst.execute("SELECT name FROM h.sqlite_master WHERE type='table'")}
        for t in TABLES:
            if t not in have:
                continue
            common = [c for c in cols(dst, "main", t) if c in set(cols(dst, "h", t))]
            if not common:
                continue
            cl = ",".join(common)
            cur = dst.execute(f"INSERT OR IGNORE INTO main.{t} ({cl}) SELECT {cl} FROM h.{t}")
            if t == "matches":
                added += cur.rowcount
        if "stats_wide" in have:
            for col, stat in WIDE:
                dst.execute(f"""INSERT OR IGNORE INTO main.match_stats (match_id, set_number, player_id, stat, value, value_display)
                                SELECT match_id, 0, player_id, ?, {col}, CAST({col} AS TEXT) FROM h.stats_wide WHERE {col} IS NOT NULL""",
                            (stat,))
        dst.commit()
        dst.execute("DETACH DATABASE h")
    print(f"combined: {len(files)} past-season files, {added} matches added", flush=True)
    merge_players(dst, fuzzy)
    oddspapi_history(dst, files)
    fill_closing_odds(dst, files)
    from . import pinsnap                      # opening / closing lines from our own Pinnacle checks
    pinsnap.fill(dst, files)
    return dst


def oddspapi_history(con, files):
    """OddsPapi's Pinnacle history from the one-time backfill (scraper/oddshist.py, oddspapi-<year>.db), for
    matches the live database has no OddsPapi lines for."""
    con.execute("""CREATE TABLE IF NOT EXISTS match_odds (match_id INTEGER PRIMARY KEY, fixture_id TEXT, start_time TEXT,
                   swapped INTEGER, fx_status INTEGER, odds TEXT, tries INTEGER DEFAULT 0, fetched_at TEXT)""")
    n = 0
    for f in files:
        if not f.name.startswith("oddspapi-"):
            continue
        con.commit()
        con.execute("ATTACH DATABASE ? AS h", (str(f),))
        try:
            cur = con.execute("""INSERT INTO match_odds (match_id, fixture_id, start_time, swapped, fx_status, odds)
                                 SELECT match_id, fixture_id, start_time, swapped, fx_status, odds FROM h.match_odds
                                 WHERE odds IS NOT NULL AND odds != '{}' AND true
                                 ON CONFLICT(match_id) DO UPDATE SET odds=excluded.odds, fixture_id=excluded.fixture_id,
                                 start_time=excluded.start_time, swapped=excluded.swapped
                                 WHERE match_odds.odds IS NULL OR match_odds.odds = '{}'""")
            n += cur.rowcount
            con.commit()
        finally:
            con.execute("DETACH DATABASE h")
    if n:
        print(f"combined: {n} matches with OddsPapi Pinnacle history from the backfill", flush=True)


def fill_closing_odds(con, files):
    """Closing prices from the Tennis API (scraper/msodds.py) for matches OddsPapi has nothing for: Pinnacle's
    moneyline and Marathonbet's total games, in the same JSON shape (no opening price). Also turns every price
    to the match's current player order: Tennis API draws can swap the two players once a match is over."""
    import json
    from .odds import flip
    con.execute("""CREATE TABLE IF NOT EXISTS match_odds (match_id INTEGER PRIMARY KEY, fixture_id TEXT, start_time TEXT,
                   swapped INTEGER, fx_status INTEGER, odds TEXT, tries INTEGER DEFAULT 0, fetched_at TEXT)""")
    p1 = dict(con.execute("SELECT match_id, p1_id FROM matches"))
    try:                                              # ids stored before merge_players joined them
        moved = dict(con.execute("SELECT old, new FROM temp.merge_map"))
    except sqlite3.OperationalError:
        moved = {}
    ms = {}                                           # match id -> {"ml": [k1, k2] (current order), "tot": [...]}
    for f in files:
        if not f.name.startswith(("odds-", "itfodds-")):
            continue
        con.execute("ATTACH DATABASE ? AS o", (str(f),))
        cols = [c[1] for c in con.execute("PRAGMA o.table_info(ms_odds)")]
        pcol = "p1_id" if "p1_id" in cols else "NULL"
        for mid, book, k1, k2, total, unit, kov, kun, was in con.execute(
                f"SELECT match_id, book, k1, k2, total, total_unit, k_over, k_under, {pcol} FROM o.ms_odds"):
            d = ms.setdefault(mid, {})
            if was is not None and mid in p1 and moved.get(was, was) != p1[mid]:
                k1, k2 = k2, k1
            if book == "Pinnacle":
                d["ml"] = [k1, k2]
            elif book == "Marathonbet":
                if k1 and k2:
                    d["mb"] = [k1, k2]                # moneyline when Pinnacle has none
                if total is not None and (unit or "games") == "games":
                    d["tot"] = [total, kov, kun]
        con.commit()
        con.execute("DETACH DATABASE o")
    fixed = 0
    for mid, raw in con.execute("SELECT match_id, odds FROM match_odds WHERE odds IS NOT NULL AND odds != '{}'").fetchall():
        d = json.loads(raw)
        cur = p1.get(mid)
        turn = False
        if d.get("p1") is not None and cur is not None:
            turn = moved.get(d["p1"], d["p1"]) != cur
        elif (d.get("ml") or {}).get("c") and (ms.get(mid) or {}).get("ml"):
            c, k = d["ml"]["c"], ms[mid]["ml"]          # older rows without "p1": side with the later Tennis API price
            turn = abs(c[0] - k[1]) + abs(c[1] - k[0]) < abs(c[0] - k[0]) + abs(c[1] - k[1])
        if turn:
            d = flip(d)
            d["p1"] = cur
        # last check against the Tennis API's own prices (Pinnacle, else Marathonbet), which are in the current
        # player order: when the two clearly disagree on who is favourite, the OddsPapi line is the wrong way round
        k = (ms.get(mid) or {}).get("ml") or (ms.get(mid) or {}).get("mb")
        c = (d.get("ml") or {}).get("c")
        if k and c and c[0] and c[1] and k[0] and k[1]:
            clear = max(c) / min(c) > 1.5 and max(k) / min(k) > 1.5
            if clear and (c[0] < c[1]) != (k[0] < k[1]):
                d = flip(d)
                d["p1"] = cur
                turn = True
        if turn:
            con.execute("UPDATE match_odds SET odds=? WHERE match_id=?", (json.dumps(d, separators=(",", ":")), mid))
            fixed += 1
    rows = []
    for mid, d in ms.items():
        o = {"src": "ms"}
        if "ml" in d:
            o["ml"] = {"o": None, "c": d["ml"]}
        elif "mb" in d:
            o["ml"] = {"o": None, "c": d["mb"], "book": "Marathonbet"}
        if "tot" in d:
            o["tot"] = {"o": None, "c": d["tot"], "book": "Marathonbet"}
        if len(o) > 1:
            rows.append((mid, json.dumps(o, separators=(",", ":"))))
    before = con.total_changes
    con.executemany("INSERT OR IGNORE INTO match_odds (match_id, odds) VALUES (?, ?)", rows)
    added = con.total_changes - before
    con.commit()
    print(f"combined: {added} matches with closing odds from the Tennis API; {fixed} OddsPapi lines turned to the current player order", flush=True)


SYNTH = ((700_000_000_000, 710_000_000_000, "M-"), (710_000_000_000, 720_000_000_000, "W-"))   # Tennis API men / women
REFS = (("matches", ("p1_id", "p2_id", "winner_id")), ("match_stats", ("player_id",)),
        ("games", ("server_id", "returner_id")), ("bp_followups", ("player_id", "opponent_id")),
        ("bp_saved_followups", ("player_id", "opponent_id")))


def merge_players(con, fuzzy=True):
    """A player who appears under a Tennis API id (ATP / WTA / Challenger) and under an ITF id (ITF events)
    becomes one player: the API id is replaced by the ITF id wherever it is used. Matched on name and
    country, only when exactly one ITF player of the same sex has that name and country."""
    from .players import norm
    itf = {}
    for lo, hi, pre in SYNTH:
        for pid, name, nat in con.execute(
                f"""SELECT player_id, name, nationality FROM players WHERE player_id < 700000000000 AND player_id IN
                    (SELECT p1_id FROM matches WHERE tournament_key LIKE '{pre}%' UNION
                     SELECT p2_id FROM matches WHERE tournament_key LIKE '{pre}%')"""):
            itf.setdefault((pre, norm(name), (nat or "").upper()), []).append(pid)
    pairs = []
    for lo, hi, pre in SYNTH:
        for pid, name, nat in con.execute("SELECT player_id, name, nationality FROM players WHERE player_id >= ? AND player_id < ?", (lo, hi)):
            hit = itf.get((pre, norm(name), (nat or "").upper()), [])
            if len(hit) == 1:
                pairs.append((hit[0], pid))
    exact = len(pairs)
    merges = ROOT / "data" / "player_merges.json"      # other spellings of the same player (scraper/fuzzymerge.py)
    if fuzzy and merges.exists():
        import json
        have = {r[0] for r in con.execute("SELECT player_id FROM players")}
        done = {old for _, old in pairs}
        pairs += [(p["itf_id"], p["api_id"]) for p in json.loads(merges.read_text())["pairs"]
                  if p["api_id"] in have and p["itf_id"] in have and p["api_id"] not in done]
    con.execute("CREATE TEMP TABLE merge_map (old INTEGER PRIMARY KEY, new INTEGER)")
    con.executemany("INSERT INTO merge_map (new, old) VALUES (?, ?)", pairs)
    for table, columns in REFS:
        for c in columns:
            con.execute(f"UPDATE OR IGNORE {table} SET {c} = (SELECT new FROM merge_map WHERE old = {c}) "
                        f"WHERE {c} IN (SELECT old FROM merge_map)")
    con.execute("DELETE FROM players WHERE player_id IN (SELECT old FROM merge_map)")
    con.commit()
    print(f"combined: {len(pairs)} players joined across their ITF and Tennis API ids "
          f"({exact} same name and country, {len(pairs) - exact} from data/player_merges.json)", flush=True)
