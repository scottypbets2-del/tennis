"""One-off test of Goalserve's tennis feed: does it have ITF point-by-point, and how far back?
Tries the feed's URL patterns for past days and prints counts and one trimmed sample (never the key)."""
import json, os, sys, time, urllib.error, urllib.parse, urllib.request

KEY = os.environ.get("GOALSERVE_KEY", "").strip()
if not KEY:
    sys.exit("GOALSERVE_KEY is missing: add it under Settings > Secrets and variables > Actions")
BASES = ["https://www.goalserve.com/getfeed/{k}/", "http://www.goalserve.com/getfeed/{k}/"]


def get(path):
    for b in BASES:
        url = b.format(k=KEY) + path + ("&" if "?" in path else "?") + "json=1"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "tennis-site"}), timeout=120) as r:
                raw = r.read()
            try:
                return json.loads(raw)
            except ValueError:
                return {"_text": raw[:300].decode("utf-8", "replace")}
        except urllib.error.HTTPError as e:
            print(f"  HTTP {e.code} on {path}")
        except urllib.error.URLError as e:
            print(f"  network error on {path}: {e.reason}")
        finally:
            time.sleep(1)
    return None


def walk(doc):
    """Every match object in the reply, with its tournament name."""
    out = []
    def rec(x, tname=None):
        if isinstance(x, dict):
            tname = x.get("@name") or x.get("name") if ("match" in x or "matches" in x) else tname
            for k, v in x.items():
                if k == "match":
                    for m in (v if isinstance(v, list) else [v]):
                        out.append((tname, m))
                else:
                    rec(v, tname)
        elif isinstance(x, list):
            for y in x:
                rec(y, tname)
    rec(doc)
    return out


def has_pbp(m):
    s = json.dumps(m).lower()
    return any(k in s for k in ('"point"', '"points"', 'pointbypoint', '"game"', '"games"'))


tried = ["tennis_scores/home", "tennis_scores/d-1", "tennis_scores/d-7"]
for p in tried:
    doc = get(p)
    ms = walk(doc) if doc else []
    print(f"{p}: {len(ms)} matches; top keys {list(doc)[:5] if isinstance(doc, dict) else type(doc).__name__}")
    if ms:
        itf = [m for t, m in ms if t and "itf" in t.lower()]
        print(f"   ITF matches {len(itf)}, with point/game detail {sum(has_pbp(m) for m in itf)}")
        if itf:
            print("   sample ITF match:", json.dumps(itf[0])[:900])
    elif doc:
        print("   reply:", json.dumps(doc)[:400])

# older days: try the usual date forms
for d in ("15.06.2025", "15.05.2024", "08.03.2023", "10.08.2022", "06.10.2021", "12.06.2019"):
    for p in (f"tennis_scores/home?date={d}", f"tennis_scores/{d}"):
        doc = get(p)
        ms = walk(doc) if doc else []
        itf = [m for t, m in ms if t and "itf" in t.lower()]
        print(f"{p}: {len(ms)} matches, ITF {len(itf)}, ITF with point/game detail {sum(has_pbp(m) for m in itf)}")
        if ms:
            break
