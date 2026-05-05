"""用户侧 API: /me  /redeem  /platforms  /purchase-links"""
import json
from datetime import date
from typing import List
from fastapi import APIRouter, Depends, Body
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from sqlalchemy import func

from ..db import get_db
from ..deps import authed_user
from ..models import (
    UserPlatformBalance, Platform, ModelPricing, UsageLog, BalanceTransaction,
    SystemConfig
)
from ..services.redeem import redeem_code, RedeemError

router = APIRouter()


@router.get("/me")
async def my_status(
    db: Session = Depends(get_db),
    user_id: str = Depends(authed_user),
):
    """返回我的所有平台余额、状态、今日用量。
    image/video 限额 = 平台共享池. text 限额 = 每模型独立 (在 models 列表里).
    """
    today = date.today()

    platforms: List[Platform] = db.query(Platform).filter(
        Platform.enabled == True
    ).order_by(Platform.sort_order).all()

    bal_rows = db.query(UserPlatformBalance).filter(
        UserPlatformBalance.user_id == user_id
    ).all()
    bal_map = {b.platform: b for b in bal_rows}

    # 今日用量按 platform + type 聚合 (image/video 池子用)
    usage_rows = db.query(
        UsageLog.platform, UsageLog.type, func.count(UsageLog.id)
    ).filter(
        UsageLog.user_id == user_id,
        UsageLog.date == today,
        UsageLog.status == "success",
    ).group_by(UsageLog.platform, UsageLog.type).all()
    usage_map: dict = {}
    for plat, typ, n in usage_rows:
        usage_map.setdefault(plat, {})[typ] = int(n)

    # 今日用量按 model_code 聚合 (text 模型每个独立)
    model_usage_rows = db.query(
        UsageLog.model_code, func.count(UsageLog.id)
    ).filter(
        UsageLog.user_id == user_id,
        UsageLog.date == today,
        UsageLog.status == "success",
        UsageLog.model_code.isnot(None),
    ).group_by(UsageLog.model_code).all()
    model_usage_map = {mc: int(n) for mc, n in model_usage_rows}

    # 拉所有 enabled 模型 (按平台分组用)
    all_models = db.query(ModelPricing).filter(
        ModelPricing.enabled == True,
        ModelPricing.platform_code.isnot(None),
    ).order_by(ModelPricing.sort_order, ModelPricing.model_code).all()

    out = []
    for p in platforms:
        b = bal_map.get(p.code)
        balance_cents = b.balance_cents if b else 0
        active = bool(b and b.last_daily_charge_date == today)
        days_left = balance_cents // p.daily_cost_cents if p.daily_cost_cents > 0 else 0
        u = usage_map.get(p.code, {})

        plat_models = [m for m in all_models if m.platform_code == p.code]
        models_payload = [{
            "model_code": m.model_code,
            "display_name": m.display_name or m.model_code,
            "type": m.type,
            "daily_text_limit": m.daily_text_limit,
            "today_used": model_usage_map.get(m.model_code, 0),
        } for m in plat_models]

        out.append({
            "platform": p.code,
            "display_name": p.display_name,
            "monthly_price_cents": p.monthly_price_cents,
            "daily_cost_cents": p.daily_cost_cents,
            "balance_cents": balance_cents,
            "days_left": days_left,
            "active_today": active,
            "limits": {
                "image": p.daily_image_limit,
                "video": p.daily_video_limit,
            },
            "today_usage": {
                "text": u.get("text", 0),
                "image": u.get("image", 0),
                "video": u.get("video", 0),
            },
            "overage": {
                "text_cents": p.overage_text_cents,
                "image_cents": p.overage_image_cents,
                "video_cents": p.overage_video_cents,
            },
            "models": models_payload,
        })
    return {"user_id": user_id, "platforms": out}


@router.post("/redeem")
async def redeem(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user_id: str = Depends(authed_user),
):
    code = (payload or {}).get("code", "")
    platform = (payload or {}).get("platform")  # 通用码用户必传, 平台码忽略
    try:
        result = redeem_code(db, user_id, code, platform=platform)
        db.commit()
        return {"success": True, **result}
    except RedeemError as e:
        db.rollback()
        return JSONResponse(status_code=e.status_code,
            content={"error": {"code": e.code, "message": e.message}})


@router.get("/me/transactions")
async def my_transactions(
    db: Session = Depends(get_db),
    user_id: str = Depends(authed_user),
    limit: int = 50,
):
    rows = db.query(BalanceTransaction).filter(
        BalanceTransaction.user_id == user_id
    ).order_by(BalanceTransaction.created_at.desc()).limit(min(limit, 200)).all()
    return {
        "items": [{
            "id": r.id, "platform": r.platform,
            "amount_cents": r.amount_cents, "type": r.type,
            "balance_after_cents": r.balance_after_cents,
            "note": r.note,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        } for r in rows]
    }


@router.get("/user/purchase-links")
async def public_purchase_links(db: Session = Depends(get_db)):
    """公开端点 — my 页面拉激活码购买地址.
    路径用 /user/ 前缀是为了走 chat.tejiaapi.com Apache 反代规则 (/user/* → gateway).
    """
    row = db.query(SystemConfig).filter(SystemConfig.config_key == "purchase_links").first()
    if not row or not row.config_value:
        return {"links": []}
    try:
        v = json.loads(row.config_value)
        if isinstance(v, list):
            return {"links": [x for x in v if isinstance(x, dict) and x.get("name") and x.get("url")]}
    except Exception:
        pass
    return {"links": []}


def _public_platforms_payload(db: Session) -> dict:
    rows = db.query(Platform).filter(Platform.enabled == True).order_by(Platform.sort_order).all()
    return {"platforms": [{
        "code": p.code,
        "display_name": p.display_name,
        "monthly_price_cents": p.monthly_price_cents,
        "daily_cost_cents": p.daily_cost_cents,
        "limits": {
            "image": p.daily_image_limit,
            "video": p.daily_video_limit,
        },
        "overage": {
            "text_cents": p.overage_text_cents,
            "image_cents": p.overage_image_cents,
            "video_cents": p.overage_video_cents,
        },
    } for p in rows]}


@router.get("/platforms")
async def public_platforms(db: Session = Depends(get_db)):
    """公开端点 — 任何人都能看价格表 (经 admin/api 反代)"""
    return _public_platforms_payload(db)


@router.get("/user/platforms")
async def public_platforms_user_alias(db: Session = Depends(get_db)):
    """同 /platforms, 但走 /user/* 路径以经 chat.tejiaapi.com Apache 反代规则.
    signup.html / my.html 会调这个."""
    return _public_platforms_payload(db)
