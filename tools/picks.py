"""Match report for the picker: every upcoming Challenger / ATP / WTA match (or one tournament's), with each player's
form on the match's surface, the level of each result, the last two weeks, class (ranking, Elo), a home
flag, three-setters against opponents like today's, head-to-head on the surface, Elo's fair price and
Pinnacle's current lines.   python tools/picks.py [tournament words] ; PICKS_WANT env works too.

Matches come from the schedule feed and, for ones it lacks (late-added qualifiers), from our own draws.
Rules it reflects: tools/picker_rules.md.  Ends with an Elo snapshot line per match (SNAP {...})."""
import bisect, json, os, re, sqlite3, sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scraper import combine, elo, schedule
from scraper.tennisapi import Api

ROOT = Path(__file__).resolve().parent.parent
WANT = (" ".join(sys.argv[1:]) or os.environ.get("PICKS_WANT", "")).lower()
con = combine.build()
E, H, PRED = elo.run(con)
today = datetime.now(timezone.utc).date()

fx = schedule.fetch(Api(os.environ["RAPIDAPI_KEY"].strip()), [(today + timedelta(days=n)).isoformat() for n in (0, 1, 2)])
try:
    prices = schedule.pinnacle_now(con, today)
except Exception as e:
    print("no prices:", e)
    prices = {}
doc = schedule.build(con, fx, today, prices)
tours = {t["key"]: t for t in doc["tournaments"]}

T = {r[0]: r[1:] for r in con.execute("SELECT tournament_key, name, category, nation, surface, indoor_outdoor, start_date FROM tournaments")}
def skey(k):
    _, _, _, s, io, _ = T.get(k, (None,) * 6)
    return elo.SURF.get(f"Indoor {s}" if io == "Indoor" and s in ("Hard", "Clay") else s)
P = {r[0]: r[1:] for r in con.execute("SELECT player_id, name, nationality FROM players")}

# ---- matches: the feed, plus this week's undecided draw matches the feed lacks -----------------------
LEVELS = tuple(os.environ.get("PICKS_LEVELS", "C-,A-,T-").split(","))     # Challenger, ATP, WTA
matches = [m for m in doc["matches"] if m["key"].startswith(LEVELS) and not m.get("winner")]
have = {(m["key"], frozenset((m["p1"].get("id"), m["p2"].get("id")))) for m in matches}
for mid, k, p1, p2, rd in con.execute(
        """SELECT m.match_id, m.tournament_key, m.p1_id, m.p2_id, m.round_name FROM matches m JOIN tournaments t USING(tournament_key)
           WHERE substr(m.tournament_key, 1, 2) IN ('C-', 'A-', 'T-') AND m.winner_id IS NULL AND COALESCE(m.status, '') NOT IN ('PC', 'WO', 'RET')
             AND m.p1_id IS NOT NULL AND m.p2_id IS NOT NULL AND t.start_date >= ? AND t.start_date <= ?""",
        ((today - timedelta(days=8)).isoformat(), today.isoformat())):
    if (k, frozenset((p1, p2))) in have:
        continue
    pr = prices.get(mid, {})
    matches.append({"key": k, "mid": mid, "rd": rd, "time": None, "from_draw": True, "ml": pr.get("ml"), "tot": pr.get("tot"),
                    "p1": {"id": p1, "name": P.get(p1, ("?",))[0], "nat": P.get(p1, (None, None))[1]},
                    "p2": {"id": p2, "name": P.get(p2, ("?",))[0], "nat": P.get(p2, (None, None))[1]}})
    tours.setdefault(k, {"t": T.get(k, ("?",))[0]})

# ---- every player's results since 2023, newest first ---------------------------------------------------
def pre_elo(pid, day):
    """A player's overall Elo going into `day` (their rating after their last match before it)."""
    h = H.get(pid) or []
    i = bisect.bisect_left([x[0] or "" for x in h], day or "")
    return h[i - 1][1] if i else elo.START

