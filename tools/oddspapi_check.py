"""One-off: why is OddsPapi returning nothing? Prints status codes, counts and counter fields only."""
import json, os, urllib.error, urllib.parse, urllib.request
from datetime import date, timedelta
KEY = os.environ["ODDSPAPI_KEY"].strip()
for path, q in (("account", {}), ("fixtures", {"sportId": 12, "from": date.today().isoformat(), "to": (date.today() + timedelta(days=2)).isoformat()})):
    url = f"https://api.oddspapi.io/v4/{path}?" + urllib.parse.urlencode({**q, "apiKey": KEY})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "tennis-site"}), timeout=60) as r:
            body = r.read()
            print(path, "HTTP", r.status, "bytes", len(body))
            d = json.loads(body)
            if isinstance(d, dict):
                print("  keys:", list(d)[:15])
                print("  counters:", {k: v for k, v in d.items() if isinstance(v, (int, float, bool))})
                for k, v in d.items():
                    if isinstance(v, dict):
                        print("  ", k, {a: b for a, b in v.items() if isinstance(b, (int, float, bool)) or a in ("plan", "planName", "reset", "resetAt", "period")})
                if "error" in d: print("  error:", str(d["error"])[:200])
            else:
                print("  items:", len(d))
    except urllib.error.HTTPError as e:
        print(path, "HTTP", e.code, e.read().decode("utf-8", "replace")[:300])
