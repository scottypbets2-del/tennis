import json, os, urllib.request, urllib.error
KEY = os.environ["RAPIDAPI_KEY"].strip(); HOST = "tennis-api-atp-wta-itf.p.rapidapi.com"
def get(path):
    req = urllib.request.Request(f"https://{HOST}{path}", headers={"X-RapidAPI-Key": KEY, "X-RapidAPI-Host": HOST})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:200].decode("utf-8", "replace")
s, d = get("/tennis/v2/matches/88766-99691-21366-12/odds")
print("FULL", json.dumps(d)[:200], "| keys:", sorted(d.keys()) if isinstance(d, dict) else None)
for o in (d.get("odds") or []): print("BOOK", o.get("bookmaker"), o.get("k1"), o.get("k2"), o.get("total"), o.get("ktm"), o.get("ktb"), {k: v for k, v in o.items() if any(t in k.lower() for t in ("time", "date", "open", "start", "move", "hist"))})
for extra in ("?type=opening", "?history=true", "/history", "/movement"):
    s2, d2 = get("/tennis/v2/matches/88766-99691-21366-12/odds" + extra)
    print("VAR", extra, s2, json.dumps(d2)[:300] if s2 == 200 else d2)
for y, lvl, live in json.load(open("tools/odds_keys.json")):
    mk = live.split(":")[2]
    s, d = get(f"/tennis/v2/matches/{mk}/odds")
    books = [o.get("bookmaker") for o in (d.get("odds") or [])] if isinstance(d, dict) else d
    pin = [o for o in (d.get("odds") or []) if "pinn" in str(o.get("bookmaker", "")).lower()] if isinstance(d, dict) else []
    print("SAMPLE", y, lvl, mk, s, books, "PIN", json.dumps(pin)[:300])
# an ITF match from the results feed
s, r = get("/tennis/v2/atp/results/2026-12-12")
for m in [x for x in r.get("data", []) if (x.get("tournament") or {}).get("rankId") == 0][:3]:
    mk = f'{m["player1Id"]}-{m["player2Id"]}-{m["tournamentId"]}-{m["roundId"]}'
    s, d = get(f"/tennis/v2/matches/{mk}/odds")
    print("ITF", m["tournament"]["name"], mk, s, [o.get("bookmaker") for o in (d.get("odds") or [])] if isinstance(d, dict) else d)
s, r = get("/tennis/v2/atp/results/2019-06-12")
for m in [x for x in r.get("data", []) if (x.get("tournament") or {}).get("rankId") == 0][:2]:
    mk = f'{m["player1Id"]}-{m["player2Id"]}-{m["tournamentId"]}-{m["roundId"]}'
    s, d = get(f"/tennis/v2/matches/{mk}/odds")
    print("ITF2019", m["tournament"]["name"], mk, s, [o.get("bookmaker") for o in (d.get("odds") or [])] if isinstance(d, dict) else d)
