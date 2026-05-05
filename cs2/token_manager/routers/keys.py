"""对外 OpenAI 兼容入口的 API Key 管理.

外部调用方拿 sk-webapi-xxx + Base URL `https://webapi.tejiaapi.com/v1`,
鉴权通过后路由到 routers/proxy.py 的 token 池 + per-token 代理转发链.
"""
import os
import secrets
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from database import get_db
from models import ApiKey, AuditLog

router = APIRouter(prefix="/api/keys", tags=["api-keys"])


def _public_base() -> str:
    """对外可访问的 Base URL (用于 UI 展示 + 复制按钮)."""
    return (os.environ.get("PUBLIC_WEBAPI_BASE") or "https://webapi.tejiaapi.com").rstrip("/")


def _mask(k: str) -> str:
    return f"{k[:6]}...{k[-4:]}" if len(k) > 12 else k


@router.get("")
def list_keys(db: Session = Depends(get_db)):
    rows = db.query(ApiKey).order_by(ApiKey.id.desc()).all()
    return {
        "base_url": _public_base() + "/v1",
        "keys": [
            {
                "id": k.id,
                "key": k.key,           # admin 已登录, 直接返完整 key
                "key_masked": _mask(k.key),
                "name": k.name or "",
                "created_at": k.created_at.isoformat() if k.created_at else None,
                "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
                "use_count": k.use_count or 0,
            }
            for k in rows
        ],
    }


@router.post("")
async def create_key(request: Request, db: Session = Depends(get_db)):
    body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    name = (body.get("name") or "").strip() or "Untitled"
    # 32 字节 hex = 64 字符, sk-webapi- 前缀让用户一眼认出来源
    key = "sk-webapi-" + secrets.token_hex(32)
    row = ApiKey(key=key, name=name, created_at=datetime.utcnow(), use_count=0)
    db.add(row)
    db.commit()
    db.refresh(row)
    db.add(AuditLog(action="key_create", target=_mask(key), detail=f"name={name}"))
    db.commit()
    return {"ok": True, "id": row.id, "key": key, "name": name}


@router.delete("/{key_id}")
def delete_key(key_id: int, db: Session = Depends(get_db)):
    row = db.query(ApiKey).filter(ApiKey.id == key_id).first()
    if not row:
        raise HTTPException(404, "key not found")
    masked = _mask(row.key)
    db.delete(row)
    db.add(AuditLog(action="key_delete", target=masked))
    db.commit()
    return {"ok": True}


def authenticate_api_key(db: Session, raw_bearer: str) -> Optional[ApiKey]:
    """proxy.py 鉴权用. 验证通过 +1 use_count + 更新 last_used_at."""
    if not raw_bearer:
        return None
    row = db.query(ApiKey).filter(ApiKey.key == raw_bearer.strip()).first()
    if not row:
        return None
    row.use_count = (row.use_count or 0) + 1
    row.last_used_at = datetime.utcnow()
    db.commit()
    return row
