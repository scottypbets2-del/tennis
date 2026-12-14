import json, os, urllib.request
KEY = os.environ["RAPIDAPI_KEY"].strip(); HOST = "tennis-api-atp-wta-itf.p.rapidapi.com"
for live, p1, od in json.load(open("tools/odds_cmp.json")):
    mk = live.split(":")[2]
    req = urllib.request.Request(f"https://{HOST}/tennis/v2/matches/{mk}/odds", headers={"X-RapidAPI-Key": KEY, "X-RapidAPI-Host": HOST})
    d = json.load(urllib.request.urlopen(req, timeout=60))
    pin = [o for o in d.get("odds", []) if o.get("bookmaker") == "Pinnacle"]
    if not pin:
        print("CMP", mk, "no pinnacle"); continue
    o = pin[0]
    k = [o["k1"], o["k2"]] if str(o["id1_o"]) == str(p1 % 10**11) or p1 > 10**11 and str(p1 - 700000000000) == str(o["id1_o"]) else [o["k2"], o["k1"]]
    print("CMP", mk, "matchstat", k, "| oddspapi open", od["ml"]["o"], "close", od["ml"]["c"], "| units", o.get("totalUnit"), o.get("handicapUnit"), o.get("total"))
