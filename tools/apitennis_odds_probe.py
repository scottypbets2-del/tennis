"""One-off: does api-tennis.com's odds feed carry Pinnacle for upcoming Challenger / ITF matches? Counts only."""
import collections, json, os, sys, time, urllib.parse, urllib.request
from datetime import date, timedelta
KEY = os.environ["APITENNIS_KEY"].strip()
def get(method, **q):
    url = "https://api.api-tennis.com/tennis/?" + urllib.parse.urlencode({"method": method, "APIkey": KEY, **q})
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "tennis-site"}), timeout=120) as r:
        return json.load(r)
d = (date.today() + timedelta(days=1)).isoformat()
fx = get("get_fixtures", date_start=date.today().isoformat(), date_stop=d).get("result") or []
types = collections.Counter(m.get("event_type_type") for m in fx)
print("fixtures today+tomorrow:", len(fx), dict(types.most_common(12)))
od = get("get_odds", date_start=date.today().isoformat(), date_stop=d)
res = od.get("result") or {}
print("success:", od.get("success"), "| matches with odds:", len(res) if isinstance(res, dict) else type(res).__name__)
bytype = collections.defaultdict(collections.Counter)
tname = {str(m.get("event_key")): m.get("event_type_type") for m in fx}
sample = None
for k, markets in (res.items() if isinstance(res, dict) else []):
    t = tname.get(str(k), "?")
    books = set()
    for mname, outs in (markets or {}).items():
        for side, bk in (outs or {}).items():
            if isinstance(bk, dict):
                books |= set(bk)
    bytype[t]["matches"] += 1
    bytype[t]["pinnacle"] += any("pinnacle" in b.lower() for b in books)
    if sample is None and any("pinnacle" in b.lower() for b in books):
        sample = {m: {s: {b: v for b, v in bk.items() if "pinnacle" in b.lower()} for s, bk in (o or {}).items() if isinstance(bk, dict)} for m, o in markets.items()}
for t, c in sorted(bytype.items(), key=lambda x: -x[1]["matches"])[:12]:
    print(f"  {t}: {c['matches']} matches with odds, Pinnacle on {c['pinnacle']}")
print("markets in a Pinnacle sample:", json.dumps(sample)[:900] if sample else None)
