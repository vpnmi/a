"""Grok2API 对接：健康检查、代理拉取 grok2api 管理端账号列表（需配置管理密钥）。"""
import os
import httpx
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from database import get_db
from models import Setting

router = APIRouter(prefix="/api/grok", tags=["grok"])


def _setting(db: Session, key: str, default: str = "") -> str:
    row = db.query(Setting).filter(Setting.key == key).first()
    return (row.value or default) if row else default


def grok_internal_base(db: Session) -> str:
    """5010 容器内访问 grok2api 的地址（Docker 用 http://grok2api:8000）。"""
    v = (_setting(db, "grok2api_internal_base") or "").strip()
    if v:
        return v.rstrip("/")
    return (os.environ.get("GROK2API_INTERNAL_BASE") or "http://127.0.0.1:8000").rstrip("/")


def grok_admin_key(db: Session) -> str:
    return (_setting(db, "grok2api_admin_key") or "").strip()


@router.get("/health")
async def grok_health_proxy(db: Session = Depends(get_db)):
    base = grok_internal_base(db)
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            r = await client.get(f"{base}/health")
        return {"ok": r.status_code == 200, "status_code": r.status_code, "base": base}
    except Exception as e:
        return {"ok": False, "error": str(e)[:200], "base": base}


@router.get("/accounts")
async def grok_list_accounts(db: Session = Depends(get_db)):
    key = grok_admin_key(db)
    if not key:
        return {"error": "请先在「设置」中填写 Grok2API 管理密钥（与 grok2api 的 app.app_key 一致，默认常为 grok2api）", "tokens": []}
    base = grok_internal_base(db)
    url = f"{base}/admin/api/tokens"
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.get(
                url,
                headers={"Authorization": f"Bearer {key}"},
            )
        if r.status_code != 200:
            return {"error": f"grok2api 返回 {r.status_code}: {r.text[:300]}", "tokens": []}
        data = r.json()
        tokens = data.get("tokens") if isinstance(data, dict) else None
        if tokens is None:
            return {"error": "响应格式异常", "tokens": []}
        return {"ok": True, "tokens": tokens, "base": base}
    except Exception as e:
        return {"error": str(e)[:300], "tokens": []}
