"""后台 admin API: 生成激活码 / 列码 / 查用户 / 调整余额 / dashboard / 平台&模型 CRUD / 同步上游模型 / 购买地址配置"""
import json
import logging
import secrets
import string
from datetime import date, datetime, timedelta
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Body, Query, Header as FHeader
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from sqlalchemy import func, desc

from ..config import settings
from ..db import get_db
from ..models import (
    AdminUser, ActivationCode, UserPlatformBalance, BalanceTransaction,
    UsageLog, Platform, ModelPricing, UserProfile, SystemConfig
)
from ..services.quota import get_balance_row

log = logging.getLogger("admin")

router = APIRouter()

CHARSET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # 去掉 0/O/I/1


async def admin_auth(authorization: Optional[str] = FHeader(default=None), db: Session = Depends(get_db)) -> AdminUser:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Missing admin token")
    token = authorization[7:].strip()
    u = db.query(AdminUser).filter(AdminUser.api_token == token).first()
    if not u:
        raise HTTPException(401, "Invalid admin token")
    return u


def gen_code(platform: str, segments: int = 4, segment_len: int = 4) -> str:
    parts = []
    for _ in range(segments):
        parts.append("".join(secrets.choice(CHARSET) for _ in range(segment_len)))
    return f"{platform.upper()}-{'-'.join(parts)}"


