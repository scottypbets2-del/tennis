"""One-off: what the Tennis API lists for the first days of the season (United Cup etc.). ~10 requests."""
import json, os, sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scraper.tennisapi import Api, level
api = Api(os.environ["RAPIDAPI_KEY"].strip())
for tour in ("atp", "wta"):
    cal = (api.get(f"/tennis/v2/{tour}/tournament/calendar/2027") or {}).get("data") or []
    first = [t for t in cal if str(t.get("date", ""))[:10] <= "2027-01-12"]
    print(tour, "calendar 2027 first weeks:", [(t.get("name"), str(t.get("date"))[:10], t.get("tier"), t.get("rankId"), level(tour, t.get("tier"), t.get("rankId"))) for t in first])
    for d in [(date(2026, 12, 31) + timedelta(days=i)).isoformat() for i in range(3)]:
        r = api.get(f"/tennis/v2/{tour}/fixtures/{d}", pageSize=100) or {}
        rows = r.get("data") or []
        print(f"  fixtures {d}: {len(rows)}", Counter((x.get("tournament") or {}).get("name") or x.get("tournamentId") for x in rows).most_common(8))
        if rows and d == "2027-01-01": print("   sample:", json.dumps(rows[0])[:500])
