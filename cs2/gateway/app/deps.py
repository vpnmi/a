"""依赖：身份验证 / Trust token 检查 / user_profile 缓存"""
import logging
import time
from typing import Optional, Tuple

from fastapi import Header, HTTPException, status, Depends
from sqlalchemy.orm import Session
from sqlalchemy import text

from .config import settings
from .db import get_db

log = logging.getLogger("deps")


def _extract_bearer(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip()


async def verify_trust_token(authorization: Optional[str] = Header(default=None)) -> None:
    """gateway 信任 token 检查 — OpenWebUI 必须带这个 token 才能调用代理。
    防止有人绕过 OpenWebUI 直接调 gateway 伪造用户 ID。"""
    if not settings.gateway_trust_token:
        return
    token = _extract_bearer(authorization)
    if token != settings.gateway_trust_token:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Invalid gateway token. OpenWebUI must use the configured GATEWAY_TRUST_TOKEN as Bearer.",
        )


# (email, last_flush_ts) — 进程内缓存, 避免每次请求都 hit DB.
# 同一进程见到同一 (user_id, email) 5 分钟内只刷一次 last_seen_at.
_PROFILE_CACHE: dict[str, Tuple[Optional[str], float]] = {}
_PROFILE_TTL = 300.0


def _upsert_user_profile(db: Session, user_id: str, email: Optional[str]) -> None:
    """轻量 upsert: 进程缓存命中且未过期则跳过, 否则 INSERT ... ON DUPLICATE KEY UPDATE."""
    now = time.time()
    cached = _PROFILE_CACHE.get(user_id)
    if cached and cached[0] == email and (now - cached[1]) < _PROFILE_TTL:
        return
    try:
        db.execute(
            text(
                "INSERT INTO user_profiles (user_id, email, last_seen_at, created_at) "
                "VALUES (:uid, :email, NOW(), NOW()) "
                "ON DUPLICATE KEY UPDATE "
                "  email = COALESCE(VALUES(email), email), "
                "  last_seen_at = NOW()"
            ),
            {"uid": user_id, "email": email},
        )
        db.commit()
        _PROFILE_CACHE[user_id] = (email, now)
    except Exception:
        db.rollback()
        log.exception("user_profiles upsert failed for %s", user_id)


async def get_current_user_id(
    user_id: Optional[str] = Header(default=None, alias="X-OpenWebUI-User-Id"),
    user_email: Optional[str] = Header(default=None, alias="X-OpenWebUI-User-Email"),
    db: Session = Depends(get_db),
) -> str:
    """从 OpenWebUI 注入的 header 拿用户 ID, 顺带把 email 缓存进 user_profiles 表"""
    if not user_id:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Missing X-OpenWebUI-User-Id header. Make sure OpenWebUI ENABLE_FORWARD_USER_INFO_HEADERS=true.",
        )
    _upsert_user_profile(db, user_id, user_email)
    return user_id


async def authed_user(
    _trust: None = Depends(verify_trust_token),
    user_id: str = Depends(get_current_user_id),
) -> str:
    return user_id
