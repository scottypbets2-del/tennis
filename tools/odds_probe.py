"""One-off test: how much Pinnacle tennis data does OddsPapi have for this week's ITF men's matches?
Prints a summary only (never the key)."""
import json, os, time, sys, sqlite3, unicodedata
from datetime import datetime, timedelta, timezone
import urllib.request, urllib.parse, urllib.error

KEY = os.environ["ODDSPAPI_KEY"].strip()
BASE = "https://api.oddspapi.io/v4"


def get(path, **params):
    params["apiKey"] = KEY
    url = f"{BASE}/{path}?" + urllib.parse.urlencode(params)
    for _ in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "tennis-site"}), timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:300]
            if e.code == 429:
                try:
                    ms = json.loads(body).get("error", {}).get("retryMs", 2000)
                except Exception:
                    ms = 2000
                time.sleep(ms / 1000 + 0.5)
                continue
            print(f"HTTP {e.code} on /{path}: {body}")
            return None
    return None


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return " ".join(s.lower().replace("-", " ").replace(",", " ").split())


acct = get("account")
print("account:", json.dumps(acct)[:400] if acct else None)

# market names for tennis
mk = get("markets", sportId=12) or []
names = {}
if isinstance(mk, list):
    for m in mk:
        names[str(m.get("marketId"))] = (m.get("marketName"), m.get("handicap"), m.get("marketType"), m.get("period"))
print("tennis markets:", len(names))

now = datetime.now(timezone.utc)
fx = get("fixtures", sportId=12, **{"from": (now - timedelta(days=2)).strftime("%Y-%m-%d"), "to": (now + timedelta(days=1)).strftime("%Y-%m-%d")}) or []
cats = {}
for f in fx:
    cats[f.get("categoryName")] = cats.get(f.get("categoryName"), 0) + 1
print("fixtures in window:", len(fx), "by category:", cats)
itf = [f for f in fx if f.get("categoryName") == "ITF Men"]
print("ITF Men fixtures:", len(itf), " sample:", json.dumps(itf[0])[:600] if itf else None)

# how many match our draws by player names?
con = sqlite3.connect("data/tennis.db")
ours = {}
for mid, a, b in con.execute("SELECT match_id, player1, player2 FROM match_list WHERE player1 IS NOT NULL AND player2 IS NOT NULL"):
    ours[frozenset((norm(a), norm(b)))] = mid
def key_of(f):
    return frozenset((norm(f.get("participant1Name")), norm(f.get("participant2Name"))))
def loose(n):   # "Surname, First" / initials vary: compare surnames
    return n.split()[-1] if n else ""
sur = {}
for k, mid in ours.items():
    sur.setdefault(frozenset(loose(x) for x in k), []).append(mid)
exact = sum(1 for f in itf if key_of(f) in ours)
bysur = sum(1 for f in itf if key_of(f) not in ours and frozenset(loose(x) for x in key_of(f)) in sur)
print(f"name match to our draws: exact {exact}, surname-only {bysur}, none {len(itf) - exact - bysur}")
print("unmatched name samples:", [(f.get("participant1Name"), f.get("participant2Name"), f.get("tournamentName")) for f in itf if key_of(f) not in ours][:8])

# Pinnacle history on finished matches
done = [f for f in itf if f.get("startTime") and datetime.fromisoformat(f["startTime"].replace("Z", "+00:00")) < now - timedelta(hours=4)]
print("finished ITF Men (start > 4h ago):", len(done))
have = 0; market_count = {}; snaps = []
sample_printed = False
for f in done[:40]:
    h = get("historical-odds", fixtureId=f["fixtureId"], bookmakers="pinnacle")
    time.sleep(1.2)
    pin = ((h or {}).get("bookmakers") or {}).get("pinnacle")
    if not pin or not pin.get("markets"):
        continue
    have += 1
    for mid_, m in pin["markets"].items():
        market_count[mid_] = market_count.get(mid_, 0) + 1
        for oid, o in (m.get("outcomes") or {}).items():
            for pl, arr in (o.get("players") or {}).items():
                if isinstance(arr, list):
                    snaps.append(len(arr))
    if not sample_printed:
        sample_printed = True
        m121 = pin["markets"].get("121")
        print("sample fixture:", f["participant1Name"], "v", f["participant2Name"], f["startTime"])
        print("  sample market 121:", json.dumps(m121)[:900] if m121 else None)
print(f"Pinnacle history found on {have} of {min(40, len(done))} finished ITF Men matches checked")
for mid_, c in sorted(market_count.items(), key=lambda x: -x[1])[:25]:
    print(f"  market {mid_}: {c} matches  {names.get(mid_)}")
if snaps:
    snaps.sort()
    print("snapshots per outcome: median", snaps[len(snaps) // 2], "max", snaps[-1])
