"""Calendar + draw structure check (a handful of requests). Prints field names, counts, rate-limit headers."""
import json, os, time, urllib.request, urllib.parse, urllib.error, collections
KEY = os.environ["RAPIDAPI_KEY"].strip(); HOST = "tennis-api-atp-wta-itf.p.rapidapi.com"
def get(path, **q):
    url = f"https://{HOST}{path}" + ("?" + urllib.parse.urlencode(q, safe=":;,") if q else "")
    req = urllib.request.Request(url, headers={"X-RapidAPI-Key": KEY, "X-RapidAPI-Host": HOST, "User-Agent": "tennis-site"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            hdr = {k: v for k, v in r.headers.items() if "ratelimit" in k.lower()}
            return r.status, json.load(r), hdr
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:300].decode("utf-8", "replace"), {}
    finally:
        time.sleep(0.5)
for tour in ("atp", "wta"):
    s, cal, hdr = get(f"/tennis/v2/{tour}/tournament/calendar/2026")
    print(tour, "calendar", s, "rate-limit headers:", hdr)
    rows = cal.get("data") if isinstance(cal, dict) else cal
    if isinstance(rows, dict):
        print("  data keys:", list(rows)[:10]); rows = next((v for v in rows.values() if isinstance(v, list)), [])
    rows = rows or []
    print("  tournaments:", len(rows), "keys:", sorted(rows[0].keys()) if rows else None)
    print("  by rankId/tier:", collections.Counter((r.get("rankId"), r.get("tier")) for r in rows).most_common(20))
    print("  sample:", json.dumps(rows[:2])[:900])
    def pick(f):
        return next((r for r in rows if f(r)), None)
    picks = {"challenger": pick(lambda r: "challenger" in (r.get("name") or "").lower() or "Challenger" in str(r.get("tier"))),
             "tour": pick(lambda r: r.get("rankId") == 2)}
    for label, t in picks.items():
        if not t: continue
        s, d, _ = get(f"/tennis/v2/tournament/{tour}/{t['id']}/2026/draws", includeAll="true", fullBracket="true")
        print(f"  {label} draw {t.get('name')} ({t['id']}):", s)
        if isinstance(d, dict):
            dd = d.get("data", d)
            print("   groups:", {k: len(v) for k, v in dd.items() if isinstance(v, list)})
            sg = dd.get("singles") or []
            if sg:
                print("   row keys:", sorted(sg[0].keys()))
                print("   first rows:", json.dumps(sg[:2])[:1500])
            q = dd.get("qualifying") or []
            print("   qualifying rows:", len(q))
