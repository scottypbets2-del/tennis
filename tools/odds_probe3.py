"""List ITF Men fixtures on OddsPapi that we failed to link to our draws (names only, no account details)."""
import os, sys, sqlite3, collections
sys.path.insert(0, os.getcwd())
from datetime import datetime, timedelta, timezone
from scraper import odds
api = odds.Api(os.environ["ODDSPAPI_KEY"].strip())
now = datetime.now(timezone.utc)
fx = api.get("fixtures", sportId=12, **{"from": (now - timedelta(days=4)).strftime("%Y-%m-%d"), "to": (now + timedelta(days=1)).strftime("%Y-%m-%d")}) or []
itf = [f for f in fx if f.get("categoryName") == "ITF Men"]
print("ITF Men fixtures:", len(itf), "tournaments:", collections.Counter(f.get("tournamentName") for f in itf))
con = sqlite3.connect("data/tennis.db")
linked = {r[0] for r in con.execute("SELECT fixture_id FROM match_odds")}
miss = [f for f in itf if f["fixtureId"] not in linked and f.get("statusName") != "Cancelled"]
print("not linked:", len(miss))
for f in miss[:60]:
    print(f"  {f.get('tournamentName')} | {f.get('participant1Name')} v {f.get('participant2Name')} | {f.get('startTime')} | {f.get('statusName')}")
print("other categories with ITF/men-ish names:", collections.Counter(f.get("categoryName") for f in fx if "ITF" in (f.get("categoryName") or "")))
names = sorted({n for (n,) in con.execute("SELECT p.name FROM matches m JOIN players p ON p.player_id IN (m.p1_id, m.p2_id) JOIN tournaments t USING(tournament_key) WHERE t.name LIKE '%Antalya%'")})
print("our Antalya names sample:", names[:12])
