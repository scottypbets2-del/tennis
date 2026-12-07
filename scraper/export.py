"""Export the website's data file (docs/data.json) from the database."""
import json
from datetime import date, timedelta
from pathlib import Path

from . import db

OUT = Path(__file__).resolve().parent.parent / "docs" / "data.json"


def export(con, today=None, out=OUT):
    today = today or date.today()
    since = (today - timedelta(days=7)).isoformat()
    tours, used = [], set()
    for t in con.execute("SELECT * FROM tournaments WHERE end_date >= ? ORDER BY start_date, category DESC, name", (since,)):
        draws = {}
        for d in con.execute("SELECT * FROM draws WHERE tournament_key=?", (t["tournament_key"],)):
            draws[d["draw"]] = {"rounds": d["rounds"], "r1": d["first_round_matches"], "m": []}
        for m in con.execute("SELECT * FROM matches WHERE tournament_key=? ORDER BY draw, round, draw_position",
                             (t["tournament_key"],)):
            dr = draws.setdefault(m["draw"], {"rounds": None, "r1": None, "m": []})
            dr["m"].append([m["round"], m["draw_position"], m["status"], m["result_note"] or "",
                            m["p1_id"], m["p1_seed"], m["p1_entry"] or "",
                            m["p2_id"], m["p2_seed"], m["p2_entry"] or "",
                            m["winner_id"], m["score"] or "", m["updated_at"] or ""])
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
    last = con.execute("SELECT finished_at, errors, note FROM runs ORDER BY finished_at DESC LIMIT 1").fetchone()
    data = {"updated": last["finished_at"] if last else db.now(),
            "last_run_errors": last["errors"] if last else 0,
            "players": players, "tours": tours}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False))
    print(f"exported {len(tours)} tournaments, {len(players)} players -> {out.name}")


if __name__ == "__main__":
    export(db.connect())
