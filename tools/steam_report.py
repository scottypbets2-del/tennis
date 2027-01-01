"""Steam report: Pinnacle open -> close moves graded against results.

python tools/steam_report.py ODDS_DB RESULT_DB [RESULT_DB ...]
  ODDS_DB    : a DB with table match_odds(match_id, odds JSON with ml/tot o+c) e.g. oddspapi-2026.db
  RESULT_DB  : DBs with matches + tournaments (tennis.db, api-2026.db, ...)
Moneyline steam = change in Pinnacle's no-vig win chance from open to close, in percentage points.
Totals steam = the line moved (0.5+ games) or, same line, the over's no-vig chance moved 3+ points.
ROI is per 1 unit staked, at Pinnacle's price (open or close). Retirements, walkovers, defaults left out.
"""
import json, re, sqlite3, sys
from collections import defaultdict


def games(score):
    g = 0
    for s in (score or "").split():
        m = re.match(r"\[?(\d+)-(\d+)", s)
        if not m:
            return None
        x, y = int(m.group(1)), int(m.group(2))
        g += 1 if max(x, y) >= 8 else x + y           # a 10-point match tiebreak counts as one game
    return g or None


def group(tour, cat):
    tour, cat = (tour or "").upper(), (cat or "").upper()
    if tour == "ATP":
        return "ATP tour"
    if tour == "WTA":
        return "WTA 125" if cat == "WTA125" else "WTA tour"
    if tour == "CHALLENGER":
        return "Challenger"
    if tour == "ITF":
        return "ITF Men" if cat.startswith("M") else "ITF Women"
    return "other"


def nv(a, b):
    return (1 / a) / (1 / a + 1 / b)


def main(odds_db, *result_dbs):
    res = {}
    for f in result_dbs:
        c = sqlite3.connect(f)
        for mid, p1, p2, w, score, note, status, tour, cat, start in c.execute(
                "SELECT m.match_id, m.p1_id, m.p2_id, m.winner_id, m.score, m.result_note, m.status, t.tour, t.category, t.start_date"
                " FROM matches m JOIN tournaments t USING(tournament_key) WHERE m.winner_id IS NOT NULL"):
            if note or (status and status not in ("PC",)) or re.search(r"RET|W/?O|DEF|ABN", score or "", re.I):
                continue
            res[mid] = (p1, p2, w, score, group(tour, cat), start)
    ml = defaultdict(lambda: defaultdict(lambda: [0, 0, 0.0, 0.0, 0.0]))   # [n, wins, roi_open, roi_close, sum close chance]
    tot = defaultdict(lambda: defaultdict(lambda: [0, 0, 0, 0.0, 0.0]))    # [n, over wins, pushes, roi_open(over), roi_close(over)]
    o = sqlite3.connect(odds_db)
    used = 0
    for mid, raw in o.execute("SELECT match_id, odds FROM match_odds WHERE odds IS NOT NULL"):
        r = res.get(mid)
        if not r:
            continue
        d = json.loads(raw)
        p1, p2, w, score, grp, start = r
        m = d.get("ml") or {}
        if m.get("o") and m.get("c") and all(m["o"]) and all(m["c"]):
            po, pc = nv(*m["o"]), nv(*m["c"])
            side = 0 if pc >= po else 1                       # steamed side, in the odds' p1 order
            mv = abs(pc - po) * 100
            first = d.get("p1", p1)
            won_p1 = (w == first)
            won = won_p1 if side == 0 else not won_p1
            k_o, k_c = m["o"][side], m["c"][side]
            chance_c = pc if side == 0 else 1 - pc
            fav = "fav" if (po if side == 0 else 1 - po) >= 0.5 else "dog"
            b = "0-2" if mv < 2 else "2-5" if mv < 5 else "5-10" if mv < 10 else "10+"
            for key in (("ALL", b), (grp, b), ("ALL " + fav, b)):
                s = ml[key[0]][key[1]]
                s[0] += 1; s[1] += won
                s[2] += (k_o - 1) if won else -1
                s[3] += (k_c - 1) if won else -1
                s[4] += chance_c
            used += 1
        t = d.get("tot") or {}
        g = games(score)
        if g and t.get("o") and t.get("c") and all(t["o"]) and all(t["c"]):
            (lo, oo, uo), (lc, oc, uc) = t["o"], t["c"]
            dl = lc - lo
            dp = (nv(oc, uc) - nv(oo, uo)) * 100
            if abs(dl) >= 0.5:
                way = "over" if dl > 0 else "under"
                kind = "line moved"
            elif abs(dp) >= 3:
                way = "over" if dp > 0 else "under"
                kind = "price only"
            else:
                way, kind = "over", "no steam"
            for key in ((kind, way), (grp, f"{kind} {way}")):
                s = tot[key[0]][key[1]]
                s[0] += 1
                # bet the steamed side at the open (line + price) and at the close
                for i, (line, ko, ku) in enumerate(((lo, oo, uo), (lc, oc, uc))):
                    if g == line:
                        if i == 0: s[2] += 1
                        continue
                    hit = (g > line) if way == "over" else (g < line)
                    k = ko if way == "over" else ku
                    if i == 0:
                        s[1] += hit
                    s[3 + i] += (k - 1) if hit else -1
    print(f"matches graded (moneyline): {used}")
    print("\nMONEYLINE - bet the side the line moved toward")
    print(f"{'group':14} {'move pts':8} {'n':>6} {'win%':>6} {'close says':>10} {'ROI@open':>9} {'ROI@close':>9}")
    for g in ["ALL", "ALL fav", "ALL dog", "ATP tour", "WTA tour", "WTA 125", "Challenger", "ITF Men", "ITF Women"]:
        for b in ("0-2", "2-5", "5-10", "10+"):
            s = ml[g].get(b)
            if not s or not s[0]:
                continue
            print(f"{g:14} {b:8} {s[0]:6d} {100*s[1]/s[0]:6.1f} {100*s[4]/s[0]:10.1f} {100*s[2]/s[0]:+8.1f}% {100*s[3]/s[0]:+8.1f}%")
    print("\nTOTALS - bet the way the total moved (at the open line/price, and at the close)")
    print(f"{'group':14} {'move':22} {'n':>6} {'hit%':>6} {'ROI@open':>9} {'ROI@close':>9}")
    for g in ["line moved", "price only", "no steam", "ATP tour", "WTA tour", "WTA 125", "Challenger", "ITF Men", "ITF Women"]:
        for k, s in sorted(tot[g].items()):
            if not s[0]:
                continue
            dec = s[0] - s[2]
            print(f"{g:14} {k:22} {s[0]:6d} {100*s[1]/max(dec,1):6.1f} {100*s[3]/s[0]:+8.1f}% {100*s[4]/s[0]:+8.1f}%")


if __name__ == "__main__":
    main(*sys.argv[1:])
