"""Pinnacle opening and closing lines from OddsPapi: ITF, ATP Challenger, ATP Tour and WTA matches.

Runs inside the draws job when ODDSPAPI_KEY is set. For every finished ITF Men fixture that
matches one of our matches, the Pinnacle price history is fetched once (free on OddsPapi's
free plan, which only serves history for finished matches) and boiled down to:

  ml   moneyline           open / close price for our player 1 and player 2
  tot  total games         main line (prices closest to even) at open and at close, over / under
  hcp  game handicap       main line at open and at close, from our player 1's side

Prices are stored as decimal odds; the site shows them as American odds.
The fixture list (which uses the monthly request allowance) is refreshed at most every 3 hours.
"""
import json
import os
import sqlite3
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = "https://api.oddspapi.io/v4"
# Pinnacle under the name our OddsPapi plan has it: "pinnacle+30" (30-second delay, fine before a match).
# The answer keeps prices under the same name; a plan with the real-time feed would use "pinnacle".
BOOK = os.environ.get("ODDSPAPI_BOOK", "pinnacle+30")
ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "data" / "odds_state.json"
MARKETS = ROOT / "data" / "odds_markets.json"
FIXTURE_EVERY = timedelta(hours=3)
MAX_PER_RUN = int(os.environ.get("ODDSPAPI_HISTORY", "60"))  # historical odds are free (no quota); one call per 3 seconds
TRIES = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS match_odds (
  match_id    INTEGER PRIMARY KEY REFERENCES matches(match_id),
  fixture_id  TEXT,
  start_time  TEXT,
  swapped     INTEGER,        -- 1 = OddsPapi lists our player 2 first
  fx_status   INTEGER,        -- OddsPapi status: 2 = finished
  odds        TEXT,           -- JSON summary (see module doc), NULL until fetched
  tries       INTEGER DEFAULT 0,
  fetched_at  TEXT
);
"""


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return " ".join(s.lower().replace("-", " ").replace(",", " ").replace(".", " ").split())


def surname(n):
    return n.split()[-1] if n else ""


class Api:
    def __init__(self, key):
        self.key = key
        self.last = {}

    def get(self, path, gap=1.0, **params):
        wait = self.last.get(path, 0) + gap - time.time()
        if wait > 0:
            time.sleep(wait)
        params["apiKey"] = self.key
        url = f"{BASE}/{path}?" + urllib.parse.urlencode(params)
        for _ in range(4):
            self.last[path] = time.time()
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "tennis-site", "Accept-Encoding": "identity"})
                with urllib.request.urlopen(req, timeout=60) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")[:200]
                if e.code == 429:
                    try:
                        err = json.loads(body).get("error", {})
                    except ValueError:
                        err = {}
                    if err.get("code") == "REQUEST_LIMIT_EXCEEDED":     # the plan's allowance is used up: say so, don't retry
                        print(f"odds: OddsPapi request limit reached ({err.get('details', '')[:120]})", flush=True)
                        return None
                    ms = err.get("retryMs", 5000)
                    time.sleep(ms / 1000 + 0.5)
                    continue
                print(f"odds: HTTP {e.code} on /{path}: {body}")
                return None
            except (urllib.error.URLError, TimeoutError) as e:
                print(f"odds: network error on /{path}: {e}")
                time.sleep(3)
        return None


# ---------- turning a price history into open / close ----------

def _snaps(market, outcome):
    o = (market.get("outcomes") or {}).get(str(outcome)) or {}
    arr = (o.get("players") or {}).get("0") or []
    return sorted((s for s in arr if s.get("price")), key=lambda s: s["createdAt"])


def _price_at(snaps, t):
    """Latest snapshot at or before t, if it was active."""
    cur = None
    for s in snaps:
        if s["createdAt"] <= t:
            cur = s
        else:
            break
    return cur["price"] if cur and cur.get("active") else None


def _last_active_before(snaps, t):
    good = [s for s in snaps if s.get("active") and s["createdAt"] <= t]
    return good[-1] if good else None


def summarize(markets, mk, start):
    """markets: Pinnacle markets of one fixture. mk: marketId -> market info. start: ISO start time."""
    out = {}
    start = start or "9999"
    # moneyline: very first price posted, and the last active price before the start
    m = markets.get("121")
    if m:
        a, b = _snaps(m, 121), _snaps(m, 122)
        if a and b:
            ca, cb = _last_active_before(a, start), _last_active_before(b, start)
            out["ml"] = {"o": [a[0]["price"], b[0]["price"]],
                         "c": [ca["price"], cb["price"]] if ca and cb else None,
                         "ot": min(a[0]["createdAt"], b[0]["createdAt"]),
                         "ct": max(ca["createdAt"], cb["createdAt"]) if ca and cb else None}

    def family(kind):
        lines = []
        for mid, m in markets.items():
            info = mk.get(mid)
            if not info or info.get("marketType") != kind or info.get("period") != "result":
                continue
            if kind == "totals-games" and "Participant" in (info.get("marketName") or ""):
                continue
            o1, o2 = [str(x["outcomeId"]) for x in info.get("outcomes", [])][:2]
            s1, s2 = _snaps(m, o1), _snaps(m, o2)
            if s1 and s2:
                lines.append((info.get("handicap"), s1, s2))
        return lines

    def main_line(lines, t):
        best = None
        for line, s1, s2 in lines:
            p1, p2 = _price_at(s1, t), _price_at(s2, t)
            if p1 and p2:
                gap = abs(p1 - p2)
                if best is None or gap < best[0]:
                    best = (gap, line, p1, p2)
        return best

    for key, kind in (("tot", "totals-games"), ("hcp", "spreads-games")):
        lines = family(kind)
        if not lines:
            continue
        first = min(min(s1[0]["createdAt"], s2[0]["createdAt"]) for _, s1, s2 in lines)
        t_open = (datetime.fromisoformat(first.replace("Z", "+00:00")) + timedelta(seconds=60)) \
            .strftime("%Y-%m-%dT%H:%M:%S.000Z")
        last_active = [s["createdAt"] for _, s1, s2 in lines for s in s1 + s2 if s.get("active") and s["createdAt"] <= start]
        t_close = max(last_active) if last_active else None
        o = main_line(lines, t_open)
        c = main_line(lines, t_close) if t_close else None
        out[key] = {"o": [o[1], o[2], o[3]] if o else None,       # [line, side 1 price, side 2 price]
                    "c": [c[1], c[2], c[3]] if c else None}
    return out


def p1_now(con, match_id):
    """Player 1 of a match as our draw has it now (live database, then this and last season's Tennis API files)."""
    r = con.execute("SELECT p1_id FROM matches WHERE match_id=?", (match_id,)).fetchone()
    if r:
        return r[0]
    for f in recent_api_dbs():
        with sqlite3.connect(f"file:{f}?mode=ro", uri=True) as c:
            r = c.execute("SELECT p1_id FROM matches WHERE match_id=?", (match_id,)).fetchone()
        if r:
            return r[0]
    return None


def flip(o):
    """Turn a summary around so that 'side 1' is the other player (moneyline and handicap)."""
    o = json.loads(json.dumps(o))
    if "ml" in o:
        for k in ("o", "c"):
            if o["ml"].get(k):
                o["ml"][k] = o["ml"][k][::-1]
    if "hcp" in o:
        for k in ("o", "c"):
            if o["hcp"].get(k):
                line, p1, p2 = o["hcp"][k]
                o["hcp"][k] = [-line if line is not None else None, p2, p1]
    return o


# ---------- the run ----------

def load_state():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def run(con, key=None):
    key = (key or os.environ.get("ODDSPAPI_KEY") or "").strip()
    con.executescript(SCHEMA)
    for f in (STATE, MARKETS):          # the workflow commits these two files, so they must exist
        if not f.exists():
            f.write_text("{}")
    if not key:
        return 0
    api = Api(key)
    state = load_state()
    now = datetime.now(timezone.utc)

    # market reference (one request, kept on disk)
    try:
        mk = json.loads(MARKETS.read_text())
    except (OSError, ValueError):
        mk = {}
    if not mk:
        rows = api.get("markets", sportId=12) or []
        mk = {str(m["marketId"]): {k: m.get(k) for k in ("marketName", "marketType", "period", "handicap", "outcomes")}
              for m in rows if m.get("marketType") in ("moneyline", "totals-games", "spreads-games")}
        if mk:
            MARKETS.write_text(json.dumps(mk, separators=(",", ":")))

    # fixture list, at most every 3 hours
    last = state.get("last_fixtures")
    if not last or now - datetime.fromisoformat(last) >= FIXTURE_EVERY:
        fx = api.get("fixtures", sportId=12, **{"from": (now - timedelta(days=3)).strftime("%Y-%m-%d"),
                                                "to": (now + timedelta(days=1)).strftime("%Y-%m-%d")})
        if fx is not None:
            state["last_fixtures"] = now.isoformat()
            link_fixtures(con, [f for f in fx if wanted(f)], state)
        acct = api.get("account")
        if acct:   # only the counters, never the account details
            state["quota"] = {k: v for k, v in acct.items()
                              if isinstance(v, (int, float)) and any(w in k.lower() for w in ("request", "limit", "used", "remaining", "quota"))}

    # price histories for finished, linked matches not fetched yet
    todo = con.execute("""SELECT match_id, fixture_id, start_time, swapped FROM match_odds
                          WHERE odds IS NULL AND tries < ? AND fx_status = 2
                          ORDER BY start_time DESC LIMIT ?""", (TRIES, MAX_PER_RUN)).fetchall()
    done = sum(fetch_one(api, con, mk, row, now) for row in todo)
    con.commit()
    STATE.write_text(json.dumps(state, indent=1, sort_keys=True))
    n = con.execute("SELECT COUNT(*), SUM(odds IS NOT NULL AND odds != '{}') FROM match_odds").fetchone()
    print(f"odds: {n[0]} matches linked to OddsPapi, Pinnacle lines for {n[1] or 0} (+{done} this run); quota {state.get('quota')}")
    return done


def fetch_one(api, con, mk, row, now):
    """One finished match's Pinnacle price history -> its opening / closing summary in match_odds. 1 if found."""
    match_id, fid, start, swapped = row
    h = api.get("historical-odds", gap=3.2, fixtureId=fid, bookmakers=BOOK)
    books = (h or {}).get("bookmakers") or {}
    pin = (books.get(BOOK) or books.get("pinnacle") or {}).get("markets") or {}
    summary = summarize(pin, mk, start) if pin else {}
    if swapped:
        summary = flip(summary)
    if summary:
        summary["p1"] = p1_now(con, match_id)      # whose price is "side 1"; draws can reorder players later
    con.execute("UPDATE match_odds SET tries=tries+1, fetched_at=?, odds=? WHERE match_id=?",
                (now.isoformat(), json.dumps(summary, separators=(",", ":")) if summary or (h is not None and not pin and _final_try(con, match_id)) else None,
                 match_id))
    return 1 if summary else 0


def _final_try(con, match_id):
    r = con.execute("SELECT tries FROM match_odds WHERE match_id=?", (match_id,)).fetchone()
    return r and r[0] + 1 >= TRIES


def wanted(f):
    """Singles fixtures from the levels on the site (ITF, Challenger, ATP, WTA)."""
    cat = (f.get("categoryName") or "").lower()
    if "double" in (f.get("tournamentName") or "").lower():
        return False
    if cat == "united cup":                         # its own category; team-score fixtures ("Croatia v Kazakhstan") just don't link
        return True
    return cat in ("itf men", "itf women") or any(w in cat for w in ("challenger", "atp", "wta"))


def recent_api_dbs(now=None):
    """This season's and last season's Tennis API files (ATP, WTA and Challenger draws live there), and next
    season's, whose first events start in late December."""
    y = (now or datetime.now(timezone.utc)).year
    return [f for f in (ROOT / "data" / "history" / f"api-{x}.db" for x in (y + 1, y, y - 1)) if f.exists()]


def our_matches(con):
    """(match_id, name 1, name 2, tournament name) for the live database and the recent Tennis API files."""
    q = """SELECT m.match_id, p1.name, p2.name,
                  CASE WHEN t.city IS NOT NULL AND instr(lower(t.name), lower(t.city)) = 0 THEN t.name || ' ' || t.city
                       ELSE t.name END
           FROM {s}matches m
           JOIN {s}players p1 ON p1.player_id=m.p1_id JOIN {s}players p2 ON p2.player_id=m.p2_id
           JOIN {s}tournaments t ON t.tournament_key=m.tournament_key"""
    yield from con.execute(q.format(s="")).fetchall()
    con.commit()                                   # ATTACH is not allowed inside a transaction
    for i, f in enumerate(recent_api_dbs()):
        alias = f"odds_api{i}"
        con.execute(f"ATTACH DATABASE ? AS {alias}", (str(f),))
        try:
            yield from con.execute(q.format(s=alias + ".")).fetchall()
        finally:
            con.execute(f"DETACH DATABASE {alias}")


def city_key(s):
    return "".join(ch for ch in norm(s) if ch.isalpha())


def tokens(name):
    return {t for t in norm(name).split() if len(t) >= 3}


FX_PREFIXES = ("atp challenger ", "wta challenger ", "challenger ", "atp ", "wta ", "itf ")


def fx_city(fx_tname):
    """"ATP Challenger Nonthaburi 3, Thailand Men Singles" -> "nonthaburi";  "Monastir 2" -> "monastir"."""
    t = norm((fx_tname or "").split(",")[0])
    for p in FX_PREFIXES:
        if t.startswith(p):
            t = t[len(p):]
            break
    return city_key(t)


def same_city(our_tname, fx_tname):
    a = city_key(norm(our_tname).split(" ", 1)[-1])      # "M15 Monastir" / "CH75 Nonthaburi" -> city
    b = fx_city(fx_tname)
    if not (a and b):
        return False
    return a.startswith(b) or b.startswith(a) or (len(b) >= 4 and b in city_key(our_tname))   # "Shanghai Rolex Masters"


def first_last(n):
    """OddsPapi sometimes gives "Surname, First" ("Stoiana, Mary"): turn it into "First Surname"."""
    if n and n.count(",") == 1 and "/" not in n:
        last, first = n.split(",")
        return f"{first.strip()} {last.strip()}"
    return n


def link_fixtures(con, fixtures, state):
    """Match OddsPapi fixtures to our matches by the two player names.

    1. exact names, either order;  2. same surnames in the same city;
    3. in the same city, each player shares a name word with one of ours (handles "Barkat Ullah" / "Khan Barkat",
       "Sasikumar Mukund" / "Mukund Sasikumar", "Maximilian" / "Maximillian Figl"), only if exactly one match fits.
    """
    ours, by_sur, rows = {}, {}, []
    for mid, a, b, tname in list(our_matches(con)):
        na, nb = norm(a), norm(b)
        ours[(na, nb)] = (mid, 0)
        ours[(nb, na)] = (mid, 1)
        city = norm(tname).split(" ", 1)[-1]
        by_sur.setdefault((surname(na), surname(nb), city), []).append((mid, 0))
        by_sur.setdefault((surname(nb), surname(na), city), []).append((mid, 1))
        rows.append((mid, tokens(a), tokens(b), tname))
    linked, unlinked = 0, []
    for f in fixtures:
        if f.get("statusName") == "Cancelled":
            continue
        n1, n2 = first_last(f.get("participant1Name")), first_last(f.get("participant2Name"))
        a, b = norm(n1), norm(n2)
        hit = ours.get((a, b))
        if not hit:
            cand = by_sur.get((surname(a), surname(b), norm(f.get("tournamentName"))), [])
            hit = cand[0] if len(cand) == 1 else None
        if not hit:
            ta, tb = tokens(n1), tokens(n2)
            cand = []
            for mid, x, y, tname in rows:
                if not same_city(tname, f.get("tournamentName")):
                    continue
                if ta & x and tb & y:
                    cand.append((len(ta & x) + len(tb & y), mid, 0))
                elif ta & y and tb & x:
                    cand.append((len(ta & y) + len(tb & x), mid, 1))
            cand.sort(reverse=True)                     # most shared name words first; a tie is too risky
            hit = cand[0][1:] if cand and (len(cand) == 1 or cand[0][0] > cand[1][0]) else None
        if not hit:
            if f.get("statusId") == 2:
                unlinked.append(f"{f.get('tournamentName')}: {f.get('participant1Name')} v {f.get('participant2Name')}")
            continue
        mid, swapped = hit
        con.execute("""INSERT INTO match_odds (match_id, fixture_id, start_time, swapped, fx_status) VALUES (?,?,?,?,?)
                       ON CONFLICT(match_id) DO UPDATE SET fixture_id=excluded.fixture_id,
                       start_time=excluded.start_time, swapped=excluded.swapped, fx_status=excluded.fx_status""",
                    (mid, f["fixtureId"], (f.get("trueStartTime") or f.get("startTime") or "")[:19], swapped, f.get("statusId")))
        linked += 1
    state["last_link"] = {"fixtures": len(fixtures), "linked": linked, "finished_unlinked": len(unlinked),
                          "unlinked_sample": unlinked[:15]}
    print(f"odds: {linked} of {len(fixtures)} fixtures linked to our draws")


if __name__ == "__main__":
    c = sqlite3.connect(ROOT / "data" / "tennis.db")
    run(c)
