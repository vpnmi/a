"""List models from upstream. Set SHQBB_KEY env var (do not commit secrets)."""
import json
import os
import ssl
import urllib.error
import urllib.request

BASE = "https://api.shqbb.com/v1/models"
KEY = os.environ.get("SHQBB_KEY", "").strip()

if not KEY:
    raise SystemExit("Set SHQBB_KEY to your upstream API key (export / setx).")

ctx = ssl.create_default_context()
req = urllib.request.Request(
    BASE,
    headers={
        "Authorization": f"Bearer {KEY}",
        "User-Agent": "upstream-models-check",
    },
    method="GET",
)

try:
    resp = urllib.request.urlopen(req, context=ctx, timeout=45)
    body = resp.read().decode()
    data = json.loads(body)
    ids = sorted(m["id"] for m in data.get("data", []) if "id" in m)
    print("HTTP", resp.status)
    print("COUNT", len(ids))
    for x in ids:
        print(x)
except urllib.error.HTTPError as e:
    print("HTTP", e.code)
    print(e.read().decode(errors="ignore")[:1500])
