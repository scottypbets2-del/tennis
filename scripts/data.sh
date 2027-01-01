#!/usr/bin/env bash
# Database files that change all the time live as assets of the "data" release, which keeps only the latest
# copy of each (in git every saved version would pile up for good): the live database data/tennis.db and this
# and last season's Tennis API files (data/history/{api,pbp,odds,rankings}-<year>.db). Older seasons, which
# no longer change, stay in git.
#   scripts/data.sh get FILE ...      download these (a file the release doesn't have yet is left as it is)
#   scripts/data.sh get-history       download every season file the release has into data/history/
#   scripts/data.sh put FILE ...      upload these, replacing the release's copies
#   scripts/data.sh save FILE ...     this or last season's file: upload; an older season's: git add
set -u
cmd=$1; shift
gh release view data >/dev/null 2>&1 || gh release create data --title "Data files" --latest=false \
  --notes "Working database files, replaced on every update (only the latest copy is kept). Not a software release." >/dev/null
STATE=${RUNNER_TEMP:-/tmp}/data-release   # what the release had at "get-history" time, to upload only changes
recent() {                                    # does the file name hold this or last year?
  y=$(date -u +%Y); [[ "$1" == *"-$y.db" || "$1" == *"-$((y - 1)).db" ]]
}
case $cmd in
  get-history)
    mkdir -p data/history "$STATE"
    gh release view data --json assets -q '.assets[].name' > "$STATE/assets" 2>/dev/null || : > "$STATE/assets"
    gh release view data --json assets -q '.assets[]|"\(.name) \(.size)"' > "$STATE/sizes" 2>/dev/null || : > "$STATE/sizes"
    gh release download data -p '*-20*.db' -D data/history --clobber 2>/dev/null || echo "no season files in the release yet"
    (cd data/history && md5sum *.db > "$STATE/md5") 2>/dev/null
    echo "season files from the release: $(grep -c -- '-20.*\.db$' "$STATE/assets")"
    exit 0 ;;
esac
swap() {                                      # replace a release asset safely: upload under a new name, then swap
  f=$1; name=$(basename "$f"); tmp="$name.new"
  cp "$f" "${RUNNER_TEMP:-/tmp}/$tmp" || return 1
  gh release upload data "${RUNNER_TEMP:-/tmp}/$tmp" --clobber || return 1          # the old copy is untouched until this worked
  repo=$(gh repo view --json nameWithOwner -q .nameWithOwner)
  old=$(gh api "repos/$repo/releases/tags/data" -q ".assets[]|select(.name==\"$name\")|.id")
  new=$(gh api "repos/$repo/releases/tags/data" -q ".assets[]|select(.name==\"$tmp\")|.id")
  [ -n "$new" ] || return 1
  [ -n "$old" ] && gh api -X DELETE "repos/$repo/releases/assets/$old" >/dev/null
  gh api -X PATCH "repos/$repo/releases/assets/$new" -f name="$name" >/dev/null
}
for f in "$@"; do
  [ -f "$f" ] || [ "$cmd" = get ] || continue
  name=$(basename "$f")
  case $cmd in
    get) if gh release download data -p "$name" -D "$(dirname "$f")" --clobber 2>/dev/null; then echo "got $name"
         else echo "$name: not in the release yet, using the copy from git"; fi ;;
    put) swap "$f" && echo "saved $name" ;;
    save) if recent "$name"; then
            sum=$(cd "$(dirname "$f")" && md5sum "$name")
            had=$(awk -v n="$name" '$1==n{print $2}' "$STATE/sizes" 2>/dev/null)
            now=$(stat -c %s "$f")
            if grep -qx "$name" "$STATE/assets" 2>/dev/null && grep -qxF "$sum" "$STATE/md5" 2>/dev/null; then
              echo "$name unchanged"
            elif [ -n "$had" ] && [ "$now" -lt $((had / 2)) ] && [ -z "${DATA_ALLOW_SHRINK:-}" ]; then
              echo "::warning::$name NOT saved: $now bytes would replace $had bytes in the release (set DATA_ALLOW_SHRINK=1 if that is meant)"
            else swap "$f" && echo "saved $name (release)"; fi
          elif git add "$f" 2>/dev/null; then echo "added $name (git)"
          else swap "$f" && echo "saved $name (release; not tracked in git)"; fi ;;
  esac
done
