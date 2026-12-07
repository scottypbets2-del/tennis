# Tennis draws database

A database of ITF men's World Tennis Tour draws and results, updated about every
30 minutes, with a website that shows the brackets.

## What's here

| Path | What it is |
|---|---|
| `data/tennis.db` | The SQLite database: `tournaments`, `draws`, `players`, `matches`, plus a `match_list` view that joins them into readable rows, and a `runs` log of each update. |
| `docs/` | The website (GitHub Pages). `data.json` is regenerated on every update. |
| `scraper/` | The Python code that collects the draws. |
| `.github/workflows/scrape.yml` | The schedule: runs the scraper every 30 minutes on GitHub's servers. |

## How an update works

1. GitHub Actions starts a headless Chrome browser and opens world.tennis.
2. It reads the ITF calendar for this week and next, then each tournament's
   qualifying and main singles draws, pausing a few seconds between requests.
3. New and changed matches are saved into `data/tennis.db` (matches are keyed by
   the ITF's match id, so nothing is duplicated).
4. `docs/data.json` is rebuilt and both files are committed back to this repository.

Run it by hand: **Actions → Update draws → Run workflow**.

## Looking at the data

Open `data/tennis.db` in [DB Browser for SQLite](https://sqlitebrowser.org/) (free).
Start with the `match_list` view.

Data source: the ITF's world.tennis website. Check its terms of use before using
the data commercially.
