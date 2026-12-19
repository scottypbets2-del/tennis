"""One-off: why are api-tennis matches rejected? A few rejected matches, our score vs the games built."""
import json, os, sqlite3, sys
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scraper import apitennis as X
from scraper.pbp import agrees
api = X.Api(os.environ["APITENNIS_KEY"].strip())
raw = X.ours(2026, 2026)
info = {r[0]: r for rows in raw.values() for r in rows}
import sqlite3 as _s
_x = _s.connect("data/history/xpbp-2026.db")
from scraper.apitennis import covered
_have = covered()
_rej = [(e, m) for e, m, ok in _x.execute("select event_key, match_id, ok from xpbp_matches") if not ok and m not in _have][:6]
for ek, mid in _rej:
    rep = api.get("get_fixtures", match_key=ek) or {}
    e = (rep.get("result") or [None])[0]
    if not e: print("no event", ek); continue
    r = info.get(mid)
    print("\nEVENT", e.get("event_first_player"), "v", e.get("event_second_player"), e.get("event_date"), e.get("tournament_name"),
          "| api sets:", [(s["score_first"], s["score_second"]) for s in e.get("scores") or []], "| winner:", e.get("event_winner"))
    print("OURS", r[7], "v", r[8], "| winner is p1:", r[3] == r[1], "| score:", r[4])
    for straight in (True, False):
        side = {"1": r[1], "2": r[2]} if straight else {"1": r[2], "2": r[1]}
        rows = X.to_rows(mid, e, side)
        won = Counter((g[1], g[3] if g[5] else g[4]) for g in rows if g[5] is not None)
        per = {s: (won.get((s, r[1]), 0), won.get((s, r[2]), 0)) for s in sorted({g[1] for g in rows})}
        print(f"  straight={straight}: games per set (our p1, p2): {per}, unknown winner games: {sum(1 for g in rows if g[5] is None)}, agrees: {agrees(rows, r[1], r[2], r[3], r[4])}")
    for g in []:
        if g["set_number"] in ("Set 2", "Set 3"):
            pts = [p.get("score") for p in g.get("points") or []]
            print(f"   {g['set_number']} #{g['number_game']} srv={g['player_served'][:1]} win={str(g['serve_winner'])[:1]} lost={str(g.get('serve_lost'))[:1]} score={g['score']} pts={len(pts)} {pts[:3]}..{pts[-2:]}")
