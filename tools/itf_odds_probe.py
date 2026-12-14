import json, os, urllib.request
KEY = os.environ["RAPIDAPI_KEY"].strip(); HOST = "tennis-api-atp-wta-itf.p.rapidapi.com"
def get(p):
    req = urllib.request.Request(f"https://{HOST}{p}", headers={"X-RapidAPI-Key": KEY, "X-RapidAPI-Host": HOST})
    return json.load(urllib.request.urlopen(req, timeout=60))
for tour, day in (("atp", "2026-12-12"), ("wta", "2026-12-11"), ("atp", "2023-05-10"), ("wta", "2021-08-04"), ("atp", "2018-03-07")):
    r = get(f"/tennis/v2/{tour}/results/{day}")
    data = r.get("data", [])
    itf = [x for x in data if (x.get("tournament") or {}).get("rankId") == 0]
    print("DAY", tour, day, "matches", len(data), "itf", len(itf), "itf with odd1", sum(1 for x in itf if x.get("odd1")), "| meta", {k: v for k, v in r.items() if k != "data"})
    for x in itf[:4]:
        mk = f'{x["player1Id"]}-{x["player2Id"]}-{x["tournamentId"]}-{x["roundId"]}'
        o = get(f"/tennis/v2/matches/{mk}/odds").get("odds", [])
        pin = [(b["k1"], b["k2"], b["id1_o"]) for b in o if b.get("bookmaker") == "Pinnacle"]
        mar = [(b["k1"], b["k2"], b.get("total"), b.get("totalUnit")) for b in o if b.get("bookmaker") == "Marathonbet"]
        print("  ITF", x["tournament"]["name"], x["player1"]["name"], "v", x["player2"]["name"], "feed", x.get("odd1"), x.get("odd2"), "| pinnacle", pin, "| marathon", mar)