rows = defaultdict(list)
for mid, k, day, w, p1, p2, score, note, rd in con.execute(
        """SELECT m.match_id, m.tournament_key, COALESCE(l.match_date, t.start_date), m.winner_id, m.p1_id, m.p2_id, m.score, m.result_note, m.round_name
           FROM matches m JOIN tournaments t USING(tournament_key) LEFT JOIN match_links l USING(match_id)
           WHERE m.status='PC' AND m.winner_id IS NOT NULL AND t.start_date >= '2023-01-01'"""):
    if note in ("WO", "W/O") or mid not in PRED:
        continue
    clean = re.sub(r"\(\d+\)", "", score or "")
    sets = re.findall(r"(\d+)-(\d+)", re.sub(r"\[[^\]]*\]", "", clean))
    g = sum(int(a) + int(b) for a, b in sets) if note != "RET" else None
    three = len(sets) >= 3 or "[" in clean
    for me, opp in ((p1, p2), (p2, p1)):
        rows[me].append({"day": day, "won": w == me, "opp": opp, "s": skey(k), "g": g, "three": three, "lvl": T.get(k, (None, None))[1],
                         "t": T.get(k, ("",))[0], "rd": rd, "score": score, "exp": PRED[mid] if me == p1 else 1 - PRED[mid]})
for v in rows.values():
    v.sort(key=lambda r: r["day"] or "", reverse=True)

# ---- ranking history (Tennis API ids), for class -----------------------------------------------------
api_of = defaultdict(list)                       # our id -> Tennis API ids (ATP 700e9 + id, WTA 710e9 + id)
for pid in P:
    if 700e9 <= pid < 720e9:
        api_of[pid].append(pid)
for old, new in con.execute("SELECT old, new FROM temp.merge_map"):
    if 700e9 <= old < 720e9:
        api_of[new].append(old)
best = {}
since = (today - timedelta(days=730)).isoformat()
for f in sorted((ROOT / "data" / "history").glob("rankings-*.db")):
    r = sqlite3.connect(f)
    for tour, aid, rk in r.execute("SELECT tour, api_id, MIN(rank) FROM rk WHERE week >= ? GROUP BY tour, api_id", (since,)):
        key = (710e9 if tour == "wta" else 700e9) + aid
        best[key] = min(best.get(key, 9999), rk)
    r.close()

import unicodedata
def nkey(n):
    return " ".join(unicodedata.normalize("NFKD", n or "").encode("ascii", "ignore").decode().lower().replace("-", " ").split())
by_name = {}                                      # name -> best rank, for players whose ids aren't linked
for f in sorted((ROOT / "data" / "history").glob("rankings-*.db")):
    r = sqlite3.connect(f)
    for tour, aid, nm in r.execute("SELECT tour, api_id, name FROM rk_players"):
        key = (710e9 if tour == "wta" else 700e9) + aid
        if key in best:
            by_name[nkey(nm)] = min(by_name.get(nkey(nm), 9999), best[key])
    r.close()

def klass(pid, rank_now):
    b = min([best.get(a, 9999) for a in api_of.get(pid, [])] or [9999])
    if b == 9999:
        b = by_name.get(nkey(P.get(pid, ("",))[0]), 9999)
    e = E.get(pid, {})
    peak = max([x[1] for x in H.get(pid, []) if (x[0] or "") >= since] or [0])
    return (f"rank {rank_now or '–'}, best in 2 yrs {b if b < 9999 else '–'} | Elo {e.get('all', 0):.0f} (2-yr peak {peak:.0f})")

def lvl(c):
    return (c or "?").replace("ATP", "A").replace("WTA", "T").replace("Grand Slam", "GS")

def form(pid, s, opp_elo_now):
    L = [r for r in rows.get(pid, []) if r["s"] == s]
    if not L:
        return "no matches on this surface since 2023"
    last10 = L[:10]
    w10 = sum(r["won"] for r in last10)
    yr = [r for r in L if (r["day"] or "") >= (today - timedelta(days=365)).isoformat()]
    above = sum(r["won"] - r["exp"] for r in last10)
    two = [r for r in rows.get(pid, []) if (r["day"] or "") >= (today - timedelta(days=15)).isoformat()]
    gm = [r["g"] for r in yr if r["g"]]
    # three-setters against opponents no stronger than today's (Elo at the time within 50 of today's opponent)
    like = [r for r in last10 if pre_elo(r["opp"], r["day"]) <= opp_elo_now + 50]
    out = [f"last10 {w10}-{len(last10) - w10} [{' '.join(lvl(r['lvl']) + ':' + ('W' if r['won'] else 'L') for r in last10)}]",
           f"above-Elo {above:+.1f}",
           f"12m {sum(r['won'] for r in yr)}-{len(yr) - sum(r['won'] for r in yr)}",
           f"avg games {sum(gm) / len(gm):.1f}" if gm else "avg games –",
           f"3-setters {sum(r['three'] for r in last10)}/{len(last10)}, vs opponents like today's {sum(r['three'] for r in like)}/{len(like)}"]
    two_s = ", ".join(f"{lvl(r['lvl'])} {(r['rd'] or '')[:12]} {'W' if r['won'] else 'L'} v {P.get(r['opp'], ('?',))[0]} {r['score'] or ''}" for r in two[:6])
    return " | ".join(out) + f"\n      last 2 weeks (any surface): {two_s or 'no matches'}"

