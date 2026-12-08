"""Match statistics from the ITF's live-scoring service (the data behind the
World Tennis Tour Live Centre and the match pages on world.tennis).

Only matches the tournament scored point by point have stats; for the rest the
service returns an empty list, and we record that we checked.
"""
import random
import time
import unicodedata
from datetime import date, timedelta

API = "https://api.itf-production.sports-data.stadion.io/"
MATCH_PAGE = "https://www.world.tennis/en/match/?matchId="
MAX_TRIES = 3                 # re-check an empty match a few times: stats can arrive late
DONE = {"complete", "walkover", "retired", "defaulted", "abandoned"}

STATS_SCHEMA = """
CREATE TABLE IF NOT EXISTS match_stats (
  match_id     INTEGER REFERENCES matches(match_id),
  set_number   INTEGER,          -- 0 = whole match
  player_id    INTEGER REFERENCES players(player_id),
  stat         TEXT,             -- e.g. 'Aces', 'First Serve Percentage'
  value        REAL,
  value_display TEXT,
  PRIMARY KEY (match_id, set_number, player_id, stat)
);
CREATE TABLE IF NOT EXISTS match_links (
  match_id     INTEGER PRIMARY KEY REFERENCES matches(match_id),
  live_id      TEXT,             -- id in the live-scoring service
  match_date   TEXT,
  live_status  TEXT,
  stats_tries  INTEGER DEFAULT 0,
  has_stats    INTEGER DEFAULT 0,
  checked_at   TEXT
);
"""


def migrate(con):
    con.executescript(STATS_SCHEMA)


def norm(name):
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    return " ".join(s.lower().replace("-", " ").split())


def parse_tennis_id(tid):
    """'M-ITF-PAK-2026-004-S-Q-2-32-001-<guid>' -> ('M-ITF-PAK-2026-004', 'Q', 2, 1)"""
    p = (tid or "").split("-")
    if len(p) < 10 or p[5] != "S" or p[6] not in ("Q", "M"):
        return None
    try:
        return "-".join(p[:5]), p[6], int(p[7]), int(p[9])
    except ValueError:
        return None


def value_of(display):
    try:
        return float(str(display).rstrip("%"))
    except (TypeError, ValueError):
        return None


class Unreachable(Exception):
    pass


class Live:
    """Calls the live-scoring service from inside an open world.tennis page, the way the
    ITF's own widgets do (the service turns away requests that don't come from a page)."""

    def __init__(self, page):
        self.page = page

    def direct(self, path):
        """Plain request (no page), used when the in-page call fails: logs what the service says."""
        r = self.page.context.request.get(API + path, timeout=60000, headers={
            "Origin": "https://www.world.tennis", "Referer": "https://www.world.tennis/",
            "Accept": "application/json, text/plain, */*"})
        if r.status == 403:                    # the service blocks cloud/data-centre networks
            raise Unreachable("live-scoring service blocks this network (HTTP 403)")
        if not r.ok:
            print(f"  live-scoring direct request: HTTP {r.status} {r.text()[:200]!r}", flush=True)
            return None
        return r.json()

    def get(self, path, slim_list=False):
        for attempt in range(3):
            try:
                status, body = self._in_page(path, slim_list)
            except Unreachable:
                raise
            except Exception as e:
                print(f"  in-page call failed ({e}); trying a direct request", flush=True)
                j = self.direct(path)
                if j is not None:
                    return slim(j) if slim_list else j
                status, body = 0, None
            if status == 200:
                return body
            print(f"  live-scoring service answered {status} on {path}; retrying", flush=True)
            time.sleep(5 * (attempt + 1))
        raise RuntimeError(f"live-scoring service failed on {path}")

    def _in_page(self, path, slim_list):
            return self.page.evaluate(
                """async ([url, slim]) => {
                     const r = await fetch(url, {headers: {'Accept': 'application/json'}});
                     if (!r.ok) return [r.status, null];
                     const j = await r.json();
                     if (!slim) return [200, j];
                     // keep only what we need from the (large) daily match list
                     const out = [];
                     for (const t of Object.values(j.data || {}))
                       for (const ms of Object.values(t.courts || {}))
                         for (const m of ms)
                           if ((m.tennisId || '').startsWith('M-ITF'))
                             out.push({id: m.id, tennisId: m.tennisId, dateStartLocal: m.dateStartLocal,
                                       status: (m.matchStatus || {}).name || ''});
                     return [200, out];
                   }""",
                [API + path, slim_list])


