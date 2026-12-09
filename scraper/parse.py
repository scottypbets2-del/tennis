"""Turn world.tennis API responses into database rows. No network code here."""


def round_name(draw, rnd, n_rounds, matches_in_round):
    if draw == "Q":
        return "Qualifying final" if rnd == n_rounds else f"Qualifying round {rnd}"
    return {1: "Final", 2: "Semifinals", 4: "Quarterfinals"}.get(matches_in_round, f"Round of {matches_in_round * 2}")


def score_string(match):
    """Score from the winner's side, e.g. '6-4 3-6 [10-7]', '7-6(5) 6-2'.
    For an unfinished match it reads from team 1's side."""
    if match.get("playStatusCode") not in ("PC", "IP"):
        return ""
    a, b = match["teams"]
    if b.get("isWinner") and not a.get("isWinner"):
        a, b = b, a
    sets = []
    for i in range(5):
        x = (a.get("scores") or [None] * 5)[i]
        y = (b.get("scores") or [None] * 5)[i]
        if not x and not y:
            break
        xs = x["score"] if x else 0
        ys = y["score"] if y else 0
        if i == 2 and (xs >= 10 or ys >= 10):          # match tiebreak instead of a 3rd set
            sets.append(f"[{xs}-{ys}]")
            continue
        s = f"{xs}-{ys}"
        tb = (x or {}).get("losingScore")
        if tb is None:
            tb = (y or {}).get("losingScore")
        if tb is not None:
            s += f"({tb})"
        sets.append(s)
    return " ".join(sets)


def tournament_row(item, tour="ITF"):
    return {
        "tournament_key": item["tournamentKey"],
        "itf_tournament_id": None,
        "name": item.get("name") or item.get("tournamentName"),
        "tour": tour,
        "category": item.get("category"),
        "prize_money": item.get("prizeMoney"),
        "nation": item.get("hostNationCode"),
        "city": item.get("location"),
        "surface": item.get("surfaceDesc"),
        "indoor_outdoor": item.get("indoorOrOutDoor"),
        "start_date": (item.get("startDate") or "")[:10],
        "end_date": (item.get("endDate") or "")[:10],
        "url": "https://www.world.tennis" + (item.get("tournamentLink") or ""),
    }


def draw_codes(filters):
    """Which singles draws exist: subset of {'M','Q'}."""
    out = set()
    for f in filters.get("filters") or []:
        if f.get("valueCode") == "S":
            for sub in f.get("subFilter") or []:
                if sub.get("valueCode") in ("M", "Q"):
                    out.add(sub["valueCode"])
    return out


def drawsheet_rows(tournament_key, draw, sheet, stamp):
    """Returns (draw_row, players, match_rows) for one GetDrawsheet response.
    players: {player_id: (name, nationality, profile page path)}"""
    players, matches = {}, []
    groups = sheet.get("koGroups") or []
    rounds = groups[0]["rounds"] if groups else []
    n_rounds = len(rounds)
    first = len(rounds[0]["matches"]) if rounds else 0
    for rd in rounds:
        rnd = rd["roundNumber"]
        n_in_round = len(rd["matches"])
        for pos, m in enumerate(rd["matches"], start=1):
            side = []
            for t in m["teams"]:
                p = (t.get("players") or [None])[0]
                if p and not p.get("hiddenPlayer"):
                    name = f"{p.get('givenName') or ''} {p.get('familyName') or ''}".strip()
                    players[p["playerId"]] = (name, p.get("nationality"), p.get("profileLink"))
                    pid = p["playerId"]
                else:
                    pid = None
                side.append((pid, t.get("seeding"), t.get("entryStatus"), bool(t.get("isWinner"))))
            (p1, s1, e1, w1), (p2, s2, e2, w2) = side
            winner = p1 if w1 else p2 if w2 else None
            matches.append({
                "match_id": m["matchId"], "tournament_key": tournament_key, "draw": draw,
                "round": rnd, "round_name": round_name(draw, rnd, n_rounds, n_in_round),
                "draw_position": pos, "status": m.get("playStatusCode"),
                "result_note": m.get("resultStatusCode"),
                "p1_id": p1, "p1_seed": s1, "p1_entry": e1,
                "p2_id": p2, "p2_seed": s2, "p2_entry": e2,
                "winner_id": winner, "score": score_string(m) or None, "updated_at": stamp,
            })
    draw_row = {"tournament_key": tournament_key, "draw": draw, "event_id": sheet.get("eventId"),
                "rounds": n_rounds, "first_round_matches": first, "updated_at": stamp}
    return draw_row, players, matches
