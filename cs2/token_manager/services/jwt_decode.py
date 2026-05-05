"""Light-weight JWT payload decoder for GPT access tokens.

We never verify the signature (we don't have OpenAI's public key and it's not
needed for UI display). This is purely cosmetic: extract email / plan / exp so
the admin knows which account a masked token belongs to.
"""
from __future__ import annotations

import base64
import json
from datetime import datetime
from typing import Optional


def _b64url_decode(segment: str) -> bytes:
    # JWT uses URL-safe base64 without padding.
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def decode_gpt_jwt(raw_token: str) -> Optional[dict]:
    """Return {email, plan, exp_ts, user_id} for a GPT JWT, or None on failure.

    ``raw_token`` may be an access token (JWT with 3 dots-separated parts) or a
    refresh token (45-char plain string). Refresh tokens carry no claims, so we
    return None for them.
    """
    if not isinstance(raw_token, str):
        return None
    parts = raw_token.split(".")
    if len(parts) < 2:
        return None
    try:
        payload = json.loads(_b64url_decode(parts[1]))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None

    profile = payload.get("https://api.openai.com/profile") or {}
    auth = payload.get("https://api.openai.com/auth") or {}
    return {
        "email": profile.get("email"),
        "email_verified": profile.get("email_verified"),
        "plan": auth.get("chatgpt_plan_type"),
        "user_id": auth.get("chatgpt_user_id") or payload.get("sub"),
        "exp_ts": payload.get("exp"),
    }


def format_exp(exp_ts) -> Optional[str]:
    if not exp_ts:
        return None
    try:
        return datetime.utcfromtimestamp(int(exp_ts)).isoformat() + "Z"
    except Exception:
        return None
