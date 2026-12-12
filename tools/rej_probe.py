import json, os, sys, re
sys.path.insert(0, ".")
from scraper import pbp
from scraper.tennisapi import Api, API_PLAYER
api = Api(os.environ["RAPIDAPI_KEY"].strip())
d = json.load(open("tools/rej.json"))
for mid, live, p1, p2, w, score, _ in d["rows"]:
    tour = live.split(":")[1]; key = live.split(":")[2]
    rep = api.get("/tennis/v2/extend/api/event/pbp/" + key.replace("-", "/"))
    tm = {int(k): v for k, v in d["ids"][tour].items()}
    ids = {k: (tm.get(k) or API_PLAYER[tour] + k) for k in pbp._ids(rep)}
    rows = pbp.parse(mid, rep, ids, (p1, p2, w, score)) or []
    out = []
    for i in range(1, 6):
        won = {p1: 0, p2: 0, None: 0}
        n = 0
        for r in rows:
            if r[1] == i:
                n += 1
                if r[5] is not None:
                    won[r[3] if r[5] else r[4]] = won.get(r[3] if r[5] else r[4], 0) + 1
        if n: out.append(f"s{i}:{won.get(w,0)}-{won.get(p2 if w == p1 else p1,0)}(n{n})")
    meta = (rep or {}).get("meta") or {}
    print("REJ", live, score, "|", " ".join(out), "| ids", p1, p2, w, "meta", [(meta.get('player1') or {}).get('id'), (meta.get('player2') or {}).get('id')], "mapped", ids, "| agrees", pbp.agrees(rows, p1, p2, w, score))
