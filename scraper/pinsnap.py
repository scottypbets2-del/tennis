"""Opening and closing Pinnacle lines, captured from our own 30-minute price checks.

Every update already asks OddsPapi for Pinnacle's current moneyline and main total-games line of each
upcoming match (scraper/schedule.py, pinnacle_now). Here each match keeps the first price we saw (the
opening line) and the latest one before it started (the closing line). No extra requests.

Stored per season in data/history/pinsnap-<year>.db, table lines, prices in the order of p1_id (the match's
first player when first seen; combine.py turns them to the current order).
"""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

HIST = Path(__file__).resolve().parent.parent / "data" / "history"
SCHEMA = """CREATE TABLE IF NOT EXISTS lines (
  match_id INTEGER PRIMARY KEY, p1_id INTEGER, start TEXT,
  o_k1 REAL, o_k2 REAL, o_at TEXT, c_k1 REAL, c_k2 REAL, c_at TEXT,
  ot_line REAL, ot_over REAL, ot_under REAL, ot_at TEXT, ct_line REAL, ct_over REAL, ct_under REAL, ct_at TEXT,
  seen INTEGER DEFAULT 0) WITHOUT ROWID"""


def record(con, prices, now=None):
    """prices: pinnacle_now()'s {match id: {"ml": [k1, k2], "tot": [line, over, under], "start": ...}},
    in the order of the match's current p1 in `con`."""
    if not prices:
        return
    now = now or datetime.now(timezone.utc)
    at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    HIST.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(HIST / f"pinsnap-{now.year}.db")
    db.execute(SCHEMA)
    p1 = {mid: pid for mid, pid in con.execute(
        f"SELECT match_id, p1_id FROM matches WHERE match_id IN ({','.join('?' * len(prices))})", list(prices))}
    new = upd = 0
    for mid, o in prices.items():
        cur = p1.get(mid)
        row = db.execute("SELECT p1_id, o_k1, ot_line FROM lines WHERE match_id=?", (mid,)).fetchone()
        ml, tot = o.get("ml"), o.get("tot")
        if row and row[0] is not None and cur is not None and row[0] != cur:     # players swapped since: keep the stored order
            ml = [ml[1], ml[0]] if ml else None
            tot = tot                                                           # a total has no sides to turn
        if not row:
            db.execute("INSERT INTO lines (match_id, p1_id, start, seen) VALUES (?,?,?,0)", (mid, cur, o.get("start")))
            new += 1
        else:
            upd += 1
        if ml:
            db.execute("UPDATE lines SET o_k1=COALESCE(o_k1, ?), o_k2=COALESCE(o_k2, ?), o_at=COALESCE(o_at, ?), c_k1=?, c_k2=?, c_at=? WHERE match_id=?",
                       (ml[0], ml[1], at, ml[0], ml[1], at, mid))
        if tot:
            db.execute("""UPDATE lines SET ot_line=COALESCE(ot_line, ?), ot_over=COALESCE(ot_over, ?), ot_under=COALESCE(ot_under, ?),
                          ot_at=COALESCE(ot_at, ?), ct_line=?, ct_over=?, ct_under=?, ct_at=? WHERE match_id=?""",
                       (tot[0], tot[1], tot[2], at, tot[0], tot[1], tot[2], at, mid))
        db.execute("UPDATE lines SET seen=seen+1, start=COALESCE(?, start) WHERE match_id=?", (o.get("start"), mid))
    db.commit()
    db.close()
    print(f"pinsnap: {new} new matches with an opening line, {upd} closing lines updated", flush=True)


def fill(con, files):
    """Puts the captured lines into match_odds, turned to each match's current player order:
    over Tennis API rows (they have no opening line and only Marathonbet's total), and filling what an
    OddsPapi row lacks."""
    import json
    from .odds import flip
    p1 = dict(con.execute("SELECT match_id, p1_id FROM matches"))
    try:
        moved = dict(con.execute("SELECT old, new FROM temp.merge_map"))
    except sqlite3.OperationalError:
        moved = {}
    have = dict(con.execute("SELECT match_id, odds FROM match_odds WHERE odds IS NOT NULL"))
    put = 0
    for f in files:
        if not f.name.startswith("pinsnap-"):
            continue
        db = sqlite3.connect(f)
        for (mid, was, start, ok1, ok2, oat, ck1, ck2, cat, otl, oto, otu, otat, ctl, cto, ctu, ctat, _) in db.execute("SELECT * FROM lines"):
            if mid not in p1:
                continue
            d = {"src": "pin"}
            if ck1 and ck2:
                d["ml"] = {"o": [ok1, ok2] if ok1 and ok2 else None, "c": [ck1, ck2], "ot": oat, "ct": cat}
            if ctl is not None:
                d["tot"] = {"o": [otl, oto, otu] if otl is not None else None, "c": [ctl, cto, ctu]}
            if len(d) == 1:
                continue
            if was is not None and p1[mid] is not None and moved.get(was, was) != p1[mid]:
                d = flip(d)
            d["p1"] = p1[mid]
            old = json.loads(have[mid]) if mid in have else None
            if old and old.get("src") != "ms":               # an OddsPapi historical row: keep it, fill gaps
                for k in ("ml", "tot"):
                    if not old.get(k) and d.get(k):
                        old[k] = d[k]
                d = old
            elif old and not d.get("tot") and old.get("tot"):
                d["tot"] = old["tot"]                         # keep Marathonbet's total when we have none
            con.execute("INSERT INTO match_odds (match_id, odds) VALUES (?, ?) ON CONFLICT(match_id) DO UPDATE SET odds=excluded.odds",
                        (mid, json.dumps(d, separators=(",", ":"))))
            put += 1
        db.close()
    con.commit()
    print(f"combined: {put} matches with opening/closing lines from our own Pinnacle checks", flush=True)
