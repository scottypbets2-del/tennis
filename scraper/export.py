"""Export the website's data files from the database.

docs/weeks/index.json      the list of weeks (newest first) with their tournaments
docs/weeks-women/...      the same for ITF women
docs/weeks/YYYY-MM-DD.json one file per tour week (the Monday it starts), with that
                           week's tournaments, draws, players and match stats
"""
import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from . import db

# Whole-match stats the website shows (all stats stay in the database's match_stats table)
KEY_STATS = ["Aces", "Double Faults", "First Serve Percentage", "First Serve Points Won", "Second Serve Points Won",
             "Serve Points Played", "Break Point Opportunities", "Break Points Conversions", "Return Games Won",
             "Return Games Played", "Serve Games Won", "Serve Games Played", "Points Won", "total Winners",
             "First Serve Return Points Won", "Second Serve Return Points Won", "Return Points Played"]

DOCS = Path(__file__).resolve().parent.parent / "docs"


def week_of(day_iso):
    d = date.fromisoformat(day_iso)
    return (d - timedelta(days=d.weekday())).isoformat()


def tournament_doc(con, t, used, with_stats):
    draws = {}
    for d in con.execute("SELECT * FROM draws WHERE tournament_key=?", (t["tournament_key"],)):
        draws[d["draw"]] = {"rounds": d["rounds"], "r1": d["first_round_matches"], "m": []}
    for m in con.execute("""SELECT m.*, l.live_id, l.has_stats FROM matches m LEFT JOIN match_links l USING(match_id)
                            WHERE m.tournament_key=? ORDER BY m.draw, m.round, m.draw_position""",
                         (t["tournament_key"],)):
        dr = draws.setdefault(m["draw"], {"rounds": None, "r1": None, "m": []})
        dr["m"].append([m["round"], m["draw_position"], m["status"], m["result_note"] or "",
                        m["p1_id"], m["p1_seed"], m["p1_entry"] or "",
                        m["p2_id"], m["p2_seed"], m["p2_entry"] or "",
                        m["winner_id"], m["score"] or "", m["updated_at"] or "",
                        m["match_id"], m["live_id"] or ""])
        if m["has_stats"]:
            with_stats.append((m["match_id"], m["p1_id"], m["p2_id"]))
        used.update(x for x in (m["p1_id"], m["p2_id"]) if x)
    for dr in draws.values():                   # older rows may lack bracket size: derive it
        if not dr["r1"]:
            dr["r1"] = sum(1 for x in dr["m"] if x[0] == 1)
    return {
        "id": t["tournament_key"].lower(), "key": t["tournament_key"], "name": t["name"],
        "tour": t["tour"], "cat": t["category"], "prize": t["prize_money"], "nat": t["nation"],
        "city": t["city"], "surf": t["surface"] or "", "io": t["indoor_outdoor"] or "",
        "start": t["start_date"], "end": t["end_date"], "url": t["url"], "draws": draws,
    }


def stats_for(con, with_stats):
    stats = {}
    for mid, p1, p2 in with_stats:
        st = {}
        for r in con.execute("SELECT player_id, stat, value FROM match_stats WHERE match_id=? AND set_number=0 AND stat IN (%s)"
                             % ",".join("?" * len(KEY_STATS)), (mid, *KEY_STATS)):
            pair = st.setdefault(r["stat"], [None, None])
            pair[0 if r["player_id"] == p1 else 1] = r["value"]
        if st:
            stats[mid] = [x for k in KEY_STATS for x in st.get(k, [None, None])]   # pairs in KEY_STATS order
    return stats


def odds_for(con, tours):
    """Pinnacle open/close summaries (see odds.py) for this week's matches, sides as in our draw."""
    ids = [m[13] for t in tours for d in t["draws"].values() for m in d["m"]]
    out = {}
    try:
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            for r in con.execute("SELECT match_id, odds FROM match_odds WHERE odds IS NOT NULL AND odds != '{}' AND match_id IN (%s)"
                                 % ",".join("?" * len(chunk)), chunk):
                out[r[0]] = json.loads(r[1])
    except sqlite3.OperationalError:            # no odds table yet
        pass
    return out


TOURS = (("M-", "weeks"), ("W-", "weeks-women"), ("C-", "weeks-challenger"), ("A-", "weeks-atp"), ("T-", "weeks-wta"))     # tournament key prefix -> folder under docs/


def export_tour(con, prefix, out_dir, updated):
    weeks = {}
    for t in con.execute("""SELECT * FROM tournaments WHERE start_date != '' AND tournament_key LIKE ?
                            ORDER BY start_date, category DESC, name""", (prefix + "%",)):
        weeks.setdefault(week_of(t["start_date"]), []).append(t)

    out_dir.mkdir(parents=True, exist_ok=True)
    index = []
    for wk in sorted(weeks, reverse=True):
        used, with_stats = set(), []
        tours = [tournament_doc(con, t, used, with_stats) for t in weeks[wk]]
        players = {}
        for pid in used:
            r = con.execute("SELECT name, nationality FROM players WHERE player_id=?", (pid,)).fetchone()
            if r:
                players[pid] = [r["name"], r["nationality"]]
        doc = {"week": wk, "players": players, "tours": tours,
               "stat_cols": KEY_STATS, "stats": stats_for(con, with_stats), "odds": odds_for(con, tours)}
        (out_dir / f"{wk}.json").write_text(json.dumps(doc, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
        index.append({"week": wk, "end": max(t["end_date"] for t in weeks[wk]),
                      "tours": [{"id": t["tournament_key"].lower(), "name": t["name"]} for t in weeks[wk]]})
    (out_dir / "index.json").write_text(
        json.dumps({"updated": updated, "weeks": index}, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    print(f"exported {len(index)} weeks -> {out_dir}")


def export(con, today=None, docs=DOCS):
    from .stats import migrate
    migrate(con)
    last = con.execute("SELECT finished_at FROM runs ORDER BY finished_at DESC LIMIT 1").fetchone()
    updated = last["finished_at"] if last else db.now()

    for prefix, folder in TOURS:
        export_tour(con, prefix, docs / folder, updated)
    old = docs / "data.json"                    # replaced by the weekly files
    if old.exists():
        old.unlink()
    from . import players                       # player profile pages
    try:
        from . import elo                       # Elo ratings: the rankings page and each player's page
        ratings = elo.write(con, docs)
    except Exception as e:                      # a bonus: never lose the pages over it
        print(f"elo step failed: {e}", flush=True)
        ratings = {}
    players.export(con, out=docs / "players", elo=ratings)


if __name__ == "__main__":
    export(db.connect())
