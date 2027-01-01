"""List upcoming OddsPapi fixtures that are not linked to our draws (names only)."""
import os, sqlite3, sys
from datetime import date, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scraper import odds as O, combine
today = date.today()
api = O.Api(os.environ["ODDSPAPI_KEY"].strip())
fx = api.get("fixtures", sportId=12, **{"from": today.isoformat(), "to": (today + timedelta(days=2)).isoformat()}) or []
up = [f for f in fx if f.get("statusId") == 0 and O.wanted(f)]
print("upcoming wanted fixtures:", len(up), "| all:", len(fx))
con = sqlite3.connect("data/tennis.db")
con.execute("CREATE TABLE IF NOT EXISTS match_odds (match_id INTEGER PRIMARY KEY, fixture_id TEXT, start_time TEXT, swapped INTEGER, fx_status INTEGER, odds TEXT)")
O.link_fixtures(con, up, {})
got = {r[0] for r in con.execute("SELECT fixture_id FROM match_odds WHERE fixture_id IS NOT NULL")}
for f in up:
    if f["fixtureId"] not in got:
        print("UNLINKED", f.get("categoryName"), "|", f.get("tournamentName"), "|", f.get("participant1Name"), "v", f.get("participant2Name"), f.get("startTime"))
for f in fx:
    if not O.wanted(f) and "auck" in (f.get("tournamentName") or "").lower():
        print("NOT WANTED", f.get("categoryName"), "|", f.get("tournamentName"))
for r in O.our_matches(con):
    if r[3] == "ASB Classic":
        print("OURS", r[1], "v", r[2]); break
