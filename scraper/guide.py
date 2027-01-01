"""Daily break / hold guide (PDF): every ATP, WTA and Challenger match in the next day, with each player's
hold and break rates on the match's surface (last 12 months), how they hold after missing break points
(MBC-H) and break after saving them (SBP-B), the better player marked, and a "bet to hold" list of strong
servers facing weak returners.

    python -m scraper.guide --out docs/guide/            (needs RAPIDAPI_KEY; ODDSPAPI_KEY for Pinnacle lines)

Hold / break per match come from the match statistics, else the point-by-point games, else break points
converted + the score (each player serving half the non-tiebreak games)."""
import argparse
import html
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEVELS = ("C-", "A-", "T-")                       # Challenger, ATP, WTA
MIN_GAMES = 30                                    # service / return games needed before a rate is shown
EDGE_MIN = 0.12                                   # "bet to hold": 12+ points above a normal server-returner match
MBC_MIN_N, MBC_DROP = 50, 0.05                    # "break watch": 50+ cases, holds 5+ points less after missing

SURF = {"Hard": "Hard", "Indoor Hard": "Hard", "Carpet": "Hard", "Clay": "Clay", "Indoor Clay": "Clay", "Grass": "Grass"}
ET = timezone(timedelta(hours=-5))


def women(key):
    return key.startswith(("T-", "W-"))


def surface_of(con):
    out = {}
    for k, s, io in con.execute("SELECT tournament_key, surface, indoor_outdoor FROM tournaments"):
        out[k] = SURF.get(f"Indoor {s}" if (io or "").lower().startswith("indoor") and s in ("Hard", "Clay") else s)
    return out


def sets_of(score):
    out = []
    for a, b, tb in re.findall(r"\[?(\d+)-(\d+)(\(\d+\))?\]?", re.sub(r"\s*(RET|W/?O|DEF).*", "", score or "")):
        a, b = int(a), int(b)
        out.append((a, b, "mtb" if max(a, b) >= 10 else "tb" if tb or {a, b} == {7, 6} else ""))
    return out


def player_stats(con, pids, today):
    """{pid: {"hb": {surface: [held, sv, broke, rt]}, "mbc": [held, n], "hold_all": [held, sv], "sbp": [broke, n],
    "brk_all": [broke, rt]}} - hold/break on each surface over the last 12 months; MBC/SBP over the whole career."""
    pids = set(pids)
    if not pids:
        return {}
    q = ",".join(str(int(p)) for p in pids)
    since = (today - timedelta(days=365)).isoformat()
    surf = surface_of(con)
    day = {}
    info = {}
    for mid, k, d, p1, p2, score, note in con.execute(
            f"""SELECT m.match_id, m.tournament_key, COALESCE(l.match_date, t.start_date), m.p1_id, m.p2_id, m.score, m.result_note
                FROM matches m JOIN tournaments t USING(tournament_key) LEFT JOIN match_links l USING(match_id)
                WHERE m.winner_id IS NOT NULL AND (m.p1_id IN ({q}) OR m.p2_id IN ({q}))"""):
        day[mid] = d or ""
        info[mid] = (k, p1, p2, score, note)
    S = defaultdict(lambda: {"hb": defaultdict(lambda: [0.0, 0.0, 0.0, 0.0]), "mbc": [0, 0], "hold_all": [0, 0],
                             "sbp": [0, 0], "brk_all": [0, 0]})
    # point-by-point games: recent surface rates + career baselines
    pbp = defaultdict(lambda: [0, 0, 0, 0])      # (mid, pid) -> [held, sv, broke, rt]
    for mid, sv, rt, won in con.execute(
            f"""SELECT match_id, server_id, returner_id, server_won FROM games
                WHERE COALESCE(tiebreak, 0)=0 AND server_won IS NOT NULL AND (server_id IN ({q}) OR returner_id IN ({q}))"""):
        if sv in pids:
            x = pbp[(mid, sv)]; x[0] += won; x[1] += 1
            S[sv]["hold_all"][0] += won; S[sv]["hold_all"][1] += 1
        if rt in pids:
            x = pbp[(mid, rt)]; x[2] += 1 - won; x[3] += 1
            S[rt]["brk_all"][0] += 1 - won; S[rt]["brk_all"][1] += 1
    st = defaultdict(dict)
    for mid, pid, stat, v in con.execute(
            f"""SELECT match_id, player_id, stat, value FROM match_stats WHERE set_number=0 AND player_id IN
                (SELECT p1_id FROM matches WHERE p1_id IN ({q}) OR p2_id IN ({q}) UNION SELECT p2_id FROM matches WHERE p1_id IN ({q}) OR p2_id IN ({q}))
                AND stat IN ('Serve Games Won','Serve Games Played','Return Games Won','Return Games Played','Break Points Conversions')"""):
        if mid in info:
            st[(mid, pid)][stat] = v
    for mid, (k, p1, p2, score, note) in info.items():
        if day[mid] < since or note in ("WO", "W/O"):
            continue
        s = surf.get(k)
        if not s:
            continue
        for me, opp in ((p1, p2), (p2, p1)):
            if me not in pids:
                continue
            a = st.get((mid, me), {})
            if a.get("Serve Games Played") and a.get("Return Games Played"):
                hb = [a.get("Serve Games Won") or 0, a["Serve Games Played"], a.get("Return Games Won") or 0, a["Return Games Played"]]
            elif (mid, me) in pbp:
                hb = pbp[(mid, me)]
            else:
                mc, tc = a.get("Break Points Conversions"), st.get((mid, opp), {}).get("Break Points Conversions")
                n = sum(x + y - (1 if kd == "tb" else 0) for x, y, kd in sets_of(score) if kd != "mtb")
                if mc is None or tc is None or not n:
                    continue
                hb = [n / 2 - tc, n / 2, mc, n / 2]
            x = S[me]["hb"][s]
            for i in range(4):
                x[i] += hb[i]
    for pid, held, in con.execute(f"SELECT player_id, next_held FROM bp_followups WHERE next_held IS NOT NULL AND player_id IN ({q})"):
        S[pid]["mbc"][0] += held; S[pid]["mbc"][1] += 1
    for pid, broke, in con.execute(f"SELECT player_id, next_broke FROM bp_saved_followups WHERE next_broke IS NOT NULL AND player_id IN ({q})"):
        S[pid]["sbp"][0] += broke; S[pid]["sbp"][1] += 1
    return S


