"""Parse ``sso`` from pasted JWT, ``sso=...``, or full ``Cookie`` header strings.

Kept separate from ``headers.py`` so identity helpers can import it without pulling
the full proxy stack (and optional heavy deps like ``loguru``).
"""


def extract_sso_cookie_token(raw: str) -> str:
    """Return the ``sso`` cookie value from a JWT, ``sso=...``, or full ``Cookie`` header string.

    Users often paste the entire browser cookie line; without this, ``sso`` and
    ``sso-rw`` would incorrectly be set to that whole string and Grok rejects or
    serves anonymous pages (no embedded profile JSON).
    """
    s = str(raw or "").strip()
    if not s:
        return ""
    if ";" in s or "sso=" in s.lower():
        for part in s.split(";"):
            p = part.strip()
            pl = p.lower()
            if pl.startswith("sso=") and not pl.startswith("sso-rw="):
                val = p.split("=", 1)[1].strip() if "=" in p else ""
                if val:
                    return val
    if s.lower().startswith("sso="):
        return s[4:].strip()
    return s
