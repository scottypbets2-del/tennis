"""Probe: does OddsPapi have BetOnline / BetUS college football 1st- and 2nd-half lines (incl. halftime)?
Prints a short report to the log. Uses ~5 quota requests; historical odds are free."""
import json, os, sys, time, urllib.parse, urllib.request, urllib.error, collections
KEY = os.environ["ODDSPAPI_KEY"].strip()
B = "https://api.oddspapi.io/v4"
def get(path, **p):
    p["apiKey"] = KEY
    url = f"{B}/{path}?" + urllib.parse.urlencode(p)
    for _ in range(15):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "cfb-probe", "Accept-Encoding": "identity"})
            with urllib.request.urlopen(req, timeout=90) as r: return json.load(r)
        except urllib.error.HTTPError as e:
            body = e.read().decode()[:300]
            if e.code != 429: print("HTTP", e.code, path, body)
            if e.code == 429:
                try: ms = json.loads(body)["error"].get("retryMs", 3000)
                except Exception: ms = 3000
                time.sleep(ms / 1000 + 3); continue
            return None
    return None
P = print
sports = get("sports") or []
fb = [s for s in sports if "football" in json.dumps(s).lower() and "soccer" not in json.dumps(s).lower()]
P("SPORTS:", json.dumps(fb)[:600])
sid = next((s.get("sportId") for s in fb if "american" in json.dumps(s).lower()), None)
P("sportId", sid)
books = get("bookmakers") or []
bl = [b for b in books if any(k in json.dumps(b).lower() for k in ("betonline", "betus", "pinnacle", "bovada", "draftkings"))]

mk = {str(m.get("marketId")): m for m in (get("markets", sportId=sid) or [])}
P("markets:", len(mk), "periods:", collections.Counter(m.get("period") for m in mk.values()).most_common(20))
P("types:", collections.Counter(m.get("marketType") for m in mk.values()).most_common(20))
fx = get("fixtures", sportId=sid, **{"from": "2026-12-19", "to": "2026-12-20"}) or []
P("fixtures:", len(fx))
for f in fx[:2]:
    P("  ", json.dumps(f)[:400])
want = [f for f in fx if any(t in json.dumps(f) for t in ("Boise", "Iowa"))]
slugs = [b.get("slug") or b.get("bookmaker") for b in bl]
P("slugs", slugs)
for f in want[:3]:
    fid = f["fixtureId"]
    bks = {}
    for b in ("betonline.ag", "betus", "pinnacle"):
        time.sleep(4)
        h = get("historical-odds", fixtureId=fid, bookmakers=b)
        bks.update((h or {}).get("bookmakers") or {})
    P("\n== ", f.get("participant1Name"), "vs", f.get("participant2Name"), f.get("startTime"), "books:", list(bks))
    for bk, v in bks.items():
        rows = []
        for mid, m in (v.get("markets") or {}).items():
            info = mk.get(mid, {})
            per, typ = info.get("period"), info.get("marketType")
            if typ not in ("spreads", "totals", "handicap", "total", "asian handicap", "over/under") and "spread" not in str(typ).lower() and "total" not in str(typ).lower() and "handicap" not in str(typ).lower():
                continue
            ts = [s["createdAt"] for o in (m.get("outcomes") or {}).values() for arr in (o.get("players") or {}).values() for s in arr]
            if ts: rows.append((per, typ, info.get("handicap"), len(ts), min(ts), max(ts)))
        rows.sort(key=lambda r: (str(r[0]), str(r[1])))
        per = collections.defaultdict(list)
        for r in rows: per[(r[0], r[1])].append(r)
        P("  book", bk)
        for (pp, tt), rr in per.items():
            P(f"    {pp} {tt}: {len(rr)} lines, {sum(r[3] for r in rr)} snaps, first {min(r[4] for r in rr)} last {max(r[5] for r in rr)}")
acct = get("account"); P("ACCOUNT", json.dumps(acct)[:300])
