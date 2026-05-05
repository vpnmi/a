"""Shared CS2 admin cookie validation (HMAC-SHA256).

Cookie format: base64url(JSON_payload).hex(HMAC-SHA256)
Payload: {"uid": int, "user": str, "role": int, "exp": unix_ts}
"""

import base64
import hashlib
import hmac
import json
import os
import time

ADMIN_ROLE = 10  # matches Go common.RoleAdminUser

_secret: str | None = None


def _get_secret() -> str:
    global _secret
    if _secret is None:
        _secret = os.environ.get("CS2_ADMIN_SECRET", "cs2_shared_key_change_me")
    return _secret


def validate_cs2_cookie(cookie_value: str) -> dict | None:
    """Validate the cs2_admin cookie. Returns the payload dict or None."""
    if not cookie_value or "." not in cookie_value:
        return None
    dot = cookie_value.rfind(".")
    if dot <= 0 or dot >= len(cookie_value) - 1:
        return None
    encoded = cookie_value[:dot]
    sig = cookie_value[dot + 1:]

    secret = _get_secret()
    expected = hmac.new(secret.encode(), encoded.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None

    try:
        pad = "=" * ((4 - len(encoded) % 4) % 4)
        data = base64.urlsafe_b64decode(encoded + pad)
        payload = json.loads(data)
    except Exception:
        return None

    if not isinstance(payload, dict):
        return None
    if payload.get("exp", 0) < time.time():
        return None
    if payload.get("role", 0) < ADMIN_ROLE:
        return None
    return payload
