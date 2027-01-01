"""Steam tracker: how Pinnacle's line has moved since it opened and since we bet.

python tools/steam.py PINSNAP_DB SNAPS_JSONL PICKS_JSON
  PINSNAP_DB  : data/history/pinsnap-YEAR.db (open + latest Pinnacle lines, refreshed every scrape)
  SNAPS_JSONL : the picker's SNAP lines (names, player ids, start time)
  PICKS_JSON  : tools/picks_DATE.json (our bets and the prices we took)
"""
import json, sqlite3, sys


def am(k):
    if not k:
        return None
    return round((k - 1) * 100) if k >= 2 else round(-100 / (k - 1))


def fmt(k):
    a = am(k)
    return "–" if a is None else (f"+{a}" if a > 0 else str(a))


def surname(s):
    return s.split()[-1].lower().replace("-", " ").split()[0]


def main(db, snaps, picks):
    con = sqlite3.connect(db)
    rows = con.execute("SELECT p1_id, start, o_k1, o_k2, o_at, c_k1, c_k2, c_at, ot_line, ot_over, ot_under,"
                       " ct_line, ct_over, ct_under FROM lines").fetchall()
    S = [json.loads(l) for l in open(snaps) if l.strip()]
    P = json.load(open(picks))["picks"]
    out = []
    for s in S:
        r = next((r for r in rows if r[1][:10] >= s["time"][:10] and r[0] in (s["p1_id"], s["p2_id"])), None)
        if not r:
            continue
        flip = r[0] != s["p1_id"]
        o = (r[3], r[2]) if flip else (r[2], r[3])
        c = (r[6], r[5]) if flip else (r[5], r[6])
        names = (s["p1"], s["p2"])
        mine = [p for p in P if all(surname(n) in p["match"].lower().replace("-", " ") for n in names)]
        for p in mine:
            bet, side = p["bet"], None
            if "Over" in bet or "Under" in bet:
                now = f"{r[11]} o{fmt(r[12])} u{fmt(r[13])}"
                opn = f"{r[8]} o{fmt(r[9])} u{fmt(r[10])}"
                ov_now = 1 / r[12] - 1 / r[13] if r[12] and r[13] else 0
                ov_open = 1 / r[9] - 1 / r[10] if r[9] and r[10] else 0
                moved = (r[11] or 0) - (r[8] or 0) + (ov_now - ov_open) * 2   # line up or over shorter = over steam
                if "Under" in bet:
                    moved = -moved
            else:
                side = 0 if surname(names[0]) in bet.lower().replace("-", " ") else 1
                now, opn = fmt(c[side]), fmt(o[side])
                moved = (1 / c[side] - 1 / o[side]) * 100 if c[side] and o[side] else 0
            if side is not None and c[side]:
                took = p["price"]
                k_took = 1 + (took / 100 if took > 0 else 100 / -took)
                vs = (1 / c[side] - 1 / k_took) * 100       # + = line shortened since we bet = steam with us
            else:
                vs = None
            tag = "WITH us" if moved > 0.5 else "AGAINST us" if moved < -0.5 else "flat"
            out.append((s["time"][11:16], p.get("who"), bet, p["price"], opn, now, tag,
                        None if vs is None else round(vs, 1), p.get("cancelled")))
    print(f"lines as of {rows and max(r[7] or "" for r in rows)}")
    for t, who, bet, took, opn, now, tag, vs, cx in sorted(out):
        extra = "" if vs is None else f" | since we bet {vs:+.1f} pts"
        print(f"{t}Z {who:6} {bet:32} took {took:+d}  open {opn:>14}  now {now:>14}  {tag}{extra}{'  (CANCELLED)' if cx else ''}")


if __name__ == "__main__" and sys.argv[1:2] != ["--board"]:
    main(*sys.argv[1:4])


def board(db, tennis_db, since, until, snaps=None):
    """Every match starting between since and until (UTC ISO): Pinnacle open vs now, ML and total.
    Steam in win-probability points (no-vig); totals as line change + over price change."""
    con = sqlite3.connect(db)
    t = sqlite3.connect(tennis_db)
    nm = dict(t.execute("SELECT player_id, name FROM players"))
    info = {r[0]: r[1:] for r in t.execute(
        "SELECT m.match_id, m.p1_id, m.p2_id, tr.name FROM matches m JOIN tournaments tr USING(tournament_key)")}
    snap = {}                                         # schedule-only matches (not yet in tennis.db): the picker's SNAP lines
    for l in (open(snaps) if snaps else []):
        if l.strip():
            j = json.loads(l)
            nm.setdefault(j["p1_id"], j["p1"]); nm.setdefault(j["p2_id"], j["p2"])
            snap[j["p1_id"]] = snap[j["p2_id"]] = (j["p1_id"], j["p2_id"], j["t"])
    rows = con.execute("SELECT match_id, p1_id, start, o_k1, o_k2, c_k1, c_k2, ot_line, ot_over, ot_under,"
                       " ct_line, ct_over, ct_under, o_at, c_at FROM lines WHERE start >= ? AND start < ? ORDER BY start",
                       (since, until)).fetchall()
    print(f"Pinnacle lines as of {max((r[14] or '' for r in rows), default='-')} UTC")
    for (mid, p1, start, ok1, ok2, ck1, ck2, otl, oto, otu, ctl, cto, ctu, oat, cat) in rows:
        a, b, tour = info.get(mid) or snap.get(p1) or (p1, None, "?")
        p2 = b if a == p1 else a
        n1, n2 = nm.get(p1, str(p1)), nm.get(p2, str(p2))
        def nv(k1, k2):
            return 100 * (1 / k1) / (1 / k1 + 1 / k2) if k1 and k2 else None
        po, pc = nv(ok1, ok2), nv(ck1, ck2)
        mv = pc - po if po is not None and pc is not None else 0
        who = n1 if mv > 0 else n2
        ml = f"{n1.split()[-1]} {fmt(ok1)}->{fmt(ck1)} / {n2.split()[-1]} {fmt(ok2)}->{fmt(ck2)}"
        mlflag = f"  ML STEAM {abs(mv):.1f} pts -> {who.split()[-1]}" if abs(mv) >= 2 else ""
        tot = "no total"
        tflag = ""
        if ctl:
            tot = f"total {otl} o{fmt(oto)}/u{fmt(otu)} -> {ctl} o{fmt(cto)}/u{fmt(ctu)}"
            if otl and oto and otu and cto and ctu:
                d = (ctl - otl) + 2 * ((1 / cto - 1 / ctu) - (1 / oto - 1 / otu))
                if abs(d) >= 0.4:
                    tflag = f"  TOTAL STEAM {'OVER' if d > 0 else 'UNDER'}"
        et_h = (int(start[11:13]) - 5) % 24
        print(f"{et_h % 12 or 12}:{start[14:16]}{'PM' if et_h >= 12 else 'AM'} ET  {tour[:22]:22}  {n1} v {n2}\n"
              f"      ML {ml}{mlflag}\n      {tot}{tflag}")


if __name__ == "__main__" and sys.argv[1:2] == ["--board"]:
    board(*sys.argv[2:7])   # --board PINSNAP_DB TENNIS_DB SINCE UNTIL [SNAPS_JSONL]
