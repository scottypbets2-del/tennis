"""Follow-up: M15/W15 stats (are values real or empty?) and the raw point-by-point reply. 6 requests."""
import json, os, time, urllib.request, urllib.parse, urllib.error
KEY = os.environ["RAPIDAPI_KEY"].strip(); HOST = "tennis-api-atp-wta-itf.p.rapidapi.com"
def get(path, **q):
    url = f"https://{HOST}{path}" + ("?" + urllib.parse.urlencode(q, safe=":;,") if q else "")
    req = urllib.request.Request(url, headers={"X-RapidAPI-Key": KEY, "X-RapidAPI-Host": HOST, "User-Agent": "tennis-site"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:300].decode("utf-8", "replace")
    finally:
        time.sleep(1.5)
st, res = get("/tennis/v2/atp/results/2026-11-11", filter="PlayerGroup:singles", pageSize=500)
rows = res.get("data") or []
m15 = [r for r in rows if (r.get("tournament") or {}).get("name", "").startswith("M15")]
ch = [r for r in rows if "Challenger" in (r.get("tournament") or {}).get("name", "")]
print("M15 rows:", len(m15), "example links:", json.dumps(m15[0].get("links"))[:600] if m15 else None)
print("matchKey example:", m15[0].get("matchKey") if m15 else None)
for r in m15[:2]:
    s, d = get(f"/tennis/v2/matches/{r.get('matchKey') or r.get('matchId')}/stats", type="atp", source="game")
    print("M15 stats", (r.get('tournament') or {}).get('name'), r.get('result'), "->", s, json.dumps(d)[:500])
for r in (m15[:1] + ch[:1]):
    k = r.get("matchKey") or ""
    parts = k.split("-")
    if len(parts) == 4:
        s, d = get(f"/tennis/v2/extend/api/event/pbp/{parts[0]}/{parts[1]}/{parts[2]}/{parts[3]}")
        print("PBP by ids", (r.get('tournament') or {}).get('name'), "->", s, (json.dumps(d) if not isinstance(d, str) else d)[:900])
