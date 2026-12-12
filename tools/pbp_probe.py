"""Point-by-point coverage sample: one full reply printed, then found / not found for ~50 matches."""
import json, os, time, urllib.request, urllib.error
KEY = os.environ["RAPIDAPI_KEY"].strip(); HOST = "tennis-api-atp-wta-itf.p.rapidapi.com"
def get(path):
    req = urllib.request.Request(f"https://{HOST}{path}", headers={"X-RapidAPI-Key": KEY, "X-RapidAPI-Host": HOST})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:200].decode("utf-8", "replace")
    finally:
        time.sleep(0.3)
sample = json.load(open("tools/pbp_sample.json"))
for i, (y, live, cat) in enumerate(sample):
    _, tour, key = live.split(":")
    p1, p2, tid, rd = key.split("-")
    s, d = get(f"/tennis/v2/extend/api/event/pbp/{p1}/{p2}/{tid}/{rd}")
    if i == 0:
        print("FULL", s, json.dumps(d)[:6000])
    sets = ((d or {}).get("result") or {}).get("sets") if isinstance(d, dict) else None
    games = sum(len(x.get("games") or []) for x in sets) if sets else 0
    g0 = (sets[0].get("games") or [{}])[0] if sets else {}
    print(y, tour, cat, key, s, "sets", len(sets or []), "games", games, "| first game:", json.dumps(g0)[:300])
