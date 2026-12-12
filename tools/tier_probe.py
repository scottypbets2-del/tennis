"""Print the tier / rankId combinations in the Tennis API calendar for a few seasons (counts only)."""
import collections, json, os, urllib.request
H = {"x-rapidapi-key": os.environ["RAPIDAPI_KEY"], "x-rapidapi-host": "tennis-api-atp-wta-itf.p.rapidapi.com"}
for tour in ("atp", "wta"):
    for y in (2017, 2020, 2023, 2025):
        req = urllib.request.Request(f"https://tennis-api-atp-wta-itf.p.rapidapi.com/tennis/v2/{tour}/tournament/calendar/{y}", headers=H)
        d = json.load(urllib.request.urlopen(req, timeout=60))
        rows = d.get("data", d) if isinstance(d, dict) else d
        c = collections.Counter((r.get("tier"), r.get("rankId")) for r in rows)
        print(tour, y, sorted(c.items(), key=lambda x: -x[1])[:25])
        ex = [r.get("name") for r in rows if r.get("rankId") in (1, 2)][:6]
        print("   e.g. rankId 1/2:", ex)
