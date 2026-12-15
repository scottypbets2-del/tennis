"""One-off test of api-tennis.com: how much ITF point-by-point does it have, and how far back?
Prints counts and one trimmed sample only (never the key). A few dozen requests."""
import collections, json, os, sys, time, urllib.parse, urllib.request, urllib.error

KEY = os.environ.get("APITENNIS_KEY", "").strip()
if not KEY:
    sys.exit("APITENNIS_KEY is missing: add it under Settings > Secrets and variables > Actions")
BASE = "https://api.api-tennis.com/tennis/"


def get(method, **q):
    url = BASE + "?" + urllib.parse.urlencode({"method": method, "APIkey": KEY, **q})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "tennis-site"}), timeout=120) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        print(f"  HTTP {e.code} on {method} {q}")
        return {}
    finally:
        time.sleep(1)


ev = get("get_events")
types = ev.get("result") or []
print("success:", ev.get("success"), "| event types in this plan:", len(types))
print("  ", [t.get("event_type_type") for t in types])
itf = {t["event_type_key"]: t["event_type_type"] for t in types if "itf" in (t.get("event_type_type") or "").lower()
       and "single" in (t.get("event_type_type") or "").lower()}
print("ITF singles types:", itf)
if not itf:
    print("raw get_events reply (trimmed):", json.dumps(ev)[:400])

days = ["2026-12-01", "2026-09-15", "2025-06-11", "2024-05-15", "2023-03-08", "2022-08-10", "2021-10-06", "2020-02-12", "2019-06-12", "2017-07-12"]
shown = False
for d in days:
    for k, name in itf.items():
        r = get("get_fixtures", date_start=d, date_stop=d, event_type_key=k)
        ms = r.get("result") or []
        if not isinstance(ms, list):
            print(d, name, "reply:", json.dumps(r)[:300]); continue
        fin = [m for m in ms if (m.get("event_status") or "").lower() == "finished"]
        pbp = [m for m in fin if m.get("pointbypoint")]
        st = [m for m in fin if m.get("statistics")]
        full = [m for m in pbp if sum(len(g.get("points") or []) for g in m["pointbypoint"]) > 20]
        print(f"{d} {name}: {len(ms)} matches, {len(fin)} finished, point-by-point {len(pbp)} (full {len(full)}), stats {len(st)}")
        if pbp and not shown:
            m = pbp[0]
            print("  sample:", m.get("event_first_player"), "v", m.get("event_second_player"), m.get("tournament_name"), m.get("event_final_result"))
            print("  pbp game:", json.dumps(m["pointbypoint"][0])[:500])
            print("  fields:", sorted(m.keys()))
            shown = True
