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

## Writing a blog post

Posts live in `docs/_posts/`. To add one on github.com:

1. Open `docs/_posts` and click **Add file → Create new file**.
2. Name it with the date and a short title, e.g. `2026-12-08-antalya-preview.md`.
3. Paste this at the top, fill it in, then write the story underneath:

```
---
title: "Your headline here"
description: "One or two sentences shown on the home page."
tour: itf-men          # atp, challenger, itf-men, wta or itf-women
---

Your story starts here. Leave a blank line between paragraphs.
**Bold** with double stars, and ## for a subheading.
```

4. Click **Commit changes**. The post appears on the home page within a couple of minutes.

The newest post is featured at the top of the home page. To remove a post, delete its file.

## Looking at the data

Open `data/tennis.db` in [DB Browser for SQLite](https://sqlitebrowser.org/) (free).
Start with the `match_list` view.

Data source: the ITF's world.tennis website. Check its terms of use before using
the data commercially.
