"""Export the website's data file (docs/data.json) from the database."""
import json
from datetime import date, timedelta
from pathlib import Path

from . import db

# Whole-match stats the website shows (all stats stay in the database's match_stats table)
KEY_STATS = ["Aces", "Double Faults", "First Serve Percentage", "First Serve Points Won", "Second Serve Points Won",
             "Serve Points Played", "Break Point Opportunities", "Break Points Conversions", "Return Games Won",
             "Return Games Played", "Serve Games Won", "Serve Games Played", "Points Won", "total Winners",
             "First Serve Return Points Won", "Second Serve Return Points Won", "Return Points Played"]

OUT = Path(__file__).resolve().parent.parent / "docs" / "data.json"


def export(con, today=None, out=OUT):
    from .stats import migrate
    migrate(con)
    today = today or date.today()
    since = (today - timedelta(days=7)).isoformat()
    tours, used, with_stats = [], set(), []
    for t in con.execute("SELECT * FROM tournaments WHERE end_date >= ? ORDER BY start_date, category DESC, name", (since,)):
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
        for dr in draws.values():               # older rows may lack bracket size: derive it
            if not dr["r1"]:
                dr["r1"] = sum(1 for x in dr["m"] if x[0] == 1)
        tours.append({
            "id": t["tournament_key"].lower(), "key": t["tournament_key"], "name": t["name"],
            "tour": t["tour"], "cat": t["category"], "prize": t["prize_money"], "nat": t["nation"],
            "city": t["city"], "surf": t["surface"] or "", "io": t["indoor_outdoor"] or "",
            "start": t["start_date"], "end": t["end_date"], "url": t["url"], "draws": draws,
        })
    players = {}
    for pid in used:
        r = con.execute("SELECT name, nationality FROM players WHERE player_id=?", (pid,)).fetchone()
        if r:
            players[pid] = [r["name"], r["nationality"]]
    stats = {}
    for mid, p1, p2 in with_stats:
        st = {}
        for r in con.execute("SELECT player_id, stat, value FROM match_stats WHERE match_id=? AND set_number=0 AND stat IN (%s)"
                             % ",".join("?" * len(KEY_STATS)), (mid, *KEY_STATS)):
            pair = st.setdefault(r["stat"], [None, None])
            pair[0 if r["player_id"] == p1 else 1] = r["value"]
        if st:
            stats[mid] = st
    last = con.execute("SELECT finished_at, errors, note FROM runs ORDER BY finished_at DESC LIMIT 1").fetchone()
    data = {"updated": last["finished_at"] if last else db.now(),
            "last_run_errors": last["errors"] if last else 0,
            "players": players, "tours": tours, "stats": stats}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False))
    print(f"exported {len(tours)} tournaments, {len(players)} players -> {out.name}")


if __name__ == "__main__":
    export(db.connect())
