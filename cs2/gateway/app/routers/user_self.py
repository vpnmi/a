"""
用户自助页的后端 API.

跟 /me /redeem (内网, 用 trust_token + X-OpenWebUI-User-Id 头) 不同,
这一组是给浏览器用的, 鉴权用:
  - /user/login: 用户输入 OpenWebUI 邮箱+密码, gateway 内部调 OpenWebUI signin,
                成功后给 gateway 自签的短期 session token (HMAC)
  - /user/me, /user/redeem, /user/transactions: 带这个 session token 来调
"""
import hmac
import hashlib
import time
from typing import Optional
from fastapi import APIRouter, Body, Depends, Header, HTTPException, status
from fastapi.responses import JSONResponse
import httpx
from sqlalchemy.orm import Session
from datetime import date
from sqlalchemy import func

from ..db import get_db
from ..config import settings
from ..models import (
    UserPlatformBalance, Platform, UsageLog, BalanceTransaction, ModelPricing
)
from ..services.redeem import redeem_code, RedeemError


router = APIRouter()


# ---------- Session token (HMAC over user_id:exp) ----------

def _session_secret() -> str:
    secret = settings.user_session_secret or settings.gateway_trust_token
    if not secret:
        raise HTTPException(500, "no session secret configured")
    return secret


def make_session(user_id: str) -> str:
    exp = int(time.time()) + settings.user_session_ttl_seconds
    msg = f"{user_id}|{exp}"
    sig = hmac.new(_session_secret().encode(), msg.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{user_id}|{exp}|{sig}"


def verify_session(token: Optional[str]) -> Optional[str]:
    if not token:
        return None
    try:
        user_id, exp_str, sig = token.split("|", 2)
        exp = int(exp_str)
        if exp < time.time():
            return None
        expected = hmac.new(_session_secret().encode(), f"{user_id}|{exp_str}".encode(), hashlib.sha256).hexdigest()[:32]
        if hmac.compare_digest(sig, expected):
            return user_id
    except Exception:
        return None
    return None


async def current_self_user(authorization: Optional[str] = Header(default=None)) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "missing session token")
    token = authorization[7:].strip()
    user_id = verify_session(token)
    if not user_id:
        raise HTTPException(401, "invalid or expired session")
    return user_id


# ---------- Endpoints ----------

@router.post("/user/login")
async def user_login(payload: dict = Body(...)):
    """用 OpenWebUI 邮箱+密码登录, 调 OpenWebUI signin 验证, 给我们自己的 session token."""
    email = (payload or {}).get("email", "").strip()
    password = (payload or {}).get("password", "")
    if not email or not password:
        raise HTTPException(400, "email and password required")

    url = settings.openwebui_url.rstrip("/") + "/api/v1/auths/signin"
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(url, json={"email": email, "password": password})
    except httpx.RequestError as e:
        raise HTTPException(502, f"openwebui unreachable: {e}")

    if r.status_code != 200:
        raise HTTPException(401, "邮箱或密码错误")

    try:
        data = r.json()
    except Exception:
        raise HTTPException(502, "openwebui returned invalid json")

    user_id = data.get("id")
    if not user_id:
        raise HTTPException(502, "openwebui response missing user id")

    return {
        "session_token": make_session(user_id),
        "user_id": user_id,
        "email": data.get("email", email),
        "name": data.get("name", ""),
        "ttl_seconds": settings.user_session_ttl_seconds,
    }


@router.post("/user/exchange_owui_token")
async def exchange_owui_token(payload: dict = Body(...)):
    """同源 SSO: 用 OpenWebUI JWT (chat 页 localStorage.token) 换 my session token.
    场景: chat.tejiaapi.com/my 的 my.html 启动时调, 用户从 chat 跳过来无感登录."""
    owui_token = (payload or {}).get("token", "").strip()
    if not owui_token:
        raise HTTPException(400, "token required")

    url = settings.openwebui_url.rstrip("/") + "/api/v1/auths/"
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(url, headers={"Authorization": f"Bearer {owui_token}"})
    except httpx.RequestError as e:
        raise HTTPException(502, f"openwebui unreachable: {e}")

    if r.status_code != 200:
        raise HTTPException(401, "OpenWebUI token 无效或过期")

    try:
        data = r.json()
    except Exception:
        raise HTTPException(502, "openwebui returned invalid json")

    user_id = data.get("id")
    if not user_id:
        raise HTTPException(502, "openwebui response missing user id")

    return {
        "session_token": make_session(user_id),
        "user_id": user_id,
        "email": data.get("email", ""),
        "name": data.get("name", ""),
        "ttl_seconds": settings.user_session_ttl_seconds,
    }


