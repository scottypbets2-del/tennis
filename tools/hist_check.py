"""One-off: OddsPapi historical odds on finished fixtures, with pinnacle+30 and pinnacle. Counts only."""
import json, os, sqlite3, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scraper import odds as O
api = O.Api(os.environ["ODDSPAPI_KEY"].strip())
db = sqlite3.connect("data/tennis.db")
rows = db.execute("""SELECT match_id, fixture_id, start_time, fx_status, tries, odds IS NOT NULL FROM match_odds
                     WHERE fixture_id IS NOT NULL ORDER BY start_time DESC LIMIT 400""").fetchall()
print("linked fixtures:", len(rows), "| newest:", rows[0][2] if rows else None, "| with odds:", sum(r[5] for r in rows))
print("status of the newest 12:", [(r[2][:10] if r[2] else None, r[3], r[4], r[5]) for r in rows[:12]])
tests = [r for r in rows if not r[5]][:4] + [r for r in rows if r[5]][:2]
for mid, fid, st, fxs, tries, has in tests:
    for book in ("pinnacle+30", "pinnacle"):
        h = api.get("historical-odds", gap=3.2, fixtureId=fid, bookmakers=book)
        b = (h or {}).get("bookmakers") or {}
        mk = (next(iter(b.values()), {}) or {}).get("markets") or {}
        print(f"  {st} fx {fid} had odds {has} | {book}: {'none' if h is None else ('books ' + ','.join(b) + f', {len(mk)} markets')}")
