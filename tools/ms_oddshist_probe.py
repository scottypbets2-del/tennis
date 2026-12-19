"""One-off: look for an odds-history / line-movement call in the Tennis API (Matchstat). ~20 requests."""
import json, os, sqlite3, sys, urllib.error, urllib.request, urllib.parse
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
KEY = os.environ["RAPIDAPI_KEY"].strip()
HOST = "tennis-api-atp-wta-itf.p.rapidapi.com"
def raw(path, **q):
    url = f"https://{HOST}{path}" + ("?" + urllib.parse.urlencode(q) if q else "")
    req = urllib.request.Request(url, headers={"x-rapidapi-key": KEY, "x-rapidapi-host": HOST, "User-Agent": "tennis-site"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:200]
db = sqlite3.connect("data/history/api-2025.db")
mid, live = db.execute("""SELECT m.match_id, l.live_id FROM matches m JOIN match_links l USING(match_id)
    WHERE m.tournament_key LIKE 'C-%' AND m.status='PC' AND l.live_id LIKE 'api:%' ORDER BY RANDOM() LIMIT 1""").fetchone()
tour, key = live.split(":", 2)[1:]
p1, p2, tid, rnd = key.split("-")
print("match", key, tour)
paths = [f"/tennis/v2/matches/{key}/odds", f"/tennis/v2/matches/{key}/odds-history", f"/tennis/v2/matches/{key}/odds/history",
         f"/tennis/v2/matches/{key}/odds/movement", f"/tennis/v2/extend/api/event/odds/{p1}/{p2}/{tid}/{rnd}",
         f"/tennis/v2/extend/api/event/odds-history/{p1}/{p2}/{tid}/{rnd}", f"/tennis/v2/{tour}/odds/{p1}/{p2}",
         f"/tennis/v2/{tour}/match/{key}/odds", f"/tennis/v2/extend/api/event/{p1}/{p2}/{tid}/{rnd}",
         f"/tennis/v2/extend/api/odds/{p1}/{p2}/{tid}/{rnd}"]
for p in paths:
    st, body = raw(p)
    txt = body.decode("utf-8", "replace")
    print(f"{st} {p.split(key)[0] if key in p else p.rsplit('/', 4)[0]}... {len(body)} bytes: {txt[:350]}")
