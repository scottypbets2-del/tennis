"""One-off: event types and one full finished match (Challenger and ITF) from api-tennis.com. ~4 requests."""
import json, os, urllib.parse, urllib.request
KEY = os.environ["APITENNIS_KEY"].strip()
def get(method, **q):
    url = "https://api.api-tennis.com/tennis/?" + urllib.parse.urlencode({"method": method, "APIkey": KEY, **q})
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "tennis-site"}), timeout=120) as r:
        return json.load(r)
types = get("get_events").get("result") or []
print("TYPES", json.dumps([(t["event_type_key"], t["event_type_type"]) for t in types]))
want = {t["event_type_type"]: t["event_type_key"] for t in types}
for name in ("Challenger Men Singles", "Itf Women Singles"):
    k = want.get(name)
    if not k: print("no type", name); continue
    ms = [m for m in (get("get_fixtures", date_start="2026-12-10", date_stop="2026-12-10", event_type_key=k).get("result") or [])
          if m.get("event_status") == "Finished" and m.get("pointbypoint")]
    if not ms: print("none", name); continue
    m = ms[0]
    pbp = m.pop("pointbypoint")
    m.pop("statistics", None)
    print("FIXTURE", name, json.dumps(m)[:1500])
    print("PBP games", len(pbp), "| first:", json.dumps(pbp[0])[:900])
    tb = [g for g in pbp if len(g.get("points") or []) > 0 and "tie" in json.dumps(g).lower()][:1] or [g for g in pbp if (g.get("number_game") or "") in ("13",)][:1]
    print("TB-ish:", json.dumps(tb)[:900] if tb else None)
    print("last game:", json.dumps(pbp[-1])[:600])
