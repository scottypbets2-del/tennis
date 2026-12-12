import json, os, urllib.request
KEY = os.environ["RAPIDAPI_KEY"].strip(); HOST = "tennis-api-atp-wta-itf.p.rapidapi.com"
for live in json.load(open("tools/pbp_keys.json")):
    key = live.split(":")[2].replace("-", "/")
    req = urllib.request.Request(f"https://{HOST}/tennis/v2/extend/api/event/pbp/{key}", headers={"X-RapidAPI-Key": KEY, "X-RapidAPI-Host": HOST})
    d = json.load(urllib.request.urlopen(req, timeout=60))
    print("RAW", live, json.dumps(d)[:2500])
