"""Tests for admin account list ``display_name`` resolution."""

import base64
import json
from types import SimpleNamespace

from app.dataplane.reverse.protocol.account_display_label import (
    display_account_label,
    non_sso_account_label_hint,
)


def _jwt(payload: dict) -> str:
    h = base64.urlsafe_b64encode(b"{}").decode().rstrip("=")
    p = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"{h}.{p}.sig"


def test_display_prefers_ext_over_token():
    r = SimpleNamespace(
        ext={"display_name": "Saved"},
        tags=[],
        token=_jwt({"email": "jwt@example.com"}),
    )
    assert display_account_label(r) == "Saved"


def test_display_from_jwt_when_ext_empty():
    r = SimpleNamespace(
        ext={},
        tags=[],
        token=_jwt({"email": "from@jwt.com", "name": "JWT Name"}),
    )
    assert display_account_label(r) == "JWT Name"


def test_display_hint_when_i18next_not_jwt():
    r = SimpleNamespace(
        ext={},
        tags=[],
        token='i18nextLng%3D%22zh%22%7D',
    )
    assert "非 SSO" in display_account_label(r)


def test_non_sso_label_empty_for_plain_jwt_shape():
    assert non_sso_account_label_hint(_jwt({"sub": "x"})) == ""


def test_tag_email_prefix():
    r = SimpleNamespace(ext={}, tags=["email:tagged@x.ai"], token="garbage")
    assert display_account_label(r) == "tagged@x.ai"
