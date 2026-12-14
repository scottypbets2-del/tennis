import json, os, urllib.request, urllib.error
KEY = os.environ["RAPIDAPI_KEY"].strip(); HOST = "tennis-api-atp-wta-itf.p.rapidapi.com"
def get(p):
    req = urllib.request.Request(f"https://{HOST}{p}", headers={"X-RapidAPI-Key": KEY, "X-RapidAPI-Host": HOST})
    try:
        with urllib.request.urlopen(req, timeout=60) as r: return r.status, json.load(r)
    except urllib.error.HTTPError as e: return e.code, e.read()[:300].decode()
for p in ("/tennis/v2/atp/fixtures/2026-12-14", "/tennis/v2/atp/fixtures/2026-12-14/2026-12-14", "/tennis/v2/atp/fixtures?startDate=2026-12-14&endDate=2026-12-14",
          "/tennis/v2/wta/fixtures/2026-12-14", "/tennis/v2/atp/fixtures/tournament/22302"):
    s, d = get(p)
    if s == 200 and isinstance(d, dict):
        data = d.get("data") or []
        print("FIX", p, s, "n", len(data), "keys", sorted(data[0].keys()) if data else None, "meta", {k: v for k, v in d.items() if k != "data"})
        for x in data[:3]: print("   ", json.dumps(x)[:500])
        itf = [x for x in data if (x.get("tournament") or {}).get("rankId") == 0]
        print("    itf", len(itf), "with time", sum(1 for x in data if "T00:00:00" not in str(x.get("date"))))
    else:
        print("FIX", p, s, str(d)[:200])
