"""Match report for the picker: for one tournament's upcoming matches, each player's form on the match's
surface (last 10, last 12 months, opponent quality, momentum), head-to-head on that surface, Elo and
Pinnacle's current lines.   python tools/picks.py Blumenau"""
import json, os, re, sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scraper import combine, elo, schedule
from scraper.tennisapi import Api

WANT = (sys.argv[1] if len(sys.argv) > 1 else "").lower()
con = combine.build()
E, H, PRED = elo.run(con)
SK = elo.SURF

today = datetime.now(timezone.utc).date()
fx = schedule.fetch(Api(os.environ["RAPIDAPI_KEY"].strip()), [(today + timedelta(days=n)).isoformat() for n in (0, 1, 2)])
try:
    prices = schedule.pinnacle_now(con, today)
except Exception as e:
    print("no prices:", e); prices = {}
doc = schedule.build(con, fx, today, prices)
tours = {t["key"]: t for t in doc["tournaments"]}

surf_of = {k: (s, io) for k, s, io in con.execute("SELECT tournament_key, surface, indoor_outdoor FROM tournaments")}
def skey(k):
    s, io = surf_of.get(k, (None, None))
    return SK.get(f"Indoor {s}" if io == "Indoor" and s in ("Hard", "Clay") else s)

rows = defaultdict(list)          # player -> [(day, won, opp, surface, games, expected win chance, tname, rd, score)]
for mid, k, day, w, p1, p2, score, note, tname, rd, cat in con.execute(
        """SELECT m.match_id, m.tournament_key, COALESCE(l.match_date, t.start_date), m.winner_id, m.p1_id, m.p2_id, m.score, m.result_note,
                  t.name, m.round_name, t.category
           FROM matches m JOIN tournaments t USING(tournament_key) LEFT JOIN match_links l USING(match_id)
           WHERE m.status='PC' AND m.winner_id IS NOT NULL AND t.start_date >= '2023-01-01'"""):
    if note in ("WO", "W/O") or mid not in PRED:
        continue
    g = sum(int(a) + int(b) for a, b in re.findall(r"(\d+)-(\d+)", re.sub(r"\(\d+\)|\[[^\]]*\]", "", score or ""))) if note != "RET" else None
    for me, opp in ((p1, p2), (p2, p1)):
        pw = PRED[mid] if me == p1 else 1 - PRED[mid]
        rows[me].append((day, w == me, opp, skey(k), g, pw, tname, rd, score, cat))
for v in rows.values():
    v.sort(key=lambda r: r[0] or "", reverse=True)
names = dict(con.execute("SELECT player_id, name FROM players"))

def form(pid, s):
    L = [r for r in rows.get(pid, []) if r[3] == s]
    last10 = L[:10]
    yr = [r for r in L if (r[0] or "") >= (today - timedelta(days=365)).isoformat()]
    w10 = sum(r[1] for r in last10)
    over = sum(r[1] - r[5] for r in last10)              # wins above what Elo expected: opponent quality
    streak = 0
    for r in L:
        if r[1] == L[0][1]: streak += 1
        else: break
    l5, p5 = sum(r[1] for r in L[:5]), sum(r[1] for r in L[5:10])
    gm = [r[4] for r in yr if r[4]]
    three = sum(1 for r in last10 if len(re.findall(r"\d+-\d+", re.sub(r"\(\d+\)|\[[^\]]*\]", "", r[8] or ""))) >= 3 or "[" in (r[8] or ""))
    seq = " ".join(f"{(r[9] or '?').replace('ATP', 'A').replace('WTA', 'T')}:{'W' if r[1] else 'L'}" for r in last10)   # level of each result
    return (f"last10 {w10}-{len(last10) - w10} [{seq}] above-Elo {over:+.1f} | 12m {sum(r[1] for r in yr)}-{len(yr) - sum(r[1] for r in yr)}"
            f" | streak {'W' if L and L[0][1] else 'L'}{streak} | last5 {l5}-{min(5, len(L)) - l5} vs prev5 {p5}-{max(0, min(5, len(L) - 5)) - p5}"
            f" | 3-setters {three}/{len(last10)} | avg games {sum(gm) / len(gm):.1f} ({len(gm)})" if gm else f"last10 {w10}-{len(last10) - w10} [{seq}] (few matches)")

amer = lambda d: "–" if not d else (f"+{round((d - 1) * 100)}" if d >= 2 else f"-{round(100 / (d - 1))}")
for m in doc["matches"]:
    t = tours.get(m["key"], {})
    if WANT not in (t.get("t") or "").lower() or m.get("winner"):
        continue
    a, b = m["p1"], m["p2"]
    s = skey(m["key"])
    print(f"\n=== {t.get('t')} {m.get('rd') or ''} {m.get('time')} :: {a['name']} ({a.get('rank')}) vs {b['name']} ({b.get('rank')}) surface {s}")
    ml = m.get("ml")
    if ml:
        q = (1 / ml[0]) / (1 / ml[0] + 1 / ml[1])
        print(f"  Pinnacle ML {amer(ml[0])} / {amer(ml[1])}  (no-vig {q:.0%} / {1 - q:.0%})", end="")
    if m.get("tot"):
        print(f"  | total {m['tot'][0]} o {amer(m['tot'][1])} u {amer(m['tot'][2])}", end="")
    print()
    if a.get("id") and b.get("id"):
        ea, eb = E.get(a["id"], {}), E.get(b["id"], {})
        if ea and eb:
            pe = elo.match_chance(ea, eb, {'clay': 'Clay', 'hard': 'Hard', 'grass': 'Grass'}.get(s))
            fair = lambda p: f"+{round(100 * (1 - p) / p)}" if p < 0.5 else f"-{round(100 * p / (1 - p))}"
            print(f"  Elo fair price {fair(pe)} / {fair(1 - pe)}")
            print(f"  Elo chance {pe:.0%} for {a['name']}  (overall {ea['all']:.0f} v {eb['all']:.0f}; {s} {ea.get(s, 0):.0f} v {eb.get(s, 0):.0f})")
        for p in (a, b):
            print(f"  {p['name'][:22]:22} {form(p['id'], s)}")
        h = [r for r in rows.get(a["id"], []) if r[2] == b["id"]]
        hs = [r for r in h if r[3] == s]
        print(f"  H2H on {s}: {sum(r[1] for r in hs)}-{len(hs) - sum(r[1] for r in hs)}  (all surfaces {sum(r[1] for r in h)}-{len(h) - sum(r[1] for r in h)})",
              "; ".join(f"{r[0]} {r[6]} {'W' if r[1] else 'L'} {r[8]}" for r in hs[:4]))

# Elo snapshot of every upcoming Challenger match (for grading Elo's price against Pinnacle's close later)
for m in doc["matches"]:
    if not m["key"].startswith("C-") or m.get("winner"):
        continue
    a, b = m["p1"], m["p2"]
    ea, eb = E.get(a.get("id"), {}), E.get(b.get("id"), {})
    s = skey(m["key"])
    pe = elo.match_chance(ea, eb, {'clay': 'Clay', 'hard': 'Hard', 'grass': 'Grass'}.get(s)) if ea and eb else None
    print("SNAP " + json.dumps({"t": tours.get(m["key"], {}).get("t"), "key": m["key"], "mid": m.get("mid"), "time": m.get("time"),
                                "p1": a.get("name"), "p1_id": a.get("id"), "p2": b.get("name"), "p2_id": b.get("id"),
                                "elo_p1": round(pe, 4) if pe else None, "ml_now": m.get("ml"), "tot_now": m.get("tot")}))
