"""One-off: trace pinnacle_now step by step (counts only)."""
import json, os, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scraper import combine, schedule, odds as O
con = combine.build()
today = datetime.now(timezone.utc).date()
api = O.Api(os.environ["ODDSPAPI_KEY"].strip())
fx = api.get("fixtures", sportId=12, **{"from": today.isoformat(), "to": (today + timedelta(days=2)).isoformat()}) or []
print("fixtures", len(fx), "| statusId values", sorted({str(f.get("statusId")) for f in fx})[:8])
print("sample fixture keys:", sorted(fx[0].keys()) if fx else None)
up = [f for f in fx if f.get("statusId") == 0 and O.wanted(f)]
print("upcoming + wanted:", len(up), "| wanted any status:", sum(1 for f in fx if O.wanted(f)))
if fx:
    print("category names:", sorted({f.get("categoryName") for f in fx if f.get("categoryName")})[:15])
    print("one fixture:", json.dumps({k: fx[0].get(k) for k in ("fixtureId", "statusId", "statusName", "categoryName", "tournamentName", "participant1Name", "startTime", "hasOdds")}))
tids = sorted({f["tournamentId"] for f in up})[:5]
rows = api.get("odds-by-tournaments", bookmaker=O.BOOK, tournamentIds=",".join(map(str, tids))) if tids else None
print("odds-by-tournaments rows:", len(rows) if isinstance(rows, list) else rows if rows is None else str(rows)[:300])
if isinstance(rows, list) and rows:
    r = rows[0]; print("row keys:", sorted(r.keys()), "| books:", list((r.get("bookmakerOdds") or {}).keys())[:5])
print("prices via schedule.pinnacle_now:", len(schedule.pinnacle_now(con, today)))
