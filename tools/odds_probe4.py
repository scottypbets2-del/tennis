"""How far back does OddsPapi keep ITF fixtures and Pinnacle price history? (no account details printed)"""
import os, sys, time, collections
sys.path.insert(0, os.getcwd())
from scraper import odds
api = odds.Api(os.environ["ODDSPAPI_KEY"].strip())
for day in ("2026-01-14", "2026-03-11", "2026-06-10", "2026-09-09", "2026-11-11"):
    fx = api.get("fixtures", sportId=12, **{"from": day, "to": day}) or []
    itf = [f for f in fx if f.get("categoryName") in ("ITF Men", "ITF Women")]
    c = collections.Counter(f.get("categoryName") for f in itf)
    done = [f for f in itf if f.get("statusId") == 2]
    got = 0; mk = collections.Counter(); tried = 0
    for f in done[:6]:
        h = api.get("historical-odds", gap=5.2, fixtureId=f["fixtureId"], bookmakers="pinnacle"); tried += 1
        pin = (((h or {}).get("bookmakers") or {}).get("pinnacle") or {}).get("markets") or {}
        if pin:
            got += 1; mk.update(k for k in pin if k in ("121",))
    print(f"{day}: {len(fx)} tennis fixtures, ITF {dict(c)}, finished {len(done)}; Pinnacle history on {got}/{tried} sampled (moneyline on {mk.get('121', 0)})")
    time.sleep(1)
acct = api.get("account") or {}
print("quota-ish fields:", {k: v for k, v in acct.items() if isinstance(v, (int, float))})
print("other account field names:", [k for k, v in acct.items() if not isinstance(v, (int, float)) and k not in ("email", "apiKey", "api_key", "name")])