@router.post("/admin/codes/batch")
async def batch_generate_codes(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    """生成 N 张通用激活码 (UNIV-...). 用户兑换时自选平台 (一码绑定一个平台后不可换)."""
    amount_cents = int(payload.get("amount_cents", 0))
    count = int(payload.get("count", 0))
    note = payload.get("note") or ""

    if amount_cents <= 0:
        raise HTTPException(400, "amount_cents must be > 0")
    if count <= 0 or count > 5000:
        raise HTTPException(400, "count must be 1..5000")

    batch_id = f"b_{secrets.token_hex(4)}"
    codes = []
    for _ in range(count):
        code = gen_code("UNIV")
        while db.query(ActivationCode).filter(ActivationCode.code == code).first():
            code = gen_code("UNIV")
        ac = ActivationCode(
            code=code,
            platform=None,
            amount_cents=amount_cents,
            batch_id=batch_id, batch_note=note,
        )
        db.add(ac)
        codes.append(code)
    db.commit()
    return {
        "batch_id": batch_id,
        "count": len(codes),
        "codes": codes,
        "universal": True,
    }


@router.get("/admin/codes")
async def list_codes(
    platform: Optional[str] = None,
    status: Optional[str] = None,
    batch_id: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    q = db.query(ActivationCode)
    if platform == "_universal":
        q = q.filter(ActivationCode.platform.is_(None))
    elif platform:
        q = q.filter(ActivationCode.platform == platform)
    if status:
        q = q.filter(ActivationCode.status == status)
    if batch_id:
        q = q.filter(ActivationCode.batch_id == batch_id)
    total = q.count()
    rows = q.order_by(desc(ActivationCode.generated_at)).offset(offset).limit(min(limit, 500)).all()
    return {
        "total": total,
        "items": [{
            "code": r.code, "platform": r.platform, "amount_cents": r.amount_cents,
            "status": r.status, "used_by": r.used_by_user_id, "used_at": r.used_at.isoformat() if r.used_at else None,
            "batch_id": r.batch_id, "batch_note": r.batch_note,
            "generated_at": r.generated_at.isoformat() if r.generated_at else None,
        } for r in rows]
    }


@router.post("/admin/codes/{code}/revoke")
async def revoke_code(
    code: str,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    row = db.query(ActivationCode).filter(ActivationCode.code == code).first()
    if not row:
        raise HTTPException(404, "code not found")
    if row.status == "used":
        raise HTTPException(409, "code already used")
    row.status = "revoked"
    db.commit()
    return {"success": True, "code": code, "status": "revoked"}


@router.get("/admin/users")
async def list_users(
    q: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    """聚合每用户余额信息 + email (从 user_profiles 缓存)。
    搜索 q 支持: user_id 模糊 / email 模糊 (any match)。
    """
    # 先 outer join user_profiles 拿 email + 聚合余额
    query = db.query(
        UserPlatformBalance.user_id,
        func.sum(UserPlatformBalance.balance_cents),
        func.sum(UserPlatformBalance.total_recharged_cents),
        func.sum(UserPlatformBalance.total_spent_cents),
        func.max(UserPlatformBalance.updated_at),
        func.max(UserProfile.email),
    ).outerjoin(
        UserProfile, UserProfile.user_id == UserPlatformBalance.user_id
    ).group_by(UserPlatformBalance.user_id)

    if q:
        like = f"%{q}%"
        query = query.filter(
            (UserPlatformBalance.user_id.like(like)) |
            (UserProfile.email.like(like))
        )

    total = query.count()
    rows = query.order_by(desc(func.max(UserPlatformBalance.updated_at))).offset(offset).limit(limit).all()
    return {
        "total": total,
        "items": [{
            "user_id": r[0],
            "balance_cents": int(r[1] or 0),
            "total_recharged_cents": int(r[2] or 0),
            "total_spent_cents": int(r[3] or 0),
            "last_active": r[4].isoformat() if r[4] else None,
            "email": r[5],
        } for r in rows]
    }


@router.get("/admin/users/{user_id}")
async def user_detail(
    user_id: str,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    bals = db.query(UserPlatformBalance).filter(UserPlatformBalance.user_id == user_id).all()
    if not bals:
        raise HTTPException(404, "user not found")
    profile = db.query(UserProfile).filter(UserProfile.user_id == user_id).first()
    txns = db.query(BalanceTransaction).filter(
        BalanceTransaction.user_id == user_id
    ).order_by(desc(BalanceTransaction.created_at)).limit(50).all()
    return {
        "user_id": user_id,
        "email": profile.email if profile else None,
        "last_seen_at": profile.last_seen_at.isoformat() if (profile and profile.last_seen_at) else None,
        "balances": [{
            "platform": b.platform, "balance_cents": b.balance_cents,
            "last_daily_charge_date": b.last_daily_charge_date.isoformat() if b.last_daily_charge_date else None,
            "total_recharged_cents": b.total_recharged_cents,
            "total_spent_cents": b.total_spent_cents,
        } for b in bals],
        "recent_transactions": [{
            "id": t.id, "platform": t.platform, "amount_cents": t.amount_cents,
            "type": t.type, "balance_after_cents": t.balance_after_cents,
            "note": t.note, "created_at": t.created_at.isoformat() if t.created_at else None,
        } for t in txns]
    }


@router.post("/admin/users/{user_id}/adjust")
async def adjust_balance(
    user_id: str,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    """手动调整某用户某平台的余额"""
    platform = payload.get("platform")
    amount_cents = int(payload.get("amount_cents", 0))
    note = payload.get("note") or "admin adjust"

    if not platform:
        raise HTTPException(400, "platform required")
    if amount_cents == 0:
        raise HTTPException(400, "amount_cents cannot be 0")

    bal = get_balance_row(db, user_id, platform)
    bal.balance_cents += amount_cents
    if amount_cents > 0:
        bal.total_recharged_cents += amount_cents
    db.add(BalanceTransaction(
        user_id=user_id, platform=platform,
        amount_cents=amount_cents, type="admin_adjust",
        balance_after_cents=bal.balance_cents,
        note=f"by={admin.username}: {note}",
    ))
    db.commit()
    return {"success": True, "balance_after_cents": bal.balance_cents}


@router.get("/admin/dashboard")
async def dashboard(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    today = date.today()
    yesterday = today - timedelta(days=1)

    today_redeem = db.query(func.coalesce(func.sum(BalanceTransaction.amount_cents), 0)).filter(
        BalanceTransaction.type == "redeem",
        func.date(BalanceTransaction.created_at) == today,
    ).scalar()

    today_calls = db.query(func.count(UsageLog.id)).filter(
        UsageLog.date == today
    ).scalar()

    total_balance = db.query(func.coalesce(func.sum(UserPlatformBalance.balance_cents), 0)).scalar()

    by_platform = db.query(
        UsageLog.platform, UsageLog.type, func.count(UsageLog.id)
    ).filter(UsageLog.date == today).group_by(UsageLog.platform, UsageLog.type).all()

    return {
        "today": today.isoformat(),
        "today_redeem_cents": int(today_redeem or 0),
        "today_calls": int(today_calls or 0),
        "outstanding_balance_cents": int(total_balance or 0),
        "today_by_platform": [{
            "platform": p, "type": t, "count": int(c)
        } for p, t, c in by_platform],
    }


@router.post("/admin/cron/run-daily-charge")
async def manual_daily_charge(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    from ..tasks.daily_charge import run_daily_charge
    result = run_daily_charge(db)
    db.commit()
    return result


# ============================================================
# Platforms CRUD
# ============================================================

def _platform_to_dict(p: Platform, model_count: int = 0) -> dict:
    return {
        "code": p.code,
        "display_name": p.display_name,
        "monthly_price_cents": p.monthly_price_cents,
        "daily_cost_cents": p.daily_cost_cents,
        "daily_image_limit": p.daily_image_limit,
        "daily_video_limit": p.daily_video_limit,
        "overage_text_cents": p.overage_text_cents,
        "overage_image_cents": p.overage_image_cents,
        "overage_video_cents": p.overage_video_cents,
        "enabled": bool(p.enabled),
        "sort_order": p.sort_order,
        # 直连上游 (空 = 走 newapi)
        "upstream_url": p.upstream_url or "",
        "upstream_key_set": bool(p.upstream_key),  # 不返明文, 只标"已配/未配"
        "model_count": model_count,
    }


@router.get("/admin/platforms")
async def admin_list_platforms(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    rows = db.query(Platform).order_by(Platform.sort_order, Platform.code).all()
    counts = dict(
        db.query(ModelPricing.platform_code, func.count(ModelPricing.model_code))
        .group_by(ModelPricing.platform_code).all()
    )
    return {
        "platforms": [_platform_to_dict(p, counts.get(p.code, 0)) for p in rows]
    }


_PLAT_FIELDS = {
    "display_name", "monthly_price_cents", "daily_cost_cents",
    "daily_image_limit", "daily_video_limit",
    "overage_text_cents", "overage_image_cents", "overage_video_cents",
    "enabled", "sort_order",
    "upstream_url", "upstream_key",   # 直连上游配置 (后者只在传值时更新)
}


@router.post("/admin/platforms")
async def admin_create_platform(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    code = (payload.get("code") or "").strip()
    if not code or len(code) > 32:
        raise HTTPException(400, "code 必填, 最长 32 字符")
    if db.query(Platform).filter(Platform.code == code).first():
        raise HTTPException(409, f"平台 {code} 已存在")
    p = Platform(
        code=code,
        display_name=payload.get("display_name") or code,
        monthly_price_cents=int(payload.get("monthly_price_cents") or 0),
        daily_cost_cents=int(payload.get("daily_cost_cents") or 0),
        daily_image_limit=int(payload.get("daily_image_limit") or 0),
        daily_video_limit=int(payload.get("daily_video_limit") or 0),
        overage_text_cents=payload.get("overage_text_cents"),
        overage_image_cents=payload.get("overage_image_cents"),
        overage_video_cents=payload.get("overage_video_cents"),
        enabled=bool(payload.get("enabled", True)),
        sort_order=int(payload.get("sort_order") or 0),
        upstream_url=(payload.get("upstream_url") or "").strip() or None,
        upstream_key=(payload.get("upstream_key") or "").strip() or None,
    )
    db.add(p)
    db.commit()
    return {"success": True, "platform": _platform_to_dict(p)}


@router.put("/admin/platforms/{code}")
async def admin_update_platform(
    code: str,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    p = db.query(Platform).filter(Platform.code == code).first()
    if not p:
        raise HTTPException(404, f"平台 {code} 不存在")
    for k, v in payload.items():
        if k not in _PLAT_FIELDS:
            continue
        if k in ("monthly_price_cents", "daily_cost_cents",
                 "daily_image_limit", "daily_video_limit", "sort_order"):
            v = int(v or 0)
        elif k in ("overage_text_cents", "overage_image_cents", "overage_video_cents"):
            v = None if v in (None, "", "null") else int(v)
        elif k == "enabled":
            v = bool(v)
        elif k in ("upstream_url", "upstream_key"):
            # upstream_key 留空 = 不改 (保留旧值); upstream_url 留空 = 清空 (回到走 newapi)
            v = (str(v).strip() if v is not None else "")
            if k == "upstream_key" and v == "":
                continue                              # 留空跳过 (兼容前端 placeholder "已设")
            # ★ upstream_url 格式校验: 必须是 http(s):// 开头, 否则拒绝 (防误填导致 502)
            if k == "upstream_url" and v and not (v.startswith("http://") or v.startswith("https://")):
                raise HTTPException(400, f"upstream_url 必须以 http:// 或 https:// 开头, 收到: {v!r}. 留空 = 走 newapi")
            v = v or None
        setattr(p, k, v)
    db.commit()
    return {"success": True, "platform": _platform_to_dict(p)}


@router.delete("/admin/platforms/{code}")
async def admin_delete_platform(
    code: str,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    p = db.query(Platform).filter(Platform.code == code).first()
    if not p:
        raise HTTPException(404, f"平台 {code} 不存在")
    # 安全检查: 已有用户余额则禁止删 (避免孤儿数据)
    has_balance = db.query(UserPlatformBalance).filter(
        UserPlatformBalance.platform == code,
        UserPlatformBalance.balance_cents > 0,
    ).first()
    if has_balance:
        raise HTTPException(409, f"平台 {code} 仍有用户持有余额, 不能删除. 先把余额清零或迁移再试.")
    db.delete(p)
    db.commit()
    return {"success": True}


# ============================================================
# Models CRUD
# ============================================================

def _model_to_dict(m: ModelPricing) -> dict:
    return {
        "model_code": m.model_code,
        "platform_code": m.platform_code,
        "type": m.type,
        "display_name": m.display_name,
        "daily_text_limit": m.daily_text_limit,
        "enabled": bool(m.enabled),
        "sort_order": m.sort_order,
    }


@router.get("/admin/models")
async def admin_list_models(
    platform: Optional[str] = None,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    q = db.query(ModelPricing)
    if platform == "_unassigned":
        q = q.filter(ModelPricing.platform_code.is_(None))
    elif platform:
        q = q.filter(ModelPricing.platform_code == platform)
    rows = q.order_by(
        ModelPricing.platform_code.asc(),
        ModelPricing.sort_order.asc(),
        ModelPricing.model_code.asc(),
    ).all()
    return {"models": [_model_to_dict(m) for m in rows]}


_MODEL_FIELDS = {"platform_code", "type", "display_name",
                 "daily_text_limit", "enabled", "sort_order"}
_VALID_TYPES = {"text", "image", "video", "audio"}


@router.post("/admin/models")
async def admin_create_model(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    mc = (payload.get("model_code") or "").strip()
    if not mc or len(mc) > 128:
        raise HTTPException(400, "model_code 必填, 最长 128 字符")
    if db.query(ModelPricing).filter(ModelPricing.model_code == mc).first():
        raise HTTPException(409, f"模型 {mc} 已存在")
    type_ = payload.get("type") or "text"
    if type_ not in _VALID_TYPES:
        raise HTTPException(400, f"type 必须是 {_VALID_TYPES} 之一")
    pcode = payload.get("platform_code") or None
    if pcode and not db.query(Platform).filter(Platform.code == pcode).first():
        raise HTTPException(400, f"平台 {pcode} 不存在")
    m = ModelPricing(
        model_code=mc,
        platform_code=pcode,
        type=type_,
        display_name=payload.get("display_name"),
        daily_text_limit=payload.get("daily_text_limit"),
        enabled=bool(payload.get("enabled", False)),
        sort_order=int(payload.get("sort_order") or 0),
    )
    db.add(m)
    db.commit()
    return {"success": True, "model": _model_to_dict(m)}


@router.put("/admin/models/{model_code:path}")
async def admin_update_model(
    model_code: str,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    m = db.query(ModelPricing).filter(ModelPricing.model_code == model_code).first()
    if not m:
        raise HTTPException(404, f"模型 {model_code} 不存在")
    for k, v in payload.items():
        if k not in _MODEL_FIELDS:
            continue
        if k == "platform_code":
            v = (v or None) or None
            if v and not db.query(Platform).filter(Platform.code == v).first():
                raise HTTPException(400, f"平台 {v} 不存在")
        elif k == "type":
            if v not in _VALID_TYPES:
                raise HTTPException(400, f"type 必须是 {_VALID_TYPES} 之一")
        elif k == "daily_text_limit":
            v = None if v in (None, "", "null") else int(v)
        elif k == "sort_order":
            v = int(v or 0)
        elif k == "enabled":
            v = bool(v)
        setattr(m, k, v)
    db.commit()
    return {"success": True, "model": _model_to_dict(m)}


@router.delete("/admin/models/{model_code:path}")
async def admin_delete_model(
    model_code: str,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    m = db.query(ModelPricing).filter(ModelPricing.model_code == model_code).first()
    if not m:
        raise HTTPException(404, f"模型 {model_code} 不存在")
    db.delete(m)
    db.commit()
    return {"success": True}


# ============================================================
# Sync from upstream newapi /v1/models
# ============================================================

@router.post("/admin/models/sync")
async def admin_sync_models(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    """
    调上游 newapi /v1/models 拉所有可用模型.
    新模型 → INSERT (platform_code=NULL, type=text, enabled=False), admin 后续指派平台/类型.
    已存在的模型 → 不动 (不覆盖人工设置).
    """
    if not settings.newapi_master_key:
        raise HTTPException(400, "未配置 NEWAPI_MASTER_KEY, 无法同步")

    url = settings.newapi_base_url.rstrip("/") + "/v1/models"
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get(url, headers={"Authorization": f"Bearer {settings.newapi_master_key}"})
    except httpx.RequestError as e:
        raise HTTPException(502, f"newapi 不可达: {e}")

    if r.status_code != 200:
        raise HTTPException(502, f"newapi 返回 {r.status_code}: {r.text[:200]}")

    try:
        data = r.json()
    except Exception:
        raise HTTPException(502, "newapi 返回非 JSON")

    models = data.get("data") or []
    if not isinstance(models, list):
        raise HTTPException(502, "newapi 返回 data 不是数组")

    existing = {row.model_code for row in db.query(ModelPricing.model_code).all()}
    added = []
    for m in models:
        mc = (m.get("id") or "").strip() if isinstance(m, dict) else str(m or "").strip()
        if not mc or mc in existing:
            continue
        if len(mc) > 128:
            log.warning("skip model with too long id: %s", mc[:50])
            continue
        db.add(ModelPricing(
            model_code=mc,
            platform_code=None,  # 待 admin 指派
            type="text",         # 默认 text, admin 改
            display_name=mc,
            daily_text_limit=None,
            enabled=False,       # 默认禁用
            sort_order=0,
        ))
        added.append(mc)
    db.commit()
    return {
        "upstream_total": len(models),
        "added_count": len(added),
        "added": added[:200],  # 防 payload 爆
        "existing_count": len(existing),
    }


# ============================================================
# 购买地址 (system_config 里存 JSON)
# ============================================================

PURCHASE_LINKS_KEY = "purchase_links"


def _load_purchase_links(db: Session) -> list:
    row = db.query(SystemConfig).filter(SystemConfig.config_key == PURCHASE_LINKS_KEY).first()
    if not row or not row.config_value:
        return []
    try:
        v = json.loads(row.config_value)
        if isinstance(v, list):
            return [x for x in v if isinstance(x, dict) and x.get("name") and x.get("url")]
    except Exception:
        log.exception("purchase_links JSON decode failed")
    return []


@router.get("/admin/purchase-links")
async def admin_get_purchase_links(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    return {"links": _load_purchase_links(db)}


@router.put("/admin/purchase-links")
async def admin_put_purchase_links(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(admin_auth),
):
    """整体覆盖: payload = {"links": [{"name":"...","url":"https://..."}, ...]}"""
    raw = payload.get("links")
    if not isinstance(raw, list):
        raise HTTPException(400, "links 必须是数组")
    cleaned = []
    for it in raw:
        if not isinstance(it, dict):
            continue
        name = (it.get("name") or "").strip()
        url = (it.get("url") or "").strip()
        if not name or not url:
            continue
        if len(name) > 64 or len(url) > 500:
            raise HTTPException(400, "name<=64, url<=500")
        if not (url.startswith("http://") or url.startswith("https://")):
            raise HTTPException(400, f"url 必须 http:// 或 https:// 开头: {url[:60]}")
        cleaned.append({"name": name, "url": url})

    val = json.dumps(cleaned, ensure_ascii=False)
    row = db.query(SystemConfig).filter(SystemConfig.config_key == PURCHASE_LINKS_KEY).first()
    if row:
        row.config_value = val
    else:
        db.add(SystemConfig(config_key=PURCHASE_LINKS_KEY, config_value=val))
    db.commit()
    return {"links": cleaned}
