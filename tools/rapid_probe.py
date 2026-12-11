"""How much 2026 ITF / Challenger data does the Tennis API (Matchstat, via RapidAPI) have?
Fits inside the free BASIC plan (50 requests a day): ~6 result lists + 3 stats/pbp samples per list.
Prints a summary only, never the key."""
import json, os, time, urllib.request, urllib.parse, urllib.error

KEY = os.environ["RAPIDAPI_KEY"].strip()
HOST = "tennis-api-atp-wta-itf.p.rapidapi.com"
used = 0


def get(path, **q):
    global used
    url = f"https://{HOST}{path}" + ("?" + urllib.parse.urlencode(q, safe=":;,") if q else "")
    used += 1
    req = urllib.request.Request(url, headers={"X-RapidAPI-Key": KEY, "X-RapidAPI-Host": HOST, "User-Agent": "tennis-site"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        print(f"  HTTP {e.code} on {path}: {e.read()[:200]}")
        return None
    finally:
        time.sleep(1.2)


def rank_of(row):
    t = row.get("tournament") or {}
    return t.get("rankId", t.get("rank", t.get("tourRank")))


first = True
for tour in ("atp", "wta"):
    for day in ("2026-01-14", "2026-06-10", "2026-11-11"):
        res = get(f"/tennis/v2/{tour}/results/{day}", filter="PlayerGroup:singles", pageSize=500)
        rows = (res or {}).get("data") or []
        if first and rows:
            first = False
            r0 = rows[0]
            print("row keys:", sorted(r0.keys()))
            print("tournament keys:", sorted((r0.get("tournament") or {}).keys()), "links:", sorted((r0.get("links") or {}).keys()))
        by_rank = {}
        for r in rows:
            by_rank[rank_of(r)] = by_rank.get(rank_of(r), 0) + 1
        low = [r for r in rows if rank_of(r) in (0, 1, "0", "1")]
        print(f"{tour} {day}: {len(rows)} singles results; by tour rank {by_rank}; ITF/Challenger {len(low)}"
              f"{' (more pages)' if (res or {}).get('hasNextPage') else ''}")
        names = sorted({(r.get('tournament') or {}).get('name') for r in low if (r.get('tournament') or {}).get('name')})
        print("   events:", names[:12])
        for r in low[:3]:
            mid = r.get("liveMatchId") or r.get("matchId") or r.get("id")
            st = get(f"/tennis/v2/matches/{mid}/stats", type=tour, source="game")
            d = (st or {}).get("data") or {}
            has_st = bool(d) and any(v for v in (json.dumps(d)[:5000],) if '"' in v)
            pbp_link = (r.get("links") or {}).get("pointByPoint")
            pb = None
            if pbp_link:
                path = pbp_link.split(HOST)[-1] if HOST in pbp_link else pbp_link
                if "?" in path:
                    p, qs = path.split("?", 1)
                    pb = get(p, **dict(urllib.parse.parse_qsl(qs)))
                else:
                    pb = get(path)
            pbd = (pb or {}).get("data")
            npts = len(json.dumps(pbd)) if pbd else 0
            print(f"   {(r.get('tournament') or {}).get('name')} | {(r.get('player1') or {}).get('name')} d {(r.get('player2') or {}).get('name')} {r.get('result')}"
                  f" | stats: {'yes' if d else 'NO'} ({len(json.dumps(d))} chars) | point-by-point: {'yes' if npts > 200 else 'NO'} ({npts} chars)")
            if d and tour == "atp" and day == "2026-11-11":
                print("   stats sample:", json.dumps(d)[:700])
            if npts > 200 and tour == "atp" and day == "2026-11-11":
                print("   pbp sample:", json.dumps(pbd)[:700])
print("requests used:", used)
