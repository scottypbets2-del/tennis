"""One-off: which bookmakers in the Tennis API's odds have a games total for tour-level matches? ~20 requests."""
import json, os, sqlite3, sys
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scraper.tennisapi import Api
api = Api(os.environ["RAPIDAPI_KEY"].strip())
db = sqlite3.connect("data/history/api-2026.db")
rows = []
for lvl in ("A-%", "T-%", "C-%"):
    rows += [(m, live.split(":", 2)[2]) for m, live in db.execute("""SELECT m.match_id, l.live_id FROM matches m JOIN match_links l USING(match_id)
                     WHERE m.tournament_key LIKE ? AND m.status='PC' AND l.live_id LIKE 'api:%' ORDER BY RANDOM() LIMIT 8""", (lvl,))]
books, games = Counter(), Counter()
for mid, key in rows:
    o = api.get(f"/tennis/v2/matches/{key}/odds") or {}
    for b in o.get("odds") or []:
        books[b.get("bookmaker")] += 1
        if b.get("total") is not None and (b.get("totalUnit") or "games") == "games":
            games[b.get("bookmaker")] += 1
    if mid == rows[0][0]:
        print("sample:", json.dumps(o)[:700])
print("bookmakers present:", dict(books.most_common()))
print("with a games total:", dict(games.most_common()))
print("requests", api.used)
