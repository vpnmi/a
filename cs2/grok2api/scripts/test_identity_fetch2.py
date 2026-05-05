"""Deeper scan of Grok homepage HTML for any identity/user data."""
import asyncio
import sqlite3
import json
import re
import sys
import os

sys.path.insert(0, "/app")
os.environ.setdefault("ACCOUNT_STORAGE", "local")
os.environ.setdefault("ACCOUNT_LOCAL_PATH", "data/accounts.db")

conn = sqlite3.connect('/app/data/accounts.db')
row = conn.execute("SELECT token FROM accounts WHERE deleted_at IS NULL LIMIT 1").fetchone()
conn.close()
raw_token = row[0]

from app.dataplane.proxy.adapters.headers import build_sso_cookie
cookie = build_sso_cookie(raw_token)

async def main():
    import aiohttp
    headers = {
        "Cookie": cookie,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Origin": "https://grok.com",
        "Referer": "https://grok.com/",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    }
    async with aiohttp.ClientSession() as s:
        async with s.get("https://grok.com/", headers=headers, timeout=aiohttp.ClientTimeout(total=30)) as resp:
            text = await resp.text()
            print(f"Status: {resp.status}, Length: {len(text)}")

            # Search for any user-related patterns
            patterns = [
                r'"email"', r'"userId"', r'"givenName"', r'"familyName"',
                r'"displayName"', r'"username"', r'"name"', r'"user"',
                r'"profile"', r'"account"', r'"sub"', r'"session_id"',
                r'@gmail', r'@yahoo', r'@outlook', r'@hotmail',
            ]
            for p in patterns:
                matches = [(m.start(), text[max(0,m.start()-20):m.start()+100]) for m in re.finditer(p, text)]
                if matches:
                    print(f"\nPattern {p}: {len(matches)} matches")
                    for pos, ctx in matches[:3]:
                        print(f"  @{pos}: ...{ctx}...")

            # Check if RSC/NEXT_DATA is present
            if '__NEXT_DATA__' in text:
                idx = text.index('__NEXT_DATA__')
                print(f"\n__NEXT_DATA__ found at {idx}")
                chunk = text[idx:idx+2000]
                print(f"  {chunk[:500]}...")
            else:
                print("\n__NEXT_DATA__ NOT found")

            # Look for any JSON-like blob with user data
            for m in re.finditer(r'\{[^{}]{20,500}\}', text):
                blob = m.group()
                if any(k in blob.lower() for k in ['email', 'userid', 'givenname', 'displayname']):
                    print(f"\nInteresting JSON blob @{m.start()}: {blob[:200]}")

asyncio.run(main())
