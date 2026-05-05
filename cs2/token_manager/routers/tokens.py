import os
import json
from datetime import datetime
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session
from database import get_db
from models import Token, AuditLog
from services.sync import mask_token, write_back_to_files
from services.jwt_decode import decode_gpt_jwt, format_exp

router = APIRouter(prefix="/api/tokens", tags=["tokens"])


def _extract_gpt_account(raw_token: str) -> tuple[Optional[str], dict]:
    """Return (email_or_None, meta_dict) for a GPT token. Safe for refresh tokens."""
    info = decode_gpt_jwt(raw_token) or {}
    email = info.get("email") if info else None
    meta = {
        "plan": info.get("plan") if info else None,
        "user_id": info.get("user_id") if info else None,
        "exp_ts": info.get("exp_ts") if info else None,
    }
    return email, meta


def normalize_token_input(raw: str) -> str:
    """
    Normalize user input token.
    - If raw is a JSON session blob, extract accessToken.
    - Otherwise keep original text.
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


def get_settings_dict(db: Session) -> dict:
    from models import Setting
    rows = db.query(Setting).all()
    return {r.key: r.value for r in rows}


@router.get("")
def list_tokens(
    status: Optional[str] = None,
    provider: Optional[str] = None,
    group_name: Optional[str] = None,
    q: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
    db: Session = Depends(get_db),
):
    query = db.query(Token)
    if status and status != "all":
        query = query.filter(Token.status == status)
    if provider:
        query = query.filter(Token.provider == provider)
    if group_name:
        query = query.filter(Token.group_name == group_name)
    if q:
        query = query.filter(Token.display_token.contains(q))
    total = query.count()
    tokens = query.order_by(Token.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [_token_to_dict(t) for t in tokens],
    }


@router.get("/stats")
def get_stats(db: Session = Depends(get_db)):
    total = db.query(Token).count()
    active = db.query(Token).filter(Token.status == "active").count()
    dead = db.query(Token).filter(Token.status == "dead").count()
    cooldown = db.query(Token).filter(Token.status == "cooldown").count()
    disabled = db.query(Token).filter(Token.status == "disabled").count()
    return {
        "total": total,
        "active": active,
        "dead": dead,
        "cooldown": cooldown,
        "disabled": disabled,
    }


@router.post("")
async def add_tokens(request: Request, db: Session = Depends(get_db)):
    body = await request.json()
    raw_list = body.get("tokens", "")
    provider = body.get("provider", "gpt")
    group_name = body.get("group_name", "default")
    proxy_url = body.get("proxy_url", None)
    gray_mode = body.get("gray_mode", False)

    lines = [t.strip() for t in raw_list.strip().splitlines() if t.strip()]
    added, skipped = 0, 0
    for raw in lines:
        normalized = normalize_token_input(raw)
        if not normalized:
            skipped += 1
            continue
        existing = db.query(Token).filter(Token.raw_token == normalized).first()
        if existing:
            skipped += 1
            continue
        status = "active" if not gray_mode else "disabled"
        gray_passed = not gray_mode
        email = None
        if provider == "gpt":
            email, _ = _extract_gpt_account(normalized)
        t = Token(
            raw_token=normalized,
            display_token=mask_token(normalized),
            provider=provider,
            group_name=group_name,
            proxy_url=proxy_url,
            status=status,
            gray_passed=gray_passed,
            account_name=email,
        )
        db.add(t)
        added += 1

    db.commit()
    write_back_to_files(db)
    log = AuditLog(action="add", detail=f"新增 {added} 个 token，跳过 {skipped} 个重复")
    db.add(log)
    db.commit()
    return {"added": added, "skipped": skipped}


@router.post("/import")
async def import_file(
    file: UploadFile = File(...),
    provider: str = Form("gpt"),
    group_name: str = Form("default"),
    db: Session = Depends(get_db),
):
    content = await file.read()
    lines = [t.strip() for t in content.decode("utf-8").splitlines() if t.strip() and not t.startswith("#")]
    added, skipped = 0, 0
    for raw in lines:
        normalized = normalize_token_input(raw)
        if not normalized:
            skipped += 1
            continue
        existing = db.query(Token).filter(Token.raw_token == normalized).first()
        if existing:
            skipped += 1
            continue
        email = None
        if provider == "gpt":
            email, _ = _extract_gpt_account(normalized)
        t = Token(
            raw_token=normalized,
            display_token=mask_token(normalized),
            provider=provider,
            group_name=group_name,
            status="active",
            gray_passed=True,
            account_name=email,
        )
        db.add(t)
        added += 1
    db.commit()
    write_back_to_files(db)
    log = AuditLog(action="import_file", detail=f"文件导入 {added} 个，跳过 {skipped} 个")
    db.add(log)
    db.commit()
    return {"added": added, "skipped": skipped}


@router.patch("/{token_id}/status")
async def update_status(token_id: int, request: Request, db: Session = Depends(get_db)):
    body = await request.json()
    new_status = body.get("status")
    if new_status not in ("active", "dead", "cooldown", "disabled"):
        raise HTTPException(400, "invalid status")
    t = db.query(Token).filter(Token.id == token_id).first()
    if not t:
        raise HTTPException(404, "not found")
    old_status = t.status
    t.status = new_status
    if new_status == "active":
        t.cooldown_until = None
        t.fail_count = 0
    t.updated_at = datetime.utcnow()
    db.commit()
    write_back_to_files(db)
    log = AuditLog(action="status_change", target=t.display_token, detail=f"{old_status} -> {new_status}")
    db.add(log)
    db.commit()
    return {"ok": True}


@router.patch("/{token_id}")
async def update_token(token_id: int, request: Request, db: Session = Depends(get_db)):
    body = await request.json()
    t = db.query(Token).filter(Token.id == token_id).first()
    if not t:
        raise HTTPException(404, "not found")
    for field in ("group_name", "proxy_url", "weight", "provider"):
        if field in body:
            setattr(t, field, body[field])
    t.updated_at = datetime.utcnow()
    db.commit()
    log = AuditLog(action="edit", target=t.display_token, detail=str(body))
    db.add(log)
    db.commit()
    return {"ok": True}


@router.delete("/{token_id}")
def delete_token(token_id: int, db: Session = Depends(get_db)):
    t = db.query(Token).filter(Token.id == token_id).first()
    if not t:
        raise HTTPException(404, "not found")
    display = t.display_token
    db.delete(t)
    db.commit()
    write_back_to_files(db)
    log = AuditLog(action="delete", target=display)
    db.add(log)
    db.commit()
    return {"ok": True}


@router.post("/batch")
async def batch_action(request: Request, db: Session = Depends(get_db)):
    body = await request.json()
    ids = body.get("ids", [])
    action = body.get("action")
    if not ids or not action:
        raise HTTPException(400, "missing ids or action")
    tokens = db.query(Token).filter(Token.id.in_(ids)).all()
    count = 0
    for t in tokens:
        if action == "enable":
            t.status = "active"
            t.fail_count = 0
        elif action == "disable":
            t.status = "disabled"
        elif action == "delete":
            db.delete(t)
        count += 1
    db.commit()
    write_back_to_files(db)
    log = AuditLog(action=f"batch_{action}", detail=f"批量操作 {count} 个 token")
    db.add(log)
    db.commit()
    return {"count": count}


@router.post("/{token_id}/test")
async def test_single(token_id: int, request: Request, db: Session = Depends(get_db)):
    body = await request.json()
    model = body.get("model", "gpt-4o-mini")
    mode = body.get("mode", "quick")
    t = db.query(Token).filter(Token.id == token_id).first()
    if not t:
        raise HTTPException(404, "not found")
    from services.health import test_token, update_token_after_test
    # 把 token 绑定的代理通过 X-Proxy-Url header 透传给 chat2api (per-token 代理)
    result = await test_token(t.raw_token, model, mode=mode, proxy_url=t.proxy_url)
    result["model"] = model
    settings = get_settings_dict(db)
    update_token_after_test(db, t, result, settings)
    log = AuditLog(
        action="test",
        target=t.display_token,
        detail=f"model={model} mode={result.get('mode', mode)} success={result['success']}",
    )
    db.add(log)
    db.commit()
    return result


@router.get("/export")
def export_tokens(status: Optional[str] = None, db: Session = Depends(get_db)):
    query = db.query(Token)
    if status and status != "all":
        query = query.filter(Token.status == status)
    tokens = query.all()
    content = "\n".join(t.raw_token for t in tokens)
    return PlainTextResponse(content, headers={"Content-Disposition": "attachment; filename=tokens.txt"})


@router.post("/sync-files")
def sync_from_files(db: Session = Depends(get_db)):
    """Re-import from chat2api data files."""
    from services.sync import import_from_files
    imported = import_from_files(db)
    return {"imported": imported}


@router.get("/groups")
def list_groups(db: Session = Depends(get_db)):
    from sqlalchemy import distinct
    groups = db.query(distinct(Token.group_name)).all()
    return [g[0] for g in groups if g[0]]


@router.post("/backfill-accounts")
def backfill_accounts(db: Session = Depends(get_db)):
    """One-shot: populate ``account_name`` (email) for existing GPT tokens by
    decoding their JWT payload. Safe to re-run; only touches rows with no email.
    """
    updated = 0
    scanned = 0
    skipped = 0
    gpt_tokens = db.query(Token).filter(Token.provider == "gpt").all()
    for t in gpt_tokens:
        scanned += 1
        if t.account_name:
            continue
        email, _ = _extract_gpt_account(t.raw_token)
        if email:
            t.account_name = email
            t.updated_at = datetime.utcnow()
            updated += 1
        else:
            skipped += 1
    if updated:
        db.commit()
        log = AuditLog(action="backfill_accounts", detail=f"回填 {updated} 个邮箱")
        db.add(log)
        db.commit()
    return {"scanned": scanned, "updated": updated, "skipped": skipped}


def _token_to_dict(t: Token) -> dict:
    meta = {}
    if t.provider == "gpt":
        _, meta_raw = _extract_gpt_account(t.raw_token)
        meta = {
            "plan": meta_raw.get("plan"),
            "expires_at": format_exp(meta_raw.get("exp_ts")),
        }
    return {
        "id": t.id,
        "display_token": t.display_token,
        "provider": t.provider,
        "group_name": t.group_name,
        "status": t.status,
        "proxy_url": t.proxy_url,
        "weight": t.weight,
        "fail_count": t.fail_count,
        "last_error": t.last_error,
        "last_tested_at": t.last_tested_at.isoformat() if t.last_tested_at else None,
        "cooldown_until": t.cooldown_until.isoformat() if t.cooldown_until else None,
        "gray_passed": t.gray_passed,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
        "account_name": t.account_name,
        "meta": meta,
    }