@router.post("/user/signup")
async def user_signup_with_code(payload: dict = Body(...), db: Session = Depends(get_db)):
    """
    一键注册: 邮箱+密码+姓名+激活码.
    流程:
      1. 锁定激活码 (FOR UPDATE), 校验未使用
      2. 调 OpenWebUI signup 创建用户
      3. 失败回滚, 不消耗激活码
      4. 成功后给该用户兑换激活码
      5. 返回 OpenWebUI 的 JWT 给前端 (前端存 localStorage + cookie 然后跳 chat 主页)
    """
    from datetime import datetime
    from ..models import ActivationCode, BalanceTransaction, Platform
    from ..services.quota import get_balance_row

    email = (payload or {}).get("email", "").strip().lower()
    password = (payload or {}).get("password", "")
    name = (payload or {}).get("name", "").strip()
    code = (payload or {}).get("code", "").strip().upper()
    chosen_platform = (payload or {}).get("platform")  # 通用码必传, 平台码忽略
    chosen_platform = (chosen_platform or "").strip().lower() or None

    if not all([email, password, name, code]):
        raise HTTPException(400, "邮箱、密码、姓名、激活码 都要填")
    if len(password) < 6:
        raise HTTPException(400, "密码至少 6 位")
    if "@" not in email:
        raise HTTPException(400, "邮箱格式不对")

    # 1. 锁码校验
    ac: ActivationCode = db.query(ActivationCode).filter(
        ActivationCode.code == code
    ).with_for_update().first()
    if not ac:
        raise HTTPException(404, "激活码不存在")
    if ac.status == "used":
        raise HTTPException(409, "激活码已被使用")
    if ac.status == "revoked":
        raise HTTPException(409, "激活码已作废")

    # 通用码必须指定平台; 平台码忽略用户传的 platform
    is_universal = ac.platform is None
    if is_universal:
        if not chosen_platform:
            raise HTTPException(400, "这是通用激活码, 必须指定要开通的平台 (URL 里带 /signup/<platform>/<code> 或在表单选)")
        p_obj = db.query(Platform).filter(Platform.code == chosen_platform).first()
        if not p_obj:
            raise HTTPException(400, f"平台 {chosen_platform} 不存在")
        if not p_obj.enabled:
            raise HTTPException(400, f"平台 {p_obj.display_name} 已停用")
        target_platform = chosen_platform
    else:
        target_platform = ac.platform

    # 2. 调 OpenWebUI signup
    url = settings.openwebui_url.rstrip("/") + "/api/v1/auths/signup"
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(url, json={
                "email": email,
                "password": password,
                "name": name,
                "profile_image_url": "/user.png",
            })
    except httpx.RequestError as e:
        db.rollback()
        raise HTTPException(502, f"openwebui unreachable: {e}")

    if r.status_code != 200:
        # 注册失败 (邮箱已存在 / 密码不合规等)
        db.rollback()
        try:
            err = r.json().get("detail", "注册失败")
        except Exception:
            err = "注册失败"
        raise HTTPException(r.status_code, f"OpenWebUI: {err}")

    try:
        ow = r.json()
    except Exception:
        db.rollback()
        raise HTTPException(502, "openwebui returned invalid json")

    user_id = ow.get("id")
    jwt = ow.get("token")
    if not user_id or not jwt:
        db.rollback()
        raise HTTPException(502, "openwebui response missing fields")

    # 3. 兑码: 标记 used + 加余额. 通用码绑定到用户选的平台.
    ac.status = "used"
    ac.used_by_user_id = user_id
    ac.used_at = datetime.utcnow()
    if is_universal:
        ac.platform = target_platform  # 一码绑定后不可换

    bal = get_balance_row(db, user_id, target_platform)
    bal.balance_cents += ac.amount_cents
    bal.total_recharged_cents += ac.amount_cents
    db.add(BalanceTransaction(
        user_id=user_id, platform=target_platform,
        amount_cents=ac.amount_cents, type="redeem",
        related_code=code, balance_after_cents=bal.balance_cents,
        note=f"signup redeem {code}" + (" [通用码]" if is_universal else ""),
    ))
    db.commit()

    # 4. 返回 OpenWebUI 的 JWT, 让前端写 localStorage 和 cookie
    return {
        "success": True,
        "token": jwt,
        "id": user_id,
        "email": email,
        "name": name,
        "redeemed": {
            "platform": target_platform,
            "amount_cents": ac.amount_cents,
            "balance_after_cents": bal.balance_cents,
            "was_universal": is_universal,
        },
    }


