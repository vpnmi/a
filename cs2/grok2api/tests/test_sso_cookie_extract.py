"""Tests for ``sso`` extraction from pasted cookie strings."""

from app.dataplane.reverse.protocol.sso_cookie_token import extract_sso_cookie_token


def test_extract_sso_from_full_cookie_header():
    raw = (
        "i18nextLng=zh; "
        "sso=eyJhbGciOiJIUzI1NiJ9.eyJzZXNzaW9uX2lkIjoiMDQwIn0.sig; "
        "sso-rw=eyJhbGciOiJIUzI1NiJ9.eyJzZXNzaW9uX2lkIjoiMDQwIn0.sig2"
    )
    assert extract_sso_cookie_token(raw) == "eyJhbGciOiJIUzI1NiJ9.eyJzZXNzaW9uX2lkIjoiMDQwIn0.sig"


def test_extract_sso_prefix_only():
    assert extract_sso_cookie_token("sso=abc.def.ghi") == "abc.def.ghi"


def test_extract_plain_jwt():
    assert extract_sso_cookie_token("aa.bb.cc") == "aa.bb.cc"