amer = lambda d: "–" if not d else (f"+{round((d - 1) * 100)}" if d >= 2 else f"-{round(100 / (d - 1))}")
fair = lambda p: f"+{round(100 * (1 - p) / p)}" if p < 0.5 else f"-{round(100 * p / (1 - p))}"
NAMES = {"clay": "Clay", "hard": "Hard", "grass": "Grass"}

for m in sorted(matches, key=lambda m: (tours.get(m["key"], {}).get("t") or "", m.get("time") or "9")):
    t = tours.get(m["key"], {})
    if WANT and WANT not in (t.get("t") or "").lower():
        continue
    a, b = m["p1"], m["p2"]
    s = skey(m["key"])
    nation = T.get(m["key"], (None, None, None))[2]
    print(f"\n=== {t.get('t')} {m.get('rd') or ''} {m.get('time') or 'time TBA'}{' (from our draw: not in the fixture feed)' if m.get('from_draw') else ''}"
          f" :: {a['name']} vs {b['name']} | surface {s} | country {nation}")
    if m.get("ml"):
        k1, k2 = m["ml"]
        q = (1 / k1) / (1 / k1 + 1 / k2)
        print(f"  Pinnacle ML {amer(k1)} / {amer(k2)}  (no-vig {q:.0%} / {1 - q:.0%})", end="")
    else:
        print("  Pinnacle: no line yet", end="")
    if m.get("tot"):
        print(f"  | total {m['tot'][0]} o {amer(m['tot'][1])} u {amer(m['tot'][2])}", end="")
    print()
    ea, eb = E.get(a.get("id"), {}), E.get(b.get("id"), {})
    if ea and eb:
        pe = elo.match_chance(ea, eb, NAMES.get(s))
        print(f"  Elo {pe:.0%} for {a['name']} -> fair price {fair(pe)} / {fair(1 - pe)}")
    for p, o in ((a, b), (b, a)):
        if not p.get("id"):
            continue
        home = " HOME" if nation and P.get(p["id"], (None, None))[1] == nation else ""
        print(f"  {p['name'][:26]:26}{home} | {klass(p['id'], p.get('rank'))}")
        print(f"      {form(p['id'], s, E.get(o.get('id'), {}).get('all', elo.START))}")
    if a.get("id") and b.get("id"):
        h = [r for r in rows.get(a["id"], []) if r["opp"] == b["id"]]
        print(f"  H2H ({a['name'].split()[-1]} first): {s} {sum(r['won'] for r in h if r['s'] == s)}-{sum(not r['won'] for r in h if r['s'] == s)},"
              f" all {sum(r['won'] for r in h)}-{len(h) - sum(r['won'] for r in h)}: "
              + "; ".join(f"{r['day']} {r['t']} {'W' if r['won'] else 'L'} {r['score']}" for r in h[:4]))

# Elo snapshot of every upcoming Challenger match (to grade Elo's price against Pinnacle's close later)
for m in matches:
    a, b = m["p1"], m["p2"]
    ea, eb = E.get(a.get("id"), {}), E.get(b.get("id"), {})
    pe = elo.match_chance(ea, eb, NAMES.get(skey(m["key"]))) if ea and eb else None
    print("SNAP " + json.dumps({"t": tours.get(m["key"], {}).get("t"), "key": m["key"], "mid": m.get("mid"), "time": m.get("time"),
                                "p1": a.get("name"), "p1_id": a.get("id"), "p2": b.get("name"), "p2_id": b.get("id"),
                                "elo_p1": round(pe, 4) if pe else None, "ml_now": m.get("ml"), "tot_now": m.get("tot")}))
