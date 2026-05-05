"""Human-readable account label for admin lists (ext / tags / JWT / non-SSO hint).

Lives next to session-identity helpers so imports stay lightweight (no FastAPI / account package).
"""

from __future__ import annotations

import re

from .sso_cookie_token import extract_sso_cookie_token
from .xai_session_identity import glean_identity_from_session_token

_EMAIL_TAG_RE = re.compile(r"^[\w.+-]+@[\w.-]+\.\w{2,}$", re.I)


def _tag_account_label(tag: str) -> str | None:
    """Parse optional ``account:`` / ``email:`` / ``name:`` style tags."""
    t = str(tag or "").strip()
    if not t or t.lower() == "nsfw":
        return None
    low = t.lower()
    for prefix in ("account:", "email:", "name:", "user:"):
        if low.startswith(prefix):
            rest = t[len(prefix) :].strip()
            return rest or None
    return None


def non_sso_account_label_hint(raw: str) -> str:
    """When ``ext``/tags are empty and the stored value is not a usable JWT, show a hint (not em-dash)."""
    s = str(raw or "").strip()
    if not s:
        return ""
    t = extract_sso_cookie_token(s)
    if t.count(".") >= 2:
        return ""
    return "非 SSO（请粘贴浏览器 Cookie 里的 sso JWT）"


def display_account_label(r) -> str:
    """Human-readable account label (tags / ext / JWT payload / non-SSO hint)."""
    ext = getattr(r, "ext", None) or {}
    if isinstance(ext, dict):
        for key in ("email", "display_name", "username", "account"):
            v = ext.get(key)
            if isinstance(v, str):
                s = v.strip()
                if s:
                    return s
    tags = getattr(r, "tags", None) or []
    for tag in tags:
        if not isinstance(tag, str):
            continue
        label = _tag_account_label(tag)
        if label:
            return label
    for tag in tags:
        if isinstance(tag, str) and _EMAIL_TAG_RE.match(tag.strip()):
            return tag.strip()
    for tag in tags:
        if not isinstance(tag, str):
            continue
        if tag.strip().lower() == "nsfw":
            continue
        s = tag.strip()
        if s:
            return s
    tok = getattr(r, "token", None) or ""
    if tok:
        hints = glean_identity_from_session_token(str(tok))
        for k in ("email", "display_name"):
            v = hints.get(k)
            if isinstance(v, str) and (s := v.strip()):
                return s
    return non_sso_account_label_hint(str(tok))