def tour_hold(con, today):
    """Average hold on each surface over the last 12 months, women / men: {(women?, surface): rate}."""
    since = (today - timedelta(days=365)).isoformat()
    surf = surface_of(con)
    tot = defaultdict(lambda: [0, 0])
    for k, won, n in con.execute(
            """SELECT m.tournament_key, SUM(g.server_won), COUNT(*) FROM games g JOIN matches m USING(match_id)
               JOIN tournaments t USING(tournament_key)
               WHERE COALESCE(g.tiebreak,0)=0 AND g.server_won IS NOT NULL AND t.start_date >= ?
                 AND substr(m.tournament_key,1,2) IN ('C-','A-','T-') GROUP BY m.tournament_key""", (since,)):
        s = surf.get(k)
        if s:
            x = tot[(women(k), s)]; x[0] += won; x[1] += n
    return {k: v[0] / v[1] for k, v in tot.items() if v[1] > 500}


def rate(p):
    return p[0] / p[1] if p and p[1] >= MIN_GAMES else None


def fmt_pct(x):
    return "–" if x is None else f"{100 * x:.0f}%"


def build(con, matches, today, title):
    """matches: [{"key", "t", "rd", "time", "surf", "p1": {"id","name"}, "p2": {...}, "ml", "tot", "fav"}] -> HTML."""
    pids = [m[s]["id"] for m in matches for s in ("p1", "p2") if m[s].get("id")]
    S = player_stats(con, pids, today)
    AVG = tour_hold(con, today)
    hold_bets, watch = [], []
    rows_by_t = defaultdict(list)
    for m in matches:
        s = m.get("surf") or "Hard"
        base = AVG.get((women(m["key"]), s), 0.61 if women(m["key"]) else 0.76)
        side = {}
        for me, opp in (("p1", "p2"), ("p2", "p1")):
            a, b = S.get(m[me].get("id")), S.get(m[opp].get("id"))
            hb = a["hb"].get(s) if a else None
            side[me] = {
                "hold": rate([hb[0], hb[1]]) if hb else None, "hold_n": int(hb[1]) if hb else 0,
                "brk": rate([hb[2], hb[3]]) if hb else None, "brk_n": int(hb[3]) if hb else 0,
                "mbc": rate(a["mbc"]) if a and a["mbc"][1] >= 20 else None, "mbc_n": a["mbc"][1] if a else 0,
                "hold_all": rate(a["hold_all"]) if a else None,
                "sbp": rate(a["sbp"]) if a and a["sbp"][1] >= 20 else None, "sbp_n": a["sbp"][1] if a else 0,
                "brk_all": rate(a["brk_all"]) if a else None,
            }
        for me, opp in (("p1", "p2"), ("p2", "p1")):
            h, r = side[me]["hold"], side[opp]["brk"]
            if h is not None and r is not None:
                edge = (h - base) + ((1 - base) - r)
                side[me]["edge"] = edge
                if edge >= EDGE_MIN:
                    hold_bets.append((edge, m, me, opp, h, r, side[me]["hold_n"], side[opp]["brk_n"], base))
            x = side[me]
            if x["mbc"] is not None and x["hold_all"] is not None and x["mbc_n"] >= MBC_MIN_N and x["hold_all"] - x["mbc"] >= MBC_DROP:
                watch.append((x["hold_all"] - x["mbc"], m, me, opp, x["mbc"], x["hold_all"], x["mbc_n"]))
        rows_by_t[(m.get("t") or "?", m["key"])].append((m, side))
    hold_bets.sort(key=lambda r: -r[0])
    watch.sort(key=lambda r: -r[0])

    e = html.escape
    def when(m):
        if not m.get("time"):
            return "TBA"
        t = datetime.fromisoformat(m["time"].replace("Z", "+00:00")).astimezone(ET)
        return t.strftime("%a %-I:%M %p")
    def am(k):
        if not k:
            return ""
        return f"+{round((k - 1) * 100)}" if k >= 2 else str(round(-100 / (k - 1)))
    def better(a, b, key, low=False):
        x, y = a.get(key), b.get(key)
        if x is None or y is None or abs(x - y) < 0.02:
            return "", ""
        return ("hi", "") if (x > y) != low else ("", "hi")

    out = [f"""<!doctype html><html><head><meta charset="utf-8"><title>{e(title)}</title><style>
    @page {{ size: A4 landscape; margin: 10mm; }}
    body {{ font-family: -apple-system, "Segoe UI", Roboto, Arial, sans-serif; font-size: 9.5pt; color: #1b1f24; }}
    h1 {{ font-size: 17pt; margin: 0 0 2px; }} h2 {{ font-size: 12pt; margin: 14px 0 4px; border-bottom: 2px solid #1b1f24; padding-bottom: 2px; }}
    .sub {{ color: #555; margin-bottom: 8px; }}
    table {{ border-collapse: collapse; width: 100%; margin-bottom: 6px; page-break-inside: auto; }}
    tr {{ page-break-inside: avoid; }}
    th {{ text-align: left; font-size: 8pt; color: #555; font-weight: 600; border-bottom: 1px solid #bbb; padding: 3px 5px; }}
    td {{ padding: 3px 5px; border-bottom: 1px solid #e3e3e3; vertical-align: top; }}
    td.n {{ text-align: right; white-space: nowrap; }} th.n {{ text-align: right; }}
    .hi {{ background: #d9f2dc; font-weight: 700; }}
    .fav {{ font-weight: 700; }} .fav::after {{ content: " ★"; color: #c58a00; }}
    small {{ color: #777; font-size: 7.5pt; }}
    .tour {{ font-size: 11pt; font-weight: 700; margin: 12px 0 3px; page-break-after: avoid; break-after: avoid; }}
    thead {{ display: table-header-group; }} tbody.m {{ break-inside: avoid; page-break-inside: avoid; }} .blk table {{ break-before: avoid; }}
    .pair td {{ border-bottom: none; }} .pair2 td {{ border-bottom: 1px solid #bbb; }}
    .bet td {{ font-size: 10pt; }} .edge {{ font-weight: 700; color: #0a6b1f; }}
    .drop {{ color: #a1260d; font-weight: 700; }}
    .note {{ color: #666; font-size: 8pt; margin-top: 10px; }}
    </style></head><body>
    <h1>{e(title)}</h1>
    <div class="sub">ATP, WTA and Challenger matches · times ET · Pinnacle lines when they were read · ★ better player (Pinnacle favourite, else Elo)
    · green = the better number in each pair · hold / break on the match's surface over the last 12 months</div>"""]

    out.append("<h2>Bet to hold: strong servers against weak returners</h2>")
    if hold_bets:
        out.append('<table class="bet"><tr><th>Time</th><th>Event</th><th>Server</th><th class="n">Holds</th><th>vs returner</th>'
                   '<th class="n">Breaks</th><th class="n">Edge</th></tr>')
        for edge, m, me, opp, h, r, hn, rn, base in hold_bets[:25]:
            out.append(f'<tr><td>{when(m)}</td><td>{e(m.get("t") or "")}</td><td><b>{e(m[me]["name"])}</b></td>'
                       f'<td class="n">{fmt_pct(h)} <small>({hn})</small></td><td>{e(m[opp]["name"])}</td>'
                       f'<td class="n">{fmt_pct(r)} <small>({rn})</small></td><td class="n edge">+{100 * edge:.0f}</td></tr>')
        out.append("</table><div class='note'>Edge: how far the server's hold is above a normal hold on this surface, plus how far "
                   "the returner's break rate is below normal, in percentage points. Normal hold this surface, last 12 months: "
                   + ", ".join(f"{'women' if w else 'men'} {s.lower()} {100 * v:.0f}%" for (w, s), v in sorted(AVG.items())) + ".</div>")
    else:
        out.append("<p>No match reaches the +12 edge today.</p>")

    out.append("<h2>Break watch: players who hold less after missing break points</h2>")
    if watch:
        out.append('<table><tr><th>Time</th><th>Event</th><th>Player</th><th class="n">Holds after missing BPs</th>'
                   '<th class="n">Normal hold</th><th class="n">Drop</th><th>If they miss break points, consider</th></tr>')
        for drop, m, me, opp, mb, ha, n in watch[:20]:
            out.append(f'<tr><td>{when(m)}</td><td>{e(m.get("t") or "")}</td><td><b>{e(m[me]["name"])}</b></td>'
                       f'<td class="n">{fmt_pct(mb)} <small>({n})</small></td><td class="n">{fmt_pct(ha)}</td>'
                       f'<td class="n drop">−{100 * drop:.0f}</td><td>{e(m[opp]["name"])} to break in the next game</td></tr>')
        out.append("</table>")
    else:
        out.append("<p>Nobody with enough history drops 5+ points today.</p>")

    out.append("<h2>All matches</h2>")
    for (tname, key), lst in sorted(rows_by_t.items(), key=lambda kv: min((m.get("time") or "9") for m, _ in kv[1])):
        lst.sort(key=lambda ms: ms[0].get("time") or "9")
        s = lst[0][0].get("surf") or ""
        lvl = {"A-": "ATP", "T-": "WTA", "C-": "Challenger"}.get(key[:2], "")
        name = tname if lvl == "Challenger" or lvl in tname else f"{tname} · {lvl}"
        out.append(f'<div class="blk"><div class="tour">{e(name)} <small>{e(s)}</small></div><table>'
                   '<thead><tr><th>Time</th><th>Round</th><th>Player</th><th class="n">ML</th><th class="n">Hold%</th><th class="n">Break%</th>'
                   '<th class="n">Hold edge</th><th class="n">MBC-H <small>(normal)</small></th><th class="n">SBP-B <small>(normal)</small></th><th class="n">Total</th></tr></thead>')
        for m, side in lst:
            a, b = side["p1"], side["p2"]
            hc = better(a, b, "hold"); bc = better(a, b, "brk"); ec = better(a, b, "edge")
            mc = better({"x": (a["mbc"] - a["hold_all"]) if a["mbc"] is not None and a["hold_all"] is not None else None},
                        {"x": (b["mbc"] - b["hold_all"]) if b["mbc"] is not None and b["hold_all"] is not None else None}, "x")
            sc = better(a, b, "sbp")
            ml = m.get("ml") or [None, None]
            tot = m.get("tot")
            tot_s = f"{tot[0]:g} <small>o{am(tot[1])} u{am(tot[2])}</small>" if tot else ""
            out.append('<tbody class="m">')
            for i, (pk, x) in enumerate((("p1", a), ("p2", b))):
                fav = ' class="fav"' if m.get("fav") == pk else ""
                cell = lambda v, n, cls: f'<td class="n {cls[i]}">{fmt_pct(v)}' + (f" <small>({n})</small>" if v is not None else "") + "</td>"
                mb = "–" if x["mbc"] is None else f'{fmt_pct(x["mbc"])} <small>({fmt_pct(x["hold_all"])}, {x["mbc_n"]})</small>'
                sb = "–" if x["sbp"] is None else f'{fmt_pct(x["sbp"])} <small>({fmt_pct(x["brk_all"])}, {x["sbp_n"]})</small>'
                ed = "–" if x.get("edge") is None else (f'{100 * x["edge"]:+.0f}' if round(100 * x["edge"]) else "0")
                out.append(f'<tr class="{"pair" if i == 0 else "pair2"}"><td>{when(m) if i == 0 else ""}</td><td>{e(m.get("rd") or "") if i == 0 else ""}</td>'
                           f'<td{fav}>{e(m[pk]["name"])}</td><td class="n">{am(ml[i]) if ml and ml[i] else ""}</td>'
                           + cell(x["hold"], x["hold_n"], hc) + cell(x["brk"], x["brk_n"], bc)
                           + f'<td class="n {ec[i]}">{ed}</td><td class="n {mc[i]}">{mb}</td><td class="n {sc[i]}">{sb}</td>'
                           f'<td class="n">{tot_s if i == 0 else ""}</td></tr>')
            out.append("</tbody>")
        out.append("</table></div>")
    out.append("""<div class="note">Hold% / Break%: service games held and return games won on this surface, last 12 months (games in brackets).
    Hold edge: the player's hold above normal plus the opponent's break rate below normal. MBC-H: held the next service game after
    missing break points, career (normal hold, cases). SBP-B: broke in the next game after saving break points, career (normal break
    rate, cases). Rates need 30+ games; MBC-H / SBP-B 20+ cases.</div></body></html>""")
    return "\n".join(out)


