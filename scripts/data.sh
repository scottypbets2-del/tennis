#!/usr/bin/env bash
# The database files that change all the time live as assets of the "data" release, which keeps only the
# latest copy of each (in git every saved version would pile up for good).
#   scripts/data.sh get data/tennis.db ...   download them (a file the release doesn't have yet is left as it is)
#   scripts/data.sh put data/tennis.db ...   upload them, replacing the release's copies
set -u
cmd=$1; shift
gh release view data >/dev/null 2>&1 || gh release create data --title "Data files" --latest=false \
  --notes "Working database files, replaced on every update (only the latest copy is kept). Not a software release." >/dev/null
for f in "$@"; do
  name=$(basename "$f")
  case $cmd in
    get) if gh release download data -p "$name" -D "$(dirname "$f")" --clobber 2>/dev/null; then echo "got $name"
         else echo "$name: not in the release yet, using the copy from git"; fi ;;
    put) [ -f "$f" ] && gh release upload data "$f" --clobber && echo "saved $name" ;;
  esac
done
