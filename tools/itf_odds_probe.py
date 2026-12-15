"""One-off test: does the Tennis API (Matchstat) have ITF draws we can match to ours, and Pinnacle /
Marathonbet closing odds for those matches? A few hundred requests. Prints only counts and samples."""
import collections
import json
import os
import random
import re
import sqlite3
import sys
import unicodedata
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scraper.tennisapi import Api, level  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
api = Api(os.environ["RAPIDAPI_KEY"].strip())
random.seed(1)


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z ]+", " ", s).split()


def surname(name):
    w = norm(name)
    return w[-1] if w else ""


def ours(year):
    f = ROOT / "data" / ("tennis.db" if year >= 2026 else f"history/itf-{year}.db")
    c = sqlite3.connect(f)
    ts = c.execute("""SELECT tournament_key, name, category, city, start_date FROM tournaments
                      WHERE (tournament_key LIKE 'M-ITF-%' OR tournament_key LIKE 'W-ITF-%') AND start_date LIKE ?""",
                   (f"{year}%",)).fetchall()
    names = dict(c.execute("SELECT player_id, name FROM players"))
    ms = collections.defaultdict(list)
    for k, p1, p2, w in c.execute("""SELECT tournament_key, p1_id, p2_id, winner_id FROM matches
                                      WHERE status='PC' AND (tournament_key LIKE 'M-ITF-%' OR tournament_key LIKE 'W-ITF-%')"""):
        ms[k].append((names.get(p1, ""), names.get(p2, "")))
    return ts, ms


total = collections.Counter()
for year, month in ((2026, "2026-11"), (2023, "2023-10"), (2019, "2019-06")):
    ts, ms = ours(year)
    print(f"\n=== {year}: our ITF tournaments {len(ts)}")
    for tour, g in (("atp", "M"), ("wta", "W")):
        cal = api.get(f"/tennis/v2/{tour}/tournament/calendar/{year}") or {}
        rows = cal.get("data") or []
        itf = [r for r in rows if not level(tour, r.get("tier"), r.get("rankId"))]
        print(f"{tour}: calendar {len(rows)}, not ATP/WTA/Challenger {len(itf)}; tiers:",
              collections.Counter((r.get("rankId"), r.get("tier")) for r in itf).most_common(8))
        if itf:
            print("  sample:", json.dumps(itf[0])[:400])
        pick = [r for r in itf if str(r.get("date", ""))[:7] == month]
        random.shuffle(pick)
        for t in pick[:6]:
            start = str(t.get("date"))[:10]
            city = norm(re.sub(r"^[MW]\d+\s*", "", (t.get("name") or "").split(" - ")[-1]))
            cand = [x for x in ts if x[0].startswith(g) and abs((date.fromisoformat(x[4]) - date.fromisoformat(start)).days) <= 6
                    and city and set(city) & set(norm(x[3]))]
            doc = api.get(f"/tennis/v2/tournament/{tour}/{t['id']}/{year}/draws", includeAll="true", fullBracket="true") or {}
            data = doc.get("data", doc) or {}
            done = [r for r in (data.get("singles") or []) + (data.get("qualifying") or [])
                    if isinstance(r, dict) and r.get("result") and (r.get("player1") or {}).get("name")]
            mine = ms.get(cand[0][0], []) if len(cand) == 1 else []
            pairs = {frozenset((surname(a), surname(b))) for a, b in mine}
            hit = [r for r in done if frozenset((surname(r["player1"]["name"]), surname(r["player2"]["name"]))) in pairs]
            print(f"  {t.get('name')!r} {start} -> ours {[c[1] for c in cand]}; API finished {len(done)}, ours {len(mine)}, matched {len(hit)}")
            total["events"] += 1
            total["mapped"] += len(cand) == 1
            total["api_matches"] += len(done)
            total["our_matches"] += len(mine)
            total["matched"] += len(hit)
            for r in random.sample(hit, min(6, len(hit))):
                key = r.get("matchKey") or f"{r.get('player1Id')}-{r.get('player2Id')}-{t['id']}-{r.get('roundId')}"
                o = api.get(f"/tennis/v2/matches/{key}/odds") or {}
                books = {x.get("bookmaker"): x for x in (o.get("odds") or []) if x.get("k1")}
                total["odds_asked"] += 1
                total["pinnacle"] += "Pinnacle" in books
                total["marathon"] += "Marathonbet" in books
                total["marathon_total"] += bool((books.get("Marathonbet") or {}).get("total"))
                total[f"pinnacle_{year}"] += "Pinnacle" in books
                total[f"asked_{year}"] += 1
                if total["odds_asked"] <= 3:
                    print("    odds sample:", json.dumps(o)[:500])
print("\nTOTALS:", dict(total))
print("requests used:", api.used)
