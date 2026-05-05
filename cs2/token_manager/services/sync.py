"""Sync tokens between chat2api data files and SQLite."""
import os
import json
from datetime import datetime
from sqlalchemy.orm import Session

def _default_chat2api_data_dir() -> str:
    return os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "webtoapi", "data"))


CHAT2API_DIR = os.environ.get("CHAT2API_DATA_DIR") or _default_chat2api_data_dir()
TOKEN_FILE = os.path.join(CHAT2API_DIR, "token.txt")
ERROR_TOKEN_FILE = os.path.join(CHAT2API_DIR, "error_token.txt")


def mask_token(token: str) -> str:
    if len(token) <= 12:
        return token[:3] + "***"
    return token[:6] + "..." + token[-4:]


def normalize_token_input(raw: str) -> str:
    """
    Normalize token text from file/import:
    - session JSON blob -> extract accessToken
    - otherwise keep as-is
    """
    text = (raw or "").strip()
    if not text:
        return ""
    if text.startswith("{") and text.endswith("}"):
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                access_token = data.get("accessToken")
                if isinstance(access_token, str) and access_token.strip():
                    return access_token.strip()
        except Exception:
            pass
    return text


def import_from_files(db: Session):
    """Import tokens from chat2api data files into SQLite on startup."""
    from models import Token, AuditLog

    active_tokens = set()
    error_tokens = set()

    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, "r", encoding="utf-8") as f:
            for line in f:
                t = line.strip()
                if t and not t.startswith("#"):
                    normalized = normalize_token_input(t)
                    if normalized:
                        active_tokens.add(normalized)

    if os.path.exists(ERROR_TOKEN_FILE):
        with open(ERROR_TOKEN_FILE, "r", encoding="utf-8") as f:
            for line in f:
                t = line.strip()
                if t and not t.startswith("#"):
                    normalized = normalize_token_input(t)
                    if normalized:
                        error_tokens.add(normalized)

    imported = 0
    for raw in active_tokens:
        existing = db.query(Token).filter(Token.raw_token == raw).first()
        if not existing:
            token = Token(
                raw_token=raw,
                display_token=mask_token(raw),
                status="active",
                gray_passed=True,
            )
            db.add(token)
            imported += 1
        else:
            if existing.status == "dead" and raw not in error_tokens:
                existing.status = "active"

    for raw in error_tokens:
        existing = db.query(Token).filter(Token.raw_token == raw).first()
        if not existing:
            token = Token(
                raw_token=raw,
                display_token=mask_token(raw),
                status="dead",
                gray_passed=True,
            )
            db.add(token)
            imported += 1
        else:
            if existing.status == "active":
                existing.status = "dead"

    db.commit()
    if imported > 0:
        log = AuditLog(action="import", detail=f"从文件导入 {imported} 个 token")
        db.add(log)
        db.commit()
    return imported


def write_back_to_files(db: Session):
    """Write active tokens back to token.txt and dead tokens to error_token.txt."""
    from models import Token

    os.makedirs(CHAT2API_DIR, exist_ok=True)

    active = db.query(Token).filter(
        Token.status.in_(["active", "cooldown"]),
        Token.gray_passed == True
    ).all()

    dead = db.query(Token).filter(Token.status == "dead").all()

    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        for t in active:
            f.write(t.raw_token + "\n")

    with open(ERROR_TOKEN_FILE, "w", encoding="utf-8") as f:
        for t in dead:
            f.write(t.raw_token + "\n")
