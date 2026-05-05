import os
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session
from database import get_db
from models import Setting, Proxy, AuditLog

router = APIRouter(prefix="/api/settings", tags=["settings"])


def _default_chat2api_env_path() -> str:
    return os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "webtoapi", ".env"))


CHAT2API_ENV = os.environ.get("CHAT2API_ENV_PATH") or _default_chat2api_env_path()

DEFAULT_SETTINGS = {
    "random_token": "true",
    "auto_kick_threshold": "5",
    "cooldown_minutes": "30",
    "auto_retest_dead": "true",
    "retest_model": "gpt-4o-mini",
    "gray_mode": "false",
    "gray_test_count": "3",
    "quota_gpt_image": "40",
    "quota_gemini_image": "50",
    "quota_gemini_video": "3",
    "grok2api_internal_base": "",
    "grok2api_admin_key": "",
    # Gemini 对外代理鉴权 key（首次启动自动生成）
    "gemini_outbound_key": "",
    # Gemini 对外公网 URL（留空则用请求 Host 头自动推断）
    "gemini_outbound_base_url": "",
}


def ensure_defaults(db: Session):
    import secrets
    for key, val in DEFAULT_SETTINGS.items():
        if not db.query(Setting).filter(Setting.key == key).first():
            if key == "gemini_outbound_key" and not val:
                val = "gm_" + secrets.token_urlsafe(32)
            db.add(Setting(key=key, value=val))
    row = db.query(Setting).filter(Setting.key == "gemini_outbound_key").first()
    if row and not (row.value or "").strip():
        row.value = "gm_" + secrets.token_urlsafe(32)
    db.commit()


@router.get("")
def get_settings(db: Session = Depends(get_db)):
    ensure_defaults(db)
    rows = db.query(Setting).all()
    return {r.key: r.value for r in rows}


@router.post("")
async def save_settings(request: Request, db: Session = Depends(get_db)):
    body = await request.json()
    for key, val in body.items():
        row = db.query(Setting).filter(Setting.key == key).first()
        if row:
            row.value = str(val)
        else:
            db.add(Setting(key=key, value=str(val)))
    db.commit()

    # Sync rotation strategy to chat2api .env
    if "random_token" in body:
        _sync_env("RANDOM_TOKEN", "true" if str(body["random_token"]).lower() in ("true", "1") else "false")

    log = AuditLog(action="save_settings", detail=str(body))
    db.add(log)
    db.commit()
    return {"ok": True}


def _sync_env(key: str, value: str):
    if not os.path.exists(CHAT2API_ENV):
        return
    with open(CHAT2API_ENV, "r", encoding="utf-8") as f:
        lines = f.readlines()
    new_lines = []
    found = False
    for line in lines:
        if line.startswith(f"{key}="):
            new_lines.append(f"{key}={value}\n")
            found = True
        else:
            new_lines.append(line)
    if not found:
        new_lines.append(f"{key}={value}\n")
    with open(CHAT2API_ENV, "w", encoding="utf-8") as f:
        f.writelines(new_lines)


# --- Proxy management ---

@router.get("/proxies")
def list_proxies(db: Session = Depends(get_db)):
    proxies = db.query(Proxy).all()
    return [{"id": p.id, "name": p.name, "url": p.url, "enabled": p.enabled} for p in proxies]


@router.post("/proxies")
async def add_proxy(request: Request, db: Session = Depends(get_db)):
    body = await request.json()
    p = Proxy(name=body.get("name", ""), url=body["url"], enabled=True)
    db.add(p)
    db.commit()
    log = AuditLog(action="add_proxy", detail=body["url"])
    db.add(log)
    db.commit()
    return {"id": p.id}


@router.delete("/proxies/{proxy_id}")
def delete_proxy(proxy_id: int, db: Session = Depends(get_db)):
    p = db.query(Proxy).filter(Proxy.id == proxy_id).first()
    if p:
        db.delete(p)
        db.commit()
    return {"ok": True}


@router.patch("/proxies/{proxy_id}")
async def toggle_proxy(proxy_id: int, request: Request, db: Session = Depends(get_db)):
    body = await request.json()
    p = db.query(Proxy).filter(Proxy.id == proxy_id).first()
    if p:
        p.enabled = body.get("enabled", p.enabled)
        db.commit()
    return {"ok": True}