def slim(j):
    out = []
    for t in (j.get("data") or {}).values():
        for ms in (t.get("courts") or {}).values():
            for m in ms:
                if (m.get("tennisId") or "").startswith("M-ITF"):
                    out.append({"id": m["id"], "tennisId": m["tennisId"], "dateStartLocal": m.get("dateStartLocal"),
                                "status": (m.get("matchStatus") or {}).get("name") or ""})
    return out


def link_matches(con, live, days, tournament_keys, now):
    """Find our matches in the live-scoring service's daily lists and remember their ids."""
    found = 0
    for day in days:
        for m in live.get(f"custom/wttCompleteMatchList/{day.isoformat()}", slim_list=True) or []:
            key = parse_tennis_id(m.get("tennisId"))
            if not key or key[0] not in tournament_keys:
                continue
            row = con.execute(
                "SELECT match_id FROM matches WHERE tournament_key=? AND draw=? AND round=? AND draw_position=?",
                key).fetchone()
            if not row:
                continue
            status = (m.get("status") or "").lower()
            con.execute(
                """INSERT INTO match_links (match_id, live_id, match_date, live_status, checked_at)
                   VALUES (?,?,?,?,?)
                   ON CONFLICT(match_id) DO UPDATE SET live_id=excluded.live_id,
                     match_date=excluded.match_date, live_status=excluded.live_status""",
                (row[0], m["id"], m.get("dateStartLocal") or day.isoformat(), status, None))
            found += 1
        time.sleep(random.uniform(1.0, 2.0))
    return found


def collect_stats(con, live, now, limit=150):
    """Fetch stats for finished, linked matches we haven't got stats for yet."""
    todo = con.execute(
        """SELECT l.match_id, l.live_id, m.p1_id, m.p2_id FROM match_links l JOIN matches m USING(match_id)
           WHERE l.has_stats = 0 AND l.stats_tries < ? AND l.live_status IN ('complete','retired','defaulted','abandoned')
           ORDER BY l.match_date DESC LIMIT ?""", (MAX_TRIES, limit)).fetchall()
    got = 0
    for match_id, live_id, p1, p2 in todo:
        rows = live.get(f"custom/widgetMatchStats/{live_id}").get("data") or []
        names = {pid: norm(r[0]) for pid, r in ((p, con.execute("SELECT name FROM players WHERE player_id=?", (p,)).fetchone()) for p in (p1, p2)) if r}
        stored = 0
        for r in rows:
            side = r.get("side") or {}
            sp = (side.get("sidePlayer") or [{}])[0].get("player") or {}
            who = norm(sp.get("_name"))
            pid = next((p for p, n in names.items() if n == who), None)
            if pid is None:                      # fall back to side order: 1 = top of the draw line
                pid = p1 if side.get("sideOrder") == 1 else p2 if side.get("sideOrder") == 2 else None
            stat = (r.get("statType") or {}).get("_name") or (r.get("statType") or {}).get("name")
            if pid is None or not stat:
                continue
            disp = r.get("valueDisplay") if r.get("valueDisplay") is not None else r.get("value")
            con.execute(
                """INSERT INTO match_stats VALUES (?,?,?,?,?,?)
                   ON CONFLICT(match_id, set_number, player_id, stat) DO UPDATE SET value=excluded.value, value_display=excluded.value_display""",
                (match_id, r.get("setNumber") or 0, pid, stat.strip(), value_of(disp), str(disp)))
            stored += 1
        con.execute("UPDATE match_links SET stats_tries = stats_tries + 1, has_stats = ?, checked_at = ? WHERE match_id = ?",
                    (1 if stored else 0, now, match_id))
        got += 1 if stored else 0
        time.sleep(random.uniform(0.4, 0.9))
    con.commit()
    return len(todo), got


def run(con, page, tournament_keys, today, now, back_days=2):
    migrate(con)
    live = Live(page)
    days = [today + timedelta(days=d) for d in range(-back_days, 2)]
    linked = link_matches(con, live, days, set(tournament_keys), now)
    con.commit()
    checked, with_stats = collect_stats(con, live, now)
    print(f"stats: linked {linked} matches, checked {checked}, {with_stats} had stats", flush=True)
    return with_stats
