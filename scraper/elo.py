"""Elo ratings for every player in the database: one overall rating and one per surface (hard, clay, grass).

Every player starts at 1500. After each completed match (walkovers and retirements left out) the winner
takes points from the loser: K * (1 - expected), with K = 250 / (matches played + 5) ** 0.4, so a new
player's rating settles quickly and an established one moves slowly (FiveThirtyEight's tennis Elo).
Matches go in date order, qualifying before the main draw, earlier rounds first.

A match is predicted from the blend of overall and surface Elo (half each): surface ratings stand on fewer
matches, and the blend predicts better than either alone.
"""
import math
from collections import defaultdict

START = 1500.0
SURF = {"Hard": "hard", "Indoor Hard": "hard", "Carpet": "hard", "Clay": "clay", "Indoor Clay": "clay", "Grass": "grass"}


def k(n):
    return 250.0 / (n + 5) ** 0.4


def expect(a, b):
    return 1.0 / (1.0 + 10 ** ((b - a) / 400.0))


def matches(con):
    """Completed singles matches in playing order: (match_id, day, surface key, winner, loser, p1, p2, tournament)."""
    q = """SELECT m.match_id, COALESCE(l.match_date, t.start_date) AS day, t.surface, t.indoor_outdoor,
                  m.winner_id, m.p1_id, m.p2_id, m.tournament_key, m.draw, m.round, m.result_note
           FROM matches m JOIN tournaments t USING(tournament_key) LEFT JOIN match_links l USING(match_id)
           WHERE m.status='PC' AND m.winner_id IS NOT NULL AND m.p1_id IS NOT NULL AND m.p2_id IS NOT NULL
             AND t.start_date IS NOT NULL AND t.start_date != ''
           ORDER BY t.start_date, m.draw DESC, m.round, day"""
    for mid, day, surf, io, w, p1, p2, key, draw, rnd, note in con.execute(q):
        if note in ("WO", "W/O", "RET", "DEF") or w not in (p1, p2):
            continue
        label = f"Indoor {surf}" if io == "Indoor" and surf in ("Hard", "Clay") else surf
        yield mid, day, SURF.get(label), w, p2 if w == p1 else p1, p1, p2, key


def run(con):
    """Rates every match in order. Returns (ratings, history, predictions):
    ratings[pid] = {"all": elo, "hard": ..., "n": matches, "n_hard": ..., "last": day}
    history[pid] = [(day, overall, surface key, surface elo)] after each match
    predictions[match_id] = (p1's win chance before the match, from the blend)"""
    elo = defaultdict(lambda: {"all": START, "n": 0})
    hist = defaultdict(list)
    pred = {}
    for mid, day, s, w, l, p1, p2, key in matches(con):
        A, B = elo[w], elo[l]
        ea = expect(A["all"], B["all"])
        if s:
            sa, sb = A.get(s, START), B.get(s, START)
            es = expect(sa, sb)
            blend = expect((A["all"] + sa) / 2, (B["all"] + sb) / 2)
        else:
            blend = ea
        pred[mid] = blend if w == p1 else 1 - blend
        ka, kb = k(A["n"]), k(B["n"])
        A["all"] += ka * (1 - ea)
        B["all"] -= kb * (1 - ea)
        A["n"] += 1
        B["n"] += 1
        if s:
            ns_a, ns_b = A.get("n_" + s, 0), B.get("n_" + s, 0)
            A[s] = sa + k(ns_a) * (1 - es)
            B[s] = sb - k(ns_b) * (1 - es)
            A["n_" + s], B["n_" + s] = ns_a + 1, ns_b + 1
        for pid, P in ((w, A), (l, B)):
            P["last"] = day
            hist[pid].append((day, round(P["all"], 1), s, round(P[s], 1) if s else None))
    return elo, hist, pred


def match_chance(r1, r2, surface=None):
    """p1's chance to beat p2 from their current ratings, on this surface if given."""
    s = SURF.get(surface or "")
    if not s:
        return expect(r1["all"], r2["all"])
    return expect((r1["all"] + r1.get(s, START)) / 2, (r2["all"] + r2.get(s, START)) / 2)


def write(con, docs, today=None):
    """Rates everything, writes docs/elo.json (active players, for the Elo rankings page) and returns
    {player id: {"elo": {...}, "elo_h": [[day, elo], ...]}} for the player pages."""
    import json
    from datetime import date, timedelta
    E, H, _ = run(con)
    today = today or date.today()
    since = (today - timedelta(days=365)).isoformat()
    women = {r[0] for r in con.execute("""SELECT p1_id FROM matches WHERE tournament_key LIKE 'W-%' OR tournament_key LIKE 'T-%'
                                          UNION SELECT p2_id FROM matches WHERE tournament_key LIKE 'W-%' OR tournament_key LIKE 'T-%'""")}
    names = {r[0]: (r[1], r[2]) for r in con.execute("SELECT player_id, name, nationality FROM players")}
    r1 = lambda v: round(v) if v is not None else None
    lists = {"men": [], "women": []}
    for pid, v in E.items():
        if v["n"] >= 30 and (v.get("last") or "") >= since and pid in names:
            lists["women" if pid in women else "men"].append(
                [pid, *names[pid], r1(v["all"]), r1(v.get("hard")), r1(v.get("clay")), r1(v.get("grass")),
                 v["n"], v.get("n_hard", 0), v.get("n_clay", 0), v.get("n_grass", 0), v.get("last")])
    rank = {}
    for g, rows in lists.items():
        rows.sort(key=lambda r: -r[3])
        for i, r in enumerate(rows, 1):
            rank[r[0]] = (i, len(rows))
    (docs / "elo.json").write_text(json.dumps(
        {"updated": today.isoformat(), "cols": ["id", "name", "nat", "all", "hard", "clay", "grass", "n", "n_hard", "n_clay", "n_grass", "last"],
         **lists}, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    out = {}
    for pid, v in E.items():
        weekly = {}
        for day, overall, _s, _se in H.get(pid, []):
            if day:
                d = date.fromisoformat(day[:10])
                weekly[(d - timedelta(days=d.weekday())).isoformat()] = overall     # last rating of each week
        out[pid] = {"elo": {"all": r1(v["all"]), "hard": r1(v.get("hard")), "clay": r1(v.get("clay")), "grass": r1(v.get("grass")),
                            "n": v["n"], "n_hard": v.get("n_hard", 0), "n_clay": v.get("n_clay", 0), "n_grass": v.get("n_grass", 0),
                            "rank": rank.get(pid, (None, None))[0], "of": rank.get(pid, (None, None))[1]},
                    "elo_h": [[d, round(e)] for d, e in sorted(weekly.items())]}
    print(f"elo: {len(E)} players rated, {len(lists['men'])} men and {len(lists['women'])} women active", flush=True)
    return out
