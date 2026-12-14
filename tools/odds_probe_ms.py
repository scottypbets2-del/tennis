"""Look for odds in the Matchstat Tennis API: keys of existing replies, then a few likely odds paths (status + start only)."""
import json, os, urllib.request, urllib.error
KEY = os.environ["RAPIDAPI_KEY"].strip(); HOST = "tennis-api-atp-wta-itf.p.rapidapi.com"
def get(path):
    req = urllib.request.Request(f"https://{HOST}{path}", headers={"X-RapidAPI-Key": KEY, "X-RapidAPI-Host": HOST})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:300].decode("utf-8", "replace")
def keys(o, pre="", out=None, depth=0):
    out = set() if out is None else out
    if depth > 5: return out
    if isinstance(o, dict):
        for k, v in o.items():
            out.add(pre + k); keys(v, pre + k + ".", out, depth + 1)
    elif isinstance(o, list) and o:
        keys(o[0], pre + "[].", out, depth + 1)
    return out
# a finished Challenger match and an ATP final we already know
s, b = get("/tennis/v2/atp/results/2026-12-12")
print("RESULTS", s, sorted(k for k in keys(json.loads(b)) if "odd" in k.lower() or "bet" in k.lower() or "price" in k.lower())[:40] if s == 200 else b[:200])
try:
    first = json.loads(b)["data"][0] if s == 200 else None
except Exception:
    first = None
print("FIRST", json.dumps(first)[:600] if first else None)
mk = "88766-99691-21366-12"; p1, p2, tid, rd = mk.split("-")
for path in [f"/tennis/v2/atp/odds/{mk}", f"/tennis/v2/atp/match/odds/{mk}", f"/tennis/v2/matches/{mk}/odds",
             f"/tennis/v2/atp/h2h/match-odds/{p1}/{p2}", f"/tennis/v2/atp/fixtures/odds/{mk}",
             f"/tennis/v2/extend/api/event/odds/{p1}/{p2}/{tid}/{rd}", f"/tennis/v2/extend/api/odds/{p1}/{p2}/{tid}/{rd}",
             f"/tennis/v2/atp/h2h/odds/{p1}/{p2}", f"/tennis/v2/odds/atp/{mk}", f"/tennis/v2/atp/betting/odds/{mk}"]:
    s, b = get(path)
    print("PATH", path, s, b[:400].replace("\n", " "))
