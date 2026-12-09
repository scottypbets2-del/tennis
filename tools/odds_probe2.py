"""Print the structure of tennis markets and one match's Pinnacle history (no account details)."""
import json, os, time, urllib.request, urllib.parse
from datetime import datetime, timedelta, timezone
KEY = os.environ["ODDSPAPI_KEY"].strip(); BASE = "https://api.oddspapi.io/v4"
def get(path, **p):
    p["apiKey"] = KEY
    for _ in range(5):
        try:
            with urllib.request.urlopen(f"{BASE}/{path}?" + urllib.parse.urlencode(p), timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429: time.sleep(3); continue
            print("HTTP", e.code, e.read()[:200]); return None
mk = get("markets", sportId=12)
by = {str(m.get("marketId")): m for m in mk}
for i in ("121", "1225", "1229", "12175", "12177", "12173"):
    print("MARKET", i, json.dumps(by.get(i))[:700])
gg = [m for m in mk if m.get("marketType") == "spreads-games" and m.get("period") == "result"]
print("full-match game handicap markets:", len(gg), sorted({m.get("handicap") for m in gg})[:60])
print("keys of a market entry:", list(mk[0].keys()))
now = datetime.now(timezone.utc)
fx = get("fixtures", sportId=12, **{"from": (now - timedelta(days=2)).strftime("%Y-%m-%d"), "to": now.strftime("%Y-%m-%d")})
itf = [f for f in fx if f.get("categoryName") == "ITF Men" and f.get("startTime") and datetime.fromisoformat(f["startTime"].replace("Z", "+00:00")) < now - timedelta(hours=6)]
print("fixture keys:", list(itf[0].keys())); print("statuses:", {(f.get("statusId"), f.get("statusName")) for f in itf}); print("trueStart sample:", [(f["startTime"], f.get("trueStartTime"), f.get("trueEndTime")) for f in itf[:5]])
for f in itf[:3]:
    h = get("historical-odds", fixtureId=f["fixtureId"], bookmakers="pinnacle"); time.sleep(1.5)
    pin = ((h or {}).get("bookmakers") or {}).get("pinnacle") or {}
    ms = pin.get("markets") or {}
    print("FIX", f["participant1Name"], "v", f["participant2Name"], f["startTime"], "markets:", len(ms))
    for mid in list(ms)[:0] + [k for k in ms if k in ("121", "1225", "1229", "1227", "12175", "12173", "12177")]:
        for oid, o in ms[mid]["outcomes"].items():
            arr = o["players"]["0"]
            print(f"  m{mid} o{oid} n={len(arr)} first={arr[0]['createdAt']} {arr[0]['price']} last={arr[-1]['createdAt']} {arr[-1]['price']} active_last={arr[-1]['active']}")
    hc = [k for k in ms if by.get(k, {}).get("marketType") == "spreads-games" and by.get(k, {}).get("period") == "result"]
    tt = [k for k in ms if by.get(k, {}).get("marketType") == "totals-games" and by.get(k, {}).get("period") == "result" and "Participant" not in (by.get(k, {}).get("marketName") or "")]
    print("  handicap lines:", [(k, by[k].get("handicap")) for k in hc]); print("  total lines:", [(k, by[k].get("handicap")) for k in tt])
