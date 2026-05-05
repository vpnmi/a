"""
Smart quota-aware proxy layer.
NewAPI → POST /proxy/v1/chat/completions or /proxy/v1/images/generations
         → picks token with available quota
         → forwards to chat2api :5005
         → records usage / handles quota errors
"""
import json
import os
import time
from datetime import datetime, timezone, timedelta
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from database import get_db, SessionLocal
from models import Token, TokenQuota, AuditLog

router = APIRouter(prefix="/proxy", tags=["proxy"])


def _chat2api_base() -> str:
    return (os.environ.get("CHAT2API_BASE_URL") or "http://127.0.0.1:5005").rstrip("/")

# Error keywords that indicate quota exhaustion (check response body)
IMAGE_QUOTA_ERRORS = [
    "image generation limit",
    "rate limit",
    "too many requests",
    "quota exceeded",
    "maximum images",
]
VIDEO_QUOTA_ERRORS = [
    "video generation limit",
    "quota exceeded",
    "rate limit",
    "too many requests",
    "limit reached",
]


def today_cst() -> str:
    """Return today's date string in CST (UTC+8)."""
    return (datetime.now(timezone(timedelta(hours=8)))).strftime("%Y-%m-%d")


def get_settings(db: Session) -> dict:
    from models import Setting
    rows = db.query(Setting).all()
    return {r.key: r.value for r in rows}


def detect_feature(path: str, body: dict) -> Optional[str]:
    """Detect if this request is a quota-tracked feature."""
    model = body.get("model", "")
    # Image generation: explicit endpoint or dall-e model
    if "/images/generations" in path:
        return "gpt_image"
    if model in ("dall-e-3", "dall-e-2"):
        return "gpt_image"
    # Gemini video generation: model name contains video indicator
    if "video" in model.lower() or "veo" in model.lower():
        return "gemini_video"
    return None


def get_quota_limit(feature: str, settings: dict) -> int:
    defaults = {"gpt_image": 40, "gemini_video": 3}
    key = f"quota_{feature}"
    return int(settings.get(key, defaults.get(feature, 10)))


def get_or_create_quota(db: Session, token_id: int, display_token: str, feature: str, date: str) -> TokenQuota:
    q = db.query(TokenQuota).filter(
        TokenQuota.token_id == token_id,
        TokenQuota.feature == feature,
        TokenQuota.date == date,
    ).first()
    if not q:
        q = TokenQuota(token_id=token_id, display_token=display_token, feature=feature, date=date, used=0)
        db.add(q)
        db.commit()
        db.refresh(q)
    return q


def pick_token(db: Session, feature: str, limit: int, date: str) -> Optional[Token]:
    """Pick an active token that has quota remaining for this feature."""
    active_tokens = db.query(Token).filter(
        Token.status == "active",
        Token.gray_passed == True,
        Token.provider == ("gpt" if feature == "gpt_image" else "gemini"),
    ).order_by(Token.id).all()

    for token in active_tokens:
        quota = get_or_create_quota(db, token.id, token.display_token, feature, date)
        if not quota.exhausted and quota.used < limit:
            return token
    return None


def is_quota_error(feature: str, status_code: int, body_text: str) -> bool:
    """Check if response indicates quota exhaustion."""
    if status_code in (429, 403):
        keywords = IMAGE_QUOTA_ERRORS if feature == "gpt_image" else VIDEO_QUOTA_ERRORS
        body_lower = body_text.lower()
        return any(k in body_lower for k in keywords)
    return False


async def forward_request(raw_token: str, path: str, method: str, headers: dict, body_bytes: bytes,
                          proxy_url: str | None = None) -> httpx.Response:
    """Forward request to chat2api with the selected token.
    proxy_url: 如果非空, 通过 X-Proxy-Url 让 chat2api 用此代理调 chatgpt.com (per-token 代理).
    """
    url = _chat2api_base() + path
    forward_headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {raw_token}",
    }
    if proxy_url:
        forward_headers["X-Proxy-Url"] = proxy_url.strip()
    # Preserve stream/accept headers
    if "accept" in headers:
        forward_headers["accept"] = headers["accept"]

    async with httpx.AsyncClient(timeout=300) as client:
        return await client.request(method, url, headers=forward_headers, content=body_bytes)


