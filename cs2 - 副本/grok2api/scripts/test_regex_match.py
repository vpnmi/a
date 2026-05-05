"""Verify fixed regex matches the actual escaped HTML fragment."""
import sys, os
sys.path.insert(0, "/app")
os.environ.setdefault("ACCOUNT_STORAGE", "local")
os.environ.setdefault("ACCOUNT_LOCAL_PATH", "data/accounts.db")

from app.dataplane.reverse.protocol.xai_session_identity import glean_identity_from_grok_home_html

# Simulated fragment from actual HTML (backslash-escaped JSON)
fragment = r'\"email\":\"goodingail888@gmail.com\",\"familyName\":\"Goodin\",\"givenName\":\"Gail\",\"userId\":\"b3515e29-6132-4625-b036-57aa5d2dfbec\"'

hints = glean_identity_from_grok_home_html(fragment)
print("HINTS:", hints)

if hints.get("email") == "goodingail888@gmail.com":
    print("SUCCESS: email parsed correctly!")
else:
    print("FAIL: email not found")

if hints.get("display_name"):
    print(f"SUCCESS: display_name = {hints['display_name']}")
else:
    print("FAIL: display_name not found")
