"""One-off: do older ITF draws in the Tennis API carry match stats, and is point-by-point there? ~40 requests."""
import json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scraper.tennisapi import Api, level
api = Api(os.environ["RAPIDAPI_KEY"].strip())
for year, month in ((2026, "2026-09"), (2024, "2024-05"), (2021, "2021-08")):
    for tour in ("atp", "wta"):
        cal = (api.get(f"/tennis/v2/{tour}/tournament/calendar/{year}") or {}).get("data") or []
        evs = [t for t in cal if str(t.get("date", ""))[:7] == month and (t.get("name") or "")[:1] in "MW" and not level(tour, t.get("tier"), t.get("rankId"))][:2]
        for t in evs:
            doc = api.get(f"/tennis/v2/tournament/{tour}/{t['id']}/{year}/draws", includeAll="true", fullBracket="true")
            d = (doc or {}).get("data", doc) or {}
            if not isinstance(d, dict):
                print("   draw shape:", type(d).__name__, json.dumps(doc)[:300]); d = {}
            print("   keys:", list(d)[:8], {k: len(v) for k, v in d.items() if isinstance(v, list)})
            if d.get("singles"): print("   row sample:", json.dumps(d["singles"][-1])[:700])
            rows = [r for r in (d.get("singles") or []) if isinstance(r, dict) and r.get("result")]
            st = sum(1 for r in rows if (r.get("player1") or {}).get("stats"))
            pb = 0
            for r in rows[:4]:
                key = [str(r.get("player1Id")), str(r.get("player2Id")), str(t["id"]), str(r.get("roundId"))]
                x = api.get("/tennis/v2/extend/api/event/pbp/" + "/".join(key))
                ok = bool(x and (x.get("data") if isinstance(x, dict) else x))
                pb += ok
                if ok and pb == 1:
                    print("    pbp sample:", json.dumps(x)[:300])
            print(f"{year} {tour} {t['name']}: finished {len(rows)}, with stats {st}, pbp {pb}/{min(4, len(rows))}")
print("requests:", api.used, "left:", api.remaining)
