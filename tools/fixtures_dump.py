import json, os, urllib.request, urllib.error, gzip, base64
KEY = os.environ["RAPIDAPI_KEY"].strip(); HOST = "tennis-api-atp-wta-itf.p.rapidapi.com"
def get(p):
    req = urllib.request.Request(f"https://{HOST}{p}", headers={"X-RapidAPI-Key": KEY, "X-RapidAPI-Host": HOST})
    with urllib.request.urlopen(req, timeout=60) as r: return json.load(r)
out = {}
for tour in ("atp", "wta"):
    for day in ("2026-12-14", "2026-12-15"):
        rows, page = [], 1
        while True:
            d = get(f"/tennis/v2/{tour}/fixtures/{day}?pageNo={page}&pageSize=100")
            rows += d.get("data") or []
            if not d.get("hasNextPage"): break
            page += 1
        out[f"{tour}/{day}"] = rows
    cal = get(f"/tennis/v2/{tour}/tournament/calendar/2026")
    out[f"{tour}/calendar"] = [x for x in (cal.get("data") or []) if str(x.get("date", ""))[:10] >= "2026-11-30"]
print("DUMP " + base64.b64encode(gzip.compress(json.dumps(out).encode())).decode())
