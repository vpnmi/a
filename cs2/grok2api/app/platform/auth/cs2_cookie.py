"""Validate the shared ``cs2_admin`` HMAC cookie set by new-api."""

import base64
import hashlib
import hmac as _hmac
import json
import os
import time

ADMIN_ROLE = 10

_secret: str | None = None


def _get_secret() -> str:
    global _secret
    if _secret is None:
        _secret = os.environ.get("CS2_ADMIN_SECRET", "cs2_shared_key_change_me")
    return _secret


def validate_cs2_cookie(cookie_value: str) -> dict | None:
    """Return payload dict if valid, else None."""
    if not cookie_value or "." not in cookie_value:
        return None
    dot = cookie_value.rfind(".")
    if dot <= 0 or dot >= len(cookie_value) - 1:
        return None
    encoded = cookie_value[:dot]
    sig = cookie_value[dot + 1:]

    expected = _hmac.new(_get_secret().encode(), encoded.encode(), hashlib.sha256).hexdigest()
    if not _hmac.compare_digest(sig, expected):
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
