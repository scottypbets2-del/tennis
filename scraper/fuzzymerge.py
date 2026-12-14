"""Find players the Tennis API and the ITF list under different names (spelling, an extra middle or second
surname, name order, a change of country) and write them to data/player_merges.json, which combine.py
applies on top of its exact name-and-country matches.

A pair is accepted only if the two records never played different tournaments in the same week, are of the
same sex, and the ITF side is the only candidate. Rules, from the run that made the first list:
  same name (spaces, hyphens, dots and order ignored), same country
  same rare name (surname held by at most 3 players), other country   - players who switched nations
  same surname, first names one a prefix of the other or very close, no conflicting second surname
  one name has every part of the other plus more (a middle or second surname)
  spelling variant of a rare surname, first names nearly equal

    python -m scraper.fuzzymerge          # rewrites data/player_merges.json from the current data
"""
import collections
import difflib
import json
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "player_merges.json"
NAT = {"SIN": "SGP", "REU": "FRA"}


def toks(s):
    s = re.sub(r"\([^)]*\)", "", s or "")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z ]", " ", s.replace("-", " ").replace(".", " ")).split()


def find(con):
    weeks = collections.defaultdict(dict)
    for pid, tk, sd in con.execute("""SELECT p, m.tournament_key, t.start_date FROM
            (SELECT match_id, p1_id p FROM matches UNION ALL SELECT match_id, p2_id FROM matches) x
            JOIN matches m USING(match_id) JOIN tournaments t ON t.tournament_key = m.tournament_key"""):
        if sd:
            weeks[pid][sd[:10]] = tk

    def clash(a, b):
        return sum(1 for w, tk in weeks[a].items() if w in weeks[b] and weeks[b][w] != tk)

    sur = collections.Counter(t[-1] for (n,) in con.execute("SELECT name FROM players") if (t := toks(n)))
    itf = {}
    for pre in ("M-", "W-"):
        itf[pre] = [(pid, name, (nat or "").upper(), toks(name)) for pid, name, nat in con.execute(
            f"""SELECT player_id, name, nationality FROM players WHERE player_id < 700000000000 AND player_id IN
                (SELECT p1_id FROM matches WHERE tournament_key LIKE '{pre}%' UNION
                 SELECT p2_id FROM matches WHERE tournament_key LIKE '{pre}%')""")]

    def why(t, qt, nat, qnat):
        same = NAT.get(nat, nat) == NAT.get(qnat, qnat)
        if "".join(t) == "".join(qt) or sorted(t) == sorted(qt):
            return "same name" if same else ("same name, other country" if sur[t[-1]] <= 3 else None)
        if not same or len(t) < 2 or len(qt) < 2:
            return None
        middle_ok = not (len(t) >= 3 and len(qt) >= 3 and t[-2] != qt[-2])
        if t[-1] == qt[-1] or (t[-1] in qt and qt[-1] in t):
            a, b = t[0], qt[0]
            if (a.startswith(b) or b.startswith(a) or (a[0] == b[0] and difflib.SequenceMatcher(None, a, b).ratio() >= 0.8)) and middle_ok:
                return "surname + similar first name"
        small, big = (set(t), set(qt)) if len(t) <= len(qt) else (set(qt), set(t))
        if len(small) >= 2 and small < big and t[0] == qt[0]:
            return "extra middle/second name"
        if (difflib.SequenceMatcher(None, " ".join(t), " ".join(qt)).ratio() >= 0.88
                and difflib.SequenceMatcher(None, t[-1], qt[-1]).ratio() >= 0.9
                and difflib.SequenceMatcher(None, t[0], qt[0]).ratio() >= 0.9 and min(sur[t[-1]], sur[qt[-1]]) <= 3):
            return "spelling variant"
        return None

    pairs = []
    for pid, name, nat in con.execute("SELECT player_id, name, nationality FROM players WHERE player_id >= 700000000000 AND player_id < 720000000000"):
        t, nat = toks(name), (nat or "").upper()
        if not t:
            continue
        hits = [(q, qn, qnat, r) for q, qn, qnat, qt in itf["M-" if pid < 710000000000 else "W-"] if (r := why(t, qt, nat, qnat))]
        if sum(1 for h in hits if h[3].startswith("same name")) > 1:
            continue                                     # two ITF players with this name
        good = [h for h in hits if clash(pid, h[0]) == 0]
        if len(good) == 1:
            q, qn, qnat, r = good[0]
            pairs.append({"api_id": pid, "api_name": name, "api_nat": nat, "itf_id": q, "itf_name": qn, "itf_nat": qnat, "why": r})
    return sorted(pairs, key=lambda p: p["api_name"])


def main():
    from . import combine
    con = combine.build(fuzzy=False)
    pairs = find(con)
    note = json.loads(OUT.read_text()).get("note") if OUT.exists() else ""
    OUT.write_text(json.dumps({"note": note, "pairs": pairs}, indent=1, ensure_ascii=False))
    print(f"{len(pairs)} pairs -> {OUT}")


if __name__ == "__main__":
    main()
