"""Quick upstream chat probe. Set SHQBB_KEY env var (do not commit secrets)."""
import json
import os
import ssl
import urllib.error
import urllib.request

BASE = "https://api.shqbb.com/v1/chat/completions"
KEY = os.environ.get("SHQBB_KEY", "").strip()
MODEL = os.environ.get("SHQBB_MODEL", "gpt-5.1-codex").strip()

if not KEY:
    raise SystemExit("Set SHQBB_KEY to your upstream API key (export / setx).")

payload = {
    "model": MODEL,
    "messages": [{"role": "user", "content": "ping"}],
    "max_tokens": 5,
}

ctx = ssl.create_default_context()
req = urllib.request.Request(
    BASE,
    data=json.dumps(payload).encode(),
    headers={
        "Authorization": f"Bearer {KEY}",
        "Content-Type": "application/json",
        "User-Agent": "upstream-chat-check",
    },
    method="POST",
)

try:
    resp = urllib.request.urlopen(req, context=ctx, timeout=60)
    body = resp.read().decode()
    print("HTTP", resp.status)
    print(body[:1200])
except urllib.error.HTTPError as e:
    print("HTTP", e.code)
    print(e.read().decode(errors="ignore")[:1500])
