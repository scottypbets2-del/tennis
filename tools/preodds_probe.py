import json, os, urllib.request, urllib.error
KEY = os.environ["RAPIDAPI_KEY"].strip(); HOST = "tennis-api-atp-wta-itf.p.rapidapi.com"
def get(p):
    req = urllib.request.Request(f"https://{HOST}{p}", headers={"X-RapidAPI-Key": KEY, "X-RapidAPI-Host": HOST})
    try:
        with urllib.request.urlopen(req, timeout=60) as r: return r.status, json.load(r)
    except urllib.error.HTTPError as e: return e.code, e.read()[:200].decode()
n = 0
for tour in ("atp", "wta"):
    s, d = get(f"/tennis/v2/{tour}/fixtures/2026-12-14")
    for f in (d.get("data") or [])[:12]:
        key = f.get("liveMatchId")
        s2, o = get(f"/tennis/v2/matches/{key}/odds")
        books = {b.get("bookmaker"): (b.get("k1"), b.get("k2"), b.get("total"), b.get("totalUnit"), b.get("ktb"), b.get("ktm")) for b in (o.get("odds") or [])} if isinstance(o, dict) else o
        print("PRE", tour, f.get("startTime"), f["player1"]["name"], "v", f["player2"]["name"], s2, books)
