# System search (2027-01-02)

Data: 433k matches 2017-2026 with a closing moneyline (297k Pinnacle); 27k 2026 matches with true Pinnacle open + close (OddsPapi).
build.py -> df.pkl (one row per match, pre-match features for both players); lib.py helpers; scan.py 1,681 simple filters;
wf.py walk-forward gradient-boosted model (market price + fitness/form features); open26.py the same model on 2026 open prices; tot.py totals.

Findings
- Betting blind at the close loses the margin everywhere; underdogs lose far more than favourites (favourite-longshot bias), worst at ITF.
- No simple filter beats the close after margin. Traps: entry "LL" and "Q" labels in qualifying draws are assigned afterwards (hindsight).
- Market under-weights match fitness at tour/Challenger level: less rest, more matches in 14 days, shorter previous match, qualifiers,
  better hold -> win 2-3 points more than priced. Each alone is about break-even after margin.
- Model combining them, walk-forward 2021-2026 at Tennis API "closing" prices: edge>=3 pts -> 10,685 bets, +4.0% ROI, positive every year.
  On TRUE Pinnacle close (2026): +1.4% (not significant). On TRUE Pinnacle OPEN (2026, unseen year): 1,316 bets, +7.1% ROI, t=2.9,
  and the line then moved toward the pick by 2.8 pts on average (62% toward / 27% against).  => value is in betting early.
- Totals: nothing on Pinnacle lines (2026). Marathonbet totals in the history look unreliable (model "finds" +30-50%): check that data.
- Elo v market and steam alerts: lose (earlier work).