@router.get("/user/me")
async def user_self_me(
    user_id: str = Depends(current_self_user),
    db: Session = Depends(get_db),
):
    today = date.today()

    plats = db.query(Platform).filter(Platform.enabled == True).order_by(Platform.sort_order).all()

    bal_rows = db.query(UserPlatformBalance).filter(UserPlatformBalance.user_id == user_id).all()
    bal_map = {b.platform: b for b in bal_rows}

    usage_rows = db.query(UsageLog.platform, UsageLog.type, func.count(UsageLog.id)).filter(
        UsageLog.user_id == user_id, UsageLog.date == today, UsageLog.status == "success"
    ).group_by(UsageLog.platform, UsageLog.type).all()
    usage_map = {}
    for plat, typ, n in usage_rows:
        usage_map.setdefault(plat, {})[typ] = int(n)

    # 今日按 model_code 用量 (text 模型每个独立)
    model_usage_rows = db.query(UsageLog.model_code, func.count(UsageLog.id)).filter(
        UsageLog.user_id == user_id, UsageLog.date == today, UsageLog.status == "success",
        UsageLog.model_code.isnot(None),
    ).group_by(UsageLog.model_code).all()
    model_usage_map = {mc: int(n) for mc, n in model_usage_rows}

    all_models = db.query(ModelPricing).filter(
        ModelPricing.enabled == True, ModelPricing.platform_code.isnot(None),
    ).order_by(ModelPricing.sort_order, ModelPricing.model_code).all()

    out = []
    for p in plats:
        b = bal_map.get(p.code)
        balance_cents = b.balance_cents if b else 0
        days_left = (balance_cents // p.daily_cost_cents) if p.daily_cost_cents > 0 else 0
        plat_models = [m for m in all_models if m.platform_code == p.code]
        out.append({
            "platform": p.code,
            "display_name": p.display_name,
            "monthly_price_cents": p.monthly_price_cents,
            "daily_cost_cents": p.daily_cost_cents,
            "balance_cents": balance_cents,
            "days_left": days_left,
            "active_today": bool(b and b.last_daily_charge_date == today),
            "limits": {
                "image": p.daily_image_limit,
                "video": p.daily_video_limit,
            },
            "today_usage": {
                "text": usage_map.get(p.code, {}).get("text", 0),
                "image": usage_map.get(p.code, {}).get("image", 0),
                "video": usage_map.get(p.code, {}).get("video", 0),
            },
            "overage": {
                "text_cents": p.overage_text_cents,
                "image_cents": p.overage_image_cents,
                "video_cents": p.overage_video_cents,
            },
            "models": [{
                "model_code": m.model_code,
                "display_name": m.display_name or m.model_code,
                "type": m.type,
                "daily_text_limit": m.daily_text_limit,
                "today_used": model_usage_map.get(m.model_code, 0),
            } for m in plat_models],
        })
    return {"user_id": user_id, "platforms": out}


@router.post("/user/redeem")
async def user_self_redeem(
    payload: dict = Body(...),
    user_id: str = Depends(current_self_user),
    db: Session = Depends(get_db),
):
    code = (payload or {}).get("code", "")
    platform = (payload or {}).get("platform")  # 通用码必传, 平台绑定码忽略
    try:
        result = redeem_code(db, user_id, code, platform=platform)
        db.commit()
        return {"success": True, **result}
    except RedeemError as e:
        db.rollback()
        return JSONResponse(status_code=e.status_code,
            content={"error": {"code": e.code, "message": e.message}})


@router.get("/user/transactions")
async def user_self_transactions(
    user_id: str = Depends(current_self_user),
    db: Session = Depends(get_db),
    limit: int = 50,
):
    rows = db.query(BalanceTransaction).filter(
        BalanceTransaction.user_id == user_id
    ).order_by(BalanceTransaction.created_at.desc()).limit(min(limit, 200)).all()
    return {
        "items": [{
            "id": r.id,
            "platform": r.platform,
            "amount_cents": r.amount_cents,
            "type": r.type,
            "balance_after_cents": r.balance_after_cents,
            "note": r.note,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        } for r in rows]
    }


# ============================================================
# 给前端 (chat 站 OpenWebUI 注入的 JS) 用 — 拿当前用户激活的平台 list
# 用于 dropdown 过滤: 用户没激活的平台对应模型直接隐藏 (从所有外部连接合并的列表里).
# 鉴权宽松: 前端能伪造 user_id 显示更多模型 → 但实际调用 chat_completions 时 gateway 仍按
# user_id 检查余额, 选了没激活的模型 = "余额不足 请充值" 弹窗. 所以前端过滤纯 UX, 安全靠 gateway.
# ============================================================
@router.get("/user/activated-platforms")
async def user_self_activated_platforms(
    user_id: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """返回该 user_id 激活的平台 list (total_recharged_cents > 0).
    前端用法: GET /user/activated-platforms?user_id=<openwebui-user-id>
    返回: { "activated": ["gemini", "grok"], "all_enabled": ["gemini","grok","claude","openai"] }
    路径用 'activated-platforms' 而非 'platforms' 避开 user.py 已有端点 + nginx 公网映射冲突.
    """
    if not user_id:
        return {"activated": [], "all_enabled": []}
    activated = [
        upb.platform for upb in db.query(UserPlatformBalance.platform).filter(
            UserPlatformBalance.user_id == user_id,
            UserPlatformBalance.total_recharged_cents > 0,
        ).all()
    ]
    all_enabled = [p.code for p in db.query(Platform.code).filter(Platform.enabled == True).all()]
    return {
        "activated": sorted(set(activated)),
        "all_enabled": sorted(all_enabled),
    }
