"""One-off: how OddsPapi lists the United Cup (counts and names only)."""
import os, sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scraper import odds as O
api = O.Api(os.environ["ODDSPAPI_KEY"].strip())
fx = api.get("fixtures", sportId=12, **{"from": date.today().isoformat(), "to": (date.today() + timedelta(days=3)).isoformat()}) or []
print("fixtures:", len(fx))
print("categories:", Counter(f.get("categoryName") for f in fx).most_common(20))
uc = [f for f in fx if "united" in (f.get("tournamentName") or "").lower() or "united" in (f.get("categoryName") or "").lower()]
print("united cup:", len(uc), Counter((f.get("categoryName"), f.get("tournamentName")) for f in uc).most_common(6))
for f in uc[:3]: print("  ", f.get("participant1Name"), "v", f.get("participant2Name"), f.get("startTime"), f.get("statusId"), "wanted:", O.wanted(f))