async def handle_quota_request(request: Request, db: Session, path: str):
    """Main handler for quota-tracked requests."""
    settings = get_settings(db)
    body_bytes = await request.body()

    try:
        body = json.loads(body_bytes) if body_bytes else {}
    except Exception:
        body = {}

    feature = detect_feature(path, body)
    date = today_cst()

    # If not a quota-tracked feature, just forward with any active token
    if feature is None:
        token = db.query(Token).filter(Token.status == "active", Token.gray_passed == True).first()
        if not token:
            return Response(content=json.dumps({"error": "No available tokens"}), status_code=503)

        # 真流式: 用户传 stream=true 时, 用 client.stream() 边收边吐, 不等收齐
        # (之前 await client.request + iter([resp.content]) 是伪流式, chat2api 的 12 chunks
        # 在 token-manager 这一层被攒成 1 个大 chunk → 用户体感等 12 秒一次性出全文)
        if bool(body.get("stream")):
            url = _chat2api_base() + path
            fwd_headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token.raw_token}",
            }
            if token.proxy_url:
                fwd_headers["X-Proxy-Url"] = token.proxy_url.strip()
            if "accept" in request.headers:
                fwd_headers["accept"] = request.headers["accept"]

            async def _real_stream():
                async with httpx.AsyncClient(timeout=300) as client:
                    async with client.stream(request.method, url, headers=fwd_headers, content=body_bytes) as r:
                        async for chunk in r.aiter_raw():
                            if chunk:
                                yield chunk
            return StreamingResponse(_real_stream(), media_type="text/event-stream")

        resp = await forward_request(token.raw_token, path, request.method, dict(request.headers), body_bytes, proxy_url=token.proxy_url)
        return Response(content=resp.content, status_code=resp.status_code,
                        headers=dict(resp.headers))

    limit = get_quota_limit(feature, settings)
    max_retries = 5

    for attempt in range(max_retries):
        token = pick_token(db, feature, limit, date)
        if not token:
            return Response(
                content=json.dumps({"error": f"所有 token 今日 {feature} 配额已耗尽", "code": "quota_exhausted"}),
                status_code=429,
                media_type="application/json"
            )

        resp = await forward_request(token.raw_token, path, request.method, dict(request.headers), body_bytes, proxy_url=token.proxy_url)
        resp_text = resp.text

        if is_quota_error(feature, resp.status_code, resp_text):
            # Mark this token as exhausted for today
            quota = get_or_create_quota(db, token.id, token.display_token, feature, date)
            quota.exhausted = True
            quota.updated_at = datetime.utcnow()
            db.commit()
            log = AuditLog(
                action="quota_exhausted",
                target=token.display_token,
                detail=f"feature={feature} date={date} 触发错误兜底"
            )
            db.add(log)
            db.commit()
            continue  # retry with next token

        # Success or non-quota error: record usage
        if resp.status_code == 200:
            quota = get_or_create_quota(db, token.id, token.display_token, feature, date)
            quota.used += 1
            if quota.used >= limit:
                quota.exhausted = True
            quota.updated_at = datetime.utcnow()
            db.commit()

        # Check if streaming
        content_type = resp.headers.get("content-type", "")
        is_stream = body.get("stream", False) or "text/event-stream" in content_type

        if is_stream:
            return StreamingResponse(
                iter([resp.content]),
                status_code=resp.status_code,
                media_type="text/event-stream",
            )
        return Response(content=resp.content, status_code=resp.status_code, media_type="application/json")

    return Response(
        content=json.dumps({"error": "所有可用 token 均已尝试，请稍后重试"}),
        status_code=503,
        media_type="application/json"
    )


@router.api_route("/v1/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
async def proxy_v1(request: Request, path: str, db: Session = Depends(get_db)):
    """旧路径 /proxy/v1/* 保留 (无鉴权), 兼容 newapi 接入."""
    return await handle_quota_request(request, db, f"/v1/{path}")


# 对外 OpenAI 兼容入口: https://webapi.tejiaapi.com/v1/*
# 必须带 Authorization: Bearer sk-webapi-xxx, 否则 401.
# 这是 router 装饰器没法表达的, 必须挂在 app 顶级 — 在 app.py 里再做一遍 include.
public_v1_router = APIRouter(prefix="/v1", tags=["public-v1"])


# 必须先注册具体路径 (FastAPI 按复杂度匹配, 但显式声明在 catch-all 之前最稳).
# chat2api 生成的图片 URL 是 https://webapi.tejiaapi.com/v1/files/cache/{tok},
# 浏览器访问没 Bearer, 不能走鉴权. tok 是 secrets.token_urlsafe(12) 不可猜, 安全.
@public_v1_router.get("/files/cache/{tok}")
async def public_image_cache(tok: str):
    """Browser-facing image proxy: 反代到 chat2api 内网拿字节, 不鉴权."""
    upstream = _chat2api_base() + f"/v1/files/cache/{tok}"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(upstream)
    return Response(
        content=resp.content,
        status_code=resp.status_code,
        media_type=resp.headers.get("content-type") or "image/webp",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@public_v1_router.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
async def public_v1(request: Request, path: str, db: Session = Depends(get_db)):
    from routers.keys import authenticate_api_key
    auth = request.headers.get("authorization", "")
    bearer = auth.split(" ", 1)[1].strip() if auth.lower().startswith("bearer ") else ""
    api_key = authenticate_api_key(db, bearer)
    if not api_key:
        return Response(
            content=json.dumps({"error": {"message": "Invalid API key. 请去 https://webapi.tejiaapi.com 创建 sk-webapi-xxx key", "type": "invalid_request_error"}}),
            status_code=401, media_type="application/json"
        )
    return await handle_quota_request(request, db, f"/v1/{path}")


# --- Quota query API for UI ---

@router.get("/api/quota/today")
def quota_today(db: Session = Depends(get_db)):
    """Return today's quota usage for all tokens."""
    date = today_cst()
    settings = get_settings(db)
    rows = db.query(TokenQuota).filter(TokenQuota.date == date).all()
    result = {}
    for r in rows:
        key = f"{r.token_id}_{r.feature}"
        limit = get_quota_limit(r.feature, settings)
        result[key] = {
            "token_id": r.token_id,
            "display_token": r.display_token,
            "feature": r.feature,
            "used": r.used,
            "limit": limit,
            "remaining": max(0, limit - r.used),
            "exhausted": r.exhausted,
        }
    return list(result.values())
