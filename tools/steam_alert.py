"""Replay a steam alert over Pinnacle's price timelines.

python tools/steam_alert.py ODDSTIME_DB RESULT_DB [RESULT_DB ...]
An alert fires the first time a player's no-vig win chance is THRESH points above its opening value
(before the start). We bet 1 unit on that player at the price at that moment ("instant"), and at the price
LAG minutes later (time to see the alert and place the bet; skipped if the match has started by then).
Also shows what the same bets would have made at the closing price. Retirements / walkovers left out.
"""
import json, re, sqlite3, sys
from collections import defaultdict
from datetime import datetime, timedelta

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from steam_report import group                     # noqa: E402

THRESHOLDS = (5, 8, 10, 15)
LAG = 30


def nv(a, b):
    return (1 / a) / (1 / a + 1 / b)


def results(dbs):
    res = {}
    for f in dbs:
        c = sqlite3.connect(f)
        for mid, w, score, note, status, tour, cat in c.execute(
                "SELECT m.match_id, m.winner_id, m.score, m.result_note, m.status, t.tour, t.category"
                " FROM matches m JOIN tournaments t USING(tournament_key) WHERE m.winner_id IS NOT NULL"):
            if note or (status and status != "PC") or re.search(r"RET|W/?O|DEF|ABN", score or "", re.I):
                continue
            res[mid] = (w, group(tour, cat))
    return res


def main(tl_db, *result_dbs):
    res = results(result_dbs)
    S = defaultdict(lambda: [0, 0, 0.0, 0, 0, 0.0, 0.0])   # [W, L, units instant, lagW, lagL, units lag, units close]
    con = sqlite3.connect(tl_db)
    graded = 0
    for mid, p1, start, raw in con.execute("SELECT match_id, p1, start, series FROM ml WHERE series IS NOT NULL"):
        r = res.get(mid)
        if not r or not p1:
            continue
        s = json.loads(raw)
        graded += 1
        p_open = nv(s[0][1], s[0][2])
        close = s[-1]
        st = datetime.fromisoformat(start[:19]) if start else None
        for th in THRESHOLDS:
            hit = None
            for i, (t, k1, k2) in enumerate(s):
                p = nv(k1, k2)
                if p - p_open >= th / 100:
                    hit = (i, 0)
                    break
                if p_open - p >= th / 100:
                    hit = (i, 1)
                    break
            if not hit:
                continue
            i, side = hit
            won = (r[0] == p1) == (side == 0)
            k_now = s[i][1 + side]
            t_bet = datetime.fromisoformat(s[i][0]) + timedelta(minutes=LAG)
            lag = None
            if not st or t_bet < st:
                j = max(k for k in range(len(s)) if datetime.fromisoformat(s[k][0]) <= t_bet)
                lag = s[j][1 + side]
            dog = "dog" if (p_open if side == 0 else 1 - p_open) < 0.5 else "fav"
            for key in ((th, "ALL"), (th, dog), (th, r[1])):
                x = S[key]
                x[0] += won; x[1] += not won
                x[2] += (k_now - 1) if won else -1
                x[6] += (close[1 + side] - 1) if won else -1
                if lag:
                    x[3] += won; x[4] += not won
                    x[5] += (lag - 1) if won else -1
    print(f"matches with a timeline and a result: {graded}\n")
    print(f"{'alert at':9} {'group':11} {'record':>11} {'units (instant)':>16} {'record +30m':>12} {'units (+30m)':>13} {'units at close':>15}")
    for th in THRESHOLDS:
        for g in ("ALL", "fav", "dog", "ATP tour", "WTA tour", "WTA 125", "Challenger", "ITF Men", "ITF Women"):
            x = S.get((th, g))
            if not x or not (x[0] + x[1]):
                continue
            print(f"{str(th)+' pts':9} {g:11} {f'{x[0]}-{x[1]}':>11} {x[2]:+16.1f} {f'{x[3]}-{x[4]}':>12} {x[5]:+13.1f} {x[6]:+15.1f}")
        print()


if __name__ == "__main__":
    main(*sys.argv[1:])
