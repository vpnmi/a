"""Unit tests for Grok session identity hint helpers."""

import base64
import json

from app.dataplane.reverse.protocol.xai_session_identity import (
    glean_identity_from_grok_home_html,
    glean_identity_from_session_token,
    identity_hints_from_rate_limits_json,
    merge_identity_hints,
)


def _jwt(payload: dict) -> str:
    h = base64.urlsafe_b64encode(b"{}").decode().rstrip("=")
    p = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"{h}.{p}.sig"


def test_glean_jwt_email_and_display():
    tok = _jwt({"email": "u@example.com", "name": "Test User"})
    out = glean_identity_from_session_token(tok)
    assert out["email"] == "u@example.com"
    assert out["display_name"] == "Test User"


def test_glean_jwt_sub_fallback():
    tok = _jwt({"sub": "opaque-id-123"})
    out = glean_identity_from_session_token(tok)
    assert out["display_name"] == "opaque-id-123"


def test_identity_hints_from_rate_limits_nested_user():
    body = {
        "remainingQueries": 1,
        "totalQueries": 1,
        "windowSizeSeconds": 100,
        "user": {"email": "nested@x.ai", "displayName": "Nested"},
    }
    hints = identity_hints_from_rate_limits_json(body)
    assert hints["email"] == "nested@x.ai"
    assert hints["display_name"] == "Nested"


def test_identity_hints_user_profile_nested():
    body = {"userProfile": {"email": "up@x.ai", "displayName": "UP"}}
    hints = identity_hints_from_rate_limits_json(body)
    assert hints["email"] == "up@x.ai"
    assert hints["display_name"] == "UP"


def test_glean_identity_from_grok_home_html_snippet():
    html = (
        '..."userId":"b3515e29-6132-4625-b036-57aa5d2dfbec",'
        '"email":"simonmutisyas4848@gmail.com","familyName":"mutisya",'
        '"givenName":"simon","xUserId":"",...'
    )
    out = glean_identity_from_grok_home_html(html)
    assert out["email"] == "simonmutisyas4848@gmail.com"
    assert out["display_name"] == "simon mutisya"
    assert out["account"] == "b3515e29-6132-4625-b036-57aa5d2dfbec"


def test_glean_identity_from_grok_home_html_userid_only():
    html = '{"userId":"b3515e29-6132-4625-b036-57aa5d2dfbec","foo":1}'
    out = glean_identity_from_grok_home_html(html)
    assert out["display_name"] == "Grok b3515e29…"
    assert out["account"] == "b3515e29-6132-4625-b036-57aa5d2dfbec"


def test_glean_identity_from_grok_home_html_escaped_quotes():
    """Grok RSC payload uses backslash-escaped JSON like \\"email\\":\\"...\\" """
    html = (
        '...\\"userId\\":\\"b3515e29-6132-4625-b036-57aa5d2dfbec\\",'
        '\\"email\\":\\"goodingail888@gmail.com\\",'
        '\\"familyName\\":\\"Goodin\\",'
        '\\"givenName\\":\\"Gail\\",...'
    )
    out = glean_identity_from_grok_home_html(html)
    assert out["email"] == "goodingail888@gmail.com"
    assert out["display_name"] == "Gail Goodin"
    assert out["account"] == "b3515e29-6132-4625-b036-57aa5d2dfbec"


def test_merge_identity_hints_jwt_wins():
    rate = {"email": "rate@x.ai", "display_name": "Rate"}
    jwt = {"email": "jwt@x.ai"}
    m = merge_identity_hints(rate, jwt)
    assert m["email"] == "jwt@x.ai"
    assert m["display_name"] == "Rate"