def to_pdf(html_text, pdf):
    pdf = Path(pdf)
    pdf.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / "guide.html"
        src.write_text(html_text, encoding="utf-8")
        chrome = next((c for c in ("google-chrome", "chromium", "chromium-browser") if subprocess.run(["which", c], capture_output=True).returncode == 0), None)
        if not chrome:
            raise SystemExit("no Chrome to print the PDF")
        subprocess.run([chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--no-pdf-header-footer",
                        f"--print-to-pdf={pdf}", src.as_uri()], check=True, capture_output=True, timeout=180)
    return pdf


def schedule_matches(con, today):
    """Tomorrow's and today's not-yet-played Challenger / ATP / WTA matches from the schedule feed, with Pinnacle lines."""
    from . import elo, schedule
    from .tennisapi import Api
    fx = schedule.fetch(Api(os.environ["RAPIDAPI_KEY"].strip()), [(today + timedelta(days=n)).isoformat() for n in (0, 1)])
    try:
        prices = schedule.pinnacle_now(con, today)
    except Exception as ex:
        print("guide: no Pinnacle prices:", ex)
        prices = {}
    doc = schedule.build(con, fx, today, prices)
    tours = {t["key"]: t for t in doc["tournaments"]}
    surf = surface_of(con)
    E, H, PRED = elo.run(con)
    now = datetime.now(timezone.utc)
    end = now + timedelta(hours=30)
    out = []
    for m in doc["matches"]:
        if not m["key"].startswith(LEVELS) or m.get("winner") or not (m["p1"].get("id") and m["p2"].get("id")):
            continue
        t = m.get("time")
        if t and not (now - timedelta(hours=1) <= datetime.fromisoformat(t.replace("Z", "+00:00")) <= end):
            continue
        ml = m.get("ml")
        if ml and all(ml):
            fav = "p1" if ml[0] < ml[1] else "p2"
        else:
            r1, r2 = E.get(m["p1"]["id"]), E.get(m["p2"]["id"])
            p = elo.match_chance(r1, r2, surf.get(m["key"])) if r1 and r2 else None
            fav = None if p is None else ("p1" if p >= 0.5 else "p2")
        out.append({**m, "t": (tours.get(m["key"]) or {}).get("t"), "surf": surf.get(m["key"]), "fav": fav})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "docs" / "guide"))
    a = ap.parse_args()
    from . import combine
    con = combine.build()
    now = datetime.now(ET)
    today = datetime.now(timezone.utc).date()
    ms = schedule_matches(con, today)
    title = f"Break & hold guide · {now.strftime('%A %B %-d, %Y')}"
    out = Path(a.out)
    pdf = to_pdf(build(con, ms, today, title), out / f"guide-{now.date().isoformat()}.pdf")
    (out / "latest.pdf").write_bytes(pdf.read_bytes())
    keep = sorted(out.glob("guide-*.pdf"))[:-14]           # two weeks of guides
    for f in keep:
        f.unlink()
    print(f"guide: {len(ms)} matches -> {pdf}")


if __name__ == "__main__":
    main()
