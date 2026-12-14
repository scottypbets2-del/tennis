"""Current Pinnacle prices from OddsPapi for upcoming tennis fixtures (prints prices and request-limit numbers only)."""
import json, os, sys
sys.path.insert(0, ".")
from datetime import datetime, timedelta, timezone
from scraper.odds import Api
api = Api(os.environ["ODDSPAPI_KEY"].strip())
acct = api.get("account") or {}
print("LIMITS", {k: v for k, v in acct.items() if isinstance(v, (int, float)) and any(w in k.lower() for w in ("request", "limit", "used", "remaining", "quota"))})
now = datetime.now(timezone.utc)
fx = api.get("fixtures", sportId=12, **{"from": now.strftime("%Y-%m-%d"), "to": (now + timedelta(days=1)).strftime("%Y-%m-%d")}) or []
up = [f for f in fx if f.get("statusId") == 0]
print("FIXTURES", len(fx), "upcoming", len(up), "categories", sorted({f.get("categoryName") for f in up})[:20])
f = up[0]
o = api.get("odds", fixtureId=f["fixtureId"], bookmakers="pinnacle")
pin = ((o or {}).get("bookmakerOdds") or (o or {}).get("bookmakers") or {})
print("ONE", f.get("participant1Name"), "v", f.get("participant2Name"), "| keys", list((o or {}).keys())[:12], "| pinnacle part", json.dumps(pin)[:700])
tids = sorted({f.get("tournamentId") for f in up if f.get("tournamentId")})[:5]
b = api.get("odds-by-tournaments", bookmaker="pinnacle", tournamentIds=",".join(map(str, tids)))
print("BULK", type(b).__name__, len(b) if isinstance(b, list) else list((b or {}).keys())[:10], json.dumps(b)[:500])
