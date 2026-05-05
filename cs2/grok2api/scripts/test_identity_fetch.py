"""Manually test all identity fetching paths for the first active token."""
import asyncio
import sqlite3
import json
import sys
import os

sys.path.insert(0, "/app")
os.environ.setdefault("ACCOUNT_STORAGE", "local")
os.environ.setdefault("ACCOUNT_LOCAL_PATH", "data/accounts.db")

conn = sqlite3.connect('/app/data/accounts.db')
row = conn.execute("SELECT token FROM accounts WHERE deleted_at IS NULL LIMIT 1").fetchone()
conn.close()
if not row:
    print("No active token")
    sys.exit(1)
raw_token = row[0]
print(f"Raw token (first 60): {raw_token[:60]}...")

from app.dataplane.reverse.protocol.sso_cookie_token import extract_sso_cookie_token
from app.dataplane.reverse.protocol.xai_session_identity import (
    glean_identity_from_session_token,
    identity_hints_from_rate_limits_json,
    glean_identity_from_grok_home_html,
)

sso = extract_sso_cookie_token(raw_token)
print(f"\n1) extract_sso_cookie_token => first 60: {sso[:60]}...")
print(f"   dot count: {sso.count('.')}")

jwt_hints = glean_identity_from_session_token(raw_token)
print(f"\n2) glean_identity_from_session_token => {jwt_hints}")

print("\n3) Trying GET /rest/user-settings ...")
async def test_user_settings():
    try:
        from app.dataplane.reverse.transport.http import get_json
        from app.dataplane.proxy.adapters.headers import build_http_headers, build_sso_cookie
        import aiohttp
        cookie = build_sso_cookie(raw_token)
        headers = {
            "Cookie": cookie,
            "Accept": "application/json",
            "Origin": "https://grok.com",
            "Referer": "https://grok.com/",
        }
        print(f"   Cookie (first 80): {cookie[:80]}...")
        async with aiohttp.ClientSession() as s:
            async with s.get("https://grok.com/rest/user-settings", headers=headers, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                print(f"   Status: {resp.status}")
                text = await resp.text()
                print(f"   Body (first 500): {text[:500]}")
                if resp.status == 200:
                    try:
                        body = json.loads(text)
                        hints = identity_hints_from_rate_limits_json(body)
                        print(f"   Parsed hints: {hints}")
                    except Exception as e:
                        print(f"   JSON parse error: {e}")
    except Exception as e:
        print(f"   Error: {e}")

asyncio.run(test_user_settings())

print("\n4) Trying GET https://grok.com/ (homepage) ...")
async def test_homepage():
    try:
        from app.dataplane.proxy.adapters.headers import build_sso_cookie
        cookie = build_sso_cookie(raw_token)
        headers = {
            "Cookie": cookie,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Origin": "https://grok.com",
            "Referer": "https://grok.com/",
        }
        import aiohttp
        async with aiohttp.ClientSession() as s:
            async with s.get("https://grok.com/", headers=headers, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                print(f"   Status: {resp.status}")
                text = await resp.text()
                print(f"   Body length: {len(text)}")
                hints = glean_identity_from_grok_home_html(text)
                print(f"   Parsed hints: {hints}")
                if not hints:
                    for pat in ['"email"', '"givenName"', '"userId"', '"familyName"']:
                        if pat in text:
                            idx = text.index(pat)
                            print(f"   Found {pat} at {idx}: ...{text[max(0,idx-10):idx+80]}...")
                    if 'challenge' in text.lower() or 'cf-' in text.lower():
                        print("   => Likely Cloudflare challenge page!")
                    print(f"   First 300 chars: {text[:300]}")
    except Exception as e:
        print(f"   Error: {e}")

asyncio.run(test_homepage())
