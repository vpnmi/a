"""Best-effort session identity hints for Grok web accounts.

Sources (merged in ``refresh`` when email/display name are missing):

1. **JWT** — stored ``sso`` cookie value (``email`` / ``name`` / ``sub``).
2. **``POST /rest/rate-limits``** — shallow scan of JSON for ``user`` / ``profile`` blobs.
3. **``GET /rest/user-settings``** — structured JSON for the logged-in web session (same
   cookies as rate-limits); preferred over scraping HTML when available.
4. **``GET /``** — parse embedded RSC JSON for ``email`` / names / ``userId``.

Wrong storage (e.g. i18next localStorage strings instead of ``sso`` JWT) cannot be fixed by API.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from typing import Any

from app.dataplane.reverse.protocol.sso_cookie_token import extract_sso_cookie_token

_EMAIL_RE = re.compile(r"^[\w.+-]+@[\w.-]+\.\w{2,}$", re.I)
_Q = r'(?:\\?")' # matches both `"` and `\"`
_EMAIL_JSON = re.compile(_Q + r'email' + _Q + r'\s*:\s*' + _Q + r'([^"\\]+@[^"\\]+)' + _Q, re.I)
_GIVEN = re.compile(_Q + r'givenName' + _Q + r'\s*:\s*' + _Q + r'([^"\\]*)' + _Q)
_FAMILY = re.compile(_Q + r'familyName' + _Q + r'\s*:\s*' + _Q + r'([^"\\]*)' + _Q)
_USER_ID_JSON = re.compile(_Q + r'userId' + _Q + r'\s*:\s*' + _Q + r'([0-9a-fA-F-]{36})' + _Q)


def _b64url_decode(segment: str) -> bytes:
    pad = "=" * ((4 - len(segment) % 4) % 4)
    return base64.urlsafe_b64decode(segment + pad)


def glean_identity_from_session_token(raw: str) -> dict[str, str]:
    """Parse JWT-like ``sso`` cookie value; returns normalized ``email`` / ``display_name`` / etc."""
    tok = extract_sso_cookie_token(str(raw or ""))
    if not tok or tok.count(".") < 2:
        return {}
    parts = tok.split(".")
    try:
        payload: Any = json.loads(_b64url_decode(parts[1]).decode("utf-8", "replace"))
    except (binascii.Error, json.JSONDecodeError, UnicodeDecodeError, ValueError, TypeError):
        return {}
    if not isinstance(payload, dict):
        return {}

    out: dict[str, str] = {}
    email = payload.get("email")
    if isinstance(email, str) and _EMAIL_RE.match(email.strip()):
        out["email"] = email.strip()

    for key in ("preferred_username", "nickname", "name", "given_name"):
        v = payload.get(key)
        if isinstance(v, str) and (s := v.strip()) and len(s) <= 200:
            out.setdefault("display_name", s)
            break

    sub = payload.get("sub")
    if isinstance(sub, str) and (s := sub.strip()):
        if not out.get("display_name"):
            out["display_name"] = s[:80]

    if out.get("email") and not out.get("display_name"):
        out["display_name"] = out["email"]

    return out


def identity_hints_from_rate_limits_json(body: Any) -> dict[str, str]:
    """Extract ``email`` / ``display_name``-style keys from JSON (rate-limits, user-settings, etc.)."""
    if not isinstance(body, dict):
        return {}
    hints: dict[str, str] = {}

    def take(d: dict[str, Any]) -> None:
        for key, val in d.items():
            if not isinstance(val, str) or not val.strip():
                continue
            s = val.strip()
            lk = str(key).lower().replace("_", "")
            if lk in ("email", "useremail", "primaryemail", "mail"):
                if _EMAIL_RE.match(s):
                    hints.setdefault("email", s[:200])
            elif lk in (
                "displayname",
                "fullname",
                "username",
                "name",
                "nickname",
                "handle",
                "preferredusername",
                "screenname",
            ):
                hints.setdefault("display_name", s[:200])

    take(body)
    for nk in (
        "user",
        "profile",
        "userProfile",
        "viewer",
        "viewerUser",
        "data",
        "me",
        "account",
        "settings",
    ):
        nested = body.get(nk)
        if isinstance(nested, dict):
            take(nested)

    if hints.get("email") and not hints.get("display_name"):
        hints["display_name"] = hints["email"]
    return hints


def glean_identity_from_grok_home_html(html: str) -> dict[str, str]:
    """Parse embedded JSON in Grok homepage HTML for ``email`` / display name."""
    if not html or len(html) < 40:
        return {}
    hints: dict[str, str] = {}
    m = _EMAIL_JSON.search(html)
    if m:
        email = (m.group(1) or "").strip()
        if _EMAIL_RE.match(email):
            hints["email"] = email[:200]
    gm = _GIVEN.search(html)
    fm = _FAMILY.search(html)
    given = gm.group(1).strip() if gm else ""
    family = fm.group(1).strip() if fm else ""
    name = f"{given} {family}".strip()
    if name and len(name) <= 200:
        hints.setdefault("display_name", name)
    if hints.get("email") and not hints.get("display_name"):
        hints["display_name"] = hints["email"]
    um = _USER_ID_JSON.search(html)
    if um:
        uid = um.group(1).strip()
        if uid:
            hints.setdefault("account", uid)
            if not hints.get("display_name"):
                hints["display_name"] = f"Grok {uid[:8]}…"
    return hints


async def fetch_identity_from_user_settings(token: str) -> dict[str, str]:
    """``GET`` (or ``POST`` fallback) ``/rest/user-settings`` — JSON for the current web session."""
    import orjson

    from app.dataplane.reverse.runtime.endpoint_table import get_user_settings
    from app.dataplane.reverse.transport.http import get_json, post_json
    from app.dataplane.proxy import get_proxy_runtime
    from app.control.proxy.models import ProxyFeedback, ProxyFeedbackKind, ProxyScope, RequestKind
    from app.dataplane.reverse.transport._proxy_feedback import upstream_feedback
    from app.platform.errors import UpstreamError

    proxy = await get_proxy_runtime()
    lease = await proxy.acquire(scope=ProxyScope.APP, kind=RequestKind.HTTP)
    body: dict | None = None
    try:
        body = await get_json(
            get_user_settings(),
            token,
            lease=lease,
            timeout_s=25.0,
        )
    except UpstreamError as exc:
        if int(getattr(exc, "status", 0) or 0) in (404, 405):
            try:
                body = await post_json(
                    get_user_settings(),
                    token,
                    orjson.dumps({}),
                    lease=lease,
                    timeout_s=25.0,
                )
            except UpstreamError as exc2:
                await proxy.feedback(lease, upstream_feedback(exc2))
                raise
        else:
            await proxy.feedback(lease, upstream_feedback(exc))
            raise
    except Exception as exc:
        await proxy.feedback(
            lease,
            ProxyFeedback(kind=ProxyFeedbackKind.TRANSPORT_ERROR),
        )
        raise UpstreamError(f"user-settings fetch: {exc}") from exc

    if body is None:
        return {}

    await proxy.feedback(lease, ProxyFeedback(kind=ProxyFeedbackKind.SUCCESS, status_code=200))
    return identity_hints_from_rate_limits_json(body)


async def fetch_identity_from_grok_home(token: str) -> dict[str, str]:
    """``GET /`` with session cookies; parse identity from embedded HTML JSON."""
    from app.dataplane.reverse.transport.http import get_text
    from app.dataplane.reverse.runtime.endpoint_table import get_home
    from app.dataplane.proxy import get_proxy_runtime
    from app.control.proxy.models import ProxyFeedback, ProxyFeedbackKind, ProxyScope, RequestKind
    from app.dataplane.reverse.transport._proxy_feedback import upstream_feedback
    from app.platform.errors import UpstreamError

    proxy = await get_proxy_runtime()
    lease = await proxy.acquire(scope=ProxyScope.APP, kind=RequestKind.HTTP)
    try:
        html = await get_text(
            get_home(),
            token,
            lease=lease,
            timeout_s=45.0,
        )
    except UpstreamError as exc:
        await proxy.feedback(lease, upstream_feedback(exc))
        raise
    except Exception as exc:
        await proxy.feedback(
            lease,
            ProxyFeedback(kind=ProxyFeedbackKind.TRANSPORT_ERROR),
        )
        raise UpstreamError(f"grok home fetch: {exc}") from exc

    await proxy.feedback(lease, ProxyFeedback(kind=ProxyFeedbackKind.SUCCESS, status_code=200))
    return glean_identity_from_grok_home_html(html)


def merge_identity_hints(rate_hints: dict[str, str], jwt_hints: dict[str, str]) -> dict[str, str]:
    """Merge hint dicts; *jwt_hints* wins on key collision."""
    merged = dict(rate_hints)
    for k, v in jwt_hints.items():
        if isinstance(v, str) and v.strip():
            merged[k] = v.strip()
    return merged


__all__ = [
    "glean_identity_from_session_token",
    "glean_identity_from_grok_home_html",
    "fetch_identity_from_user_settings",
    "fetch_identity_from_grok_home",
    "identity_hints_from_rate_limits_json",
    "merge_identity_hints",
]
