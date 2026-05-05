"""核心代理：/v1/chat/completions, /v1/models, /v1/images/generations"""
import json
import logging
import re
import time
import uuid
from typing import Optional
import httpx
from fastapi import APIRouter, Depends, Request, Response, HTTPException, status
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import authed_user
from ..services import quota as quota_svc
from ..services import newapi as newapi_svc
from ..services import upstream as upstream_svc
from ..models import ModelPricing, Platform, UserPlatformBalance


# grok2api 上游图片代理: 把 docker 内网 URL 改写成 chat.tejiaapi.com 可访问的相对路径
GROK_IMG_INTERNAL = re.compile(r"http://aizh-grok2api:8000/v1/v1/files/image\?id=([a-zA-Z0-9_-]+)")
GROK_IMG_REWRITE = "/v1/files/image?id=\\1"

# grok2api video_format=local_html 输出 `<video controls src="URL"></video>`,
# OpenWebUI HTMLToken 期望 `<video>URL</video>` (URL 在标签内容). 改写之.
# 同时把 SSE chunk 里的 JSON-escape 双引号 (\") 也考虑进去.
GROK_VIDEO_TAG = re.compile(
    r'<video[^>]*\\?"src\\?"="?([^"\\]+)\\?"?[^>]*>\s*</video>',
    re.IGNORECASE,
)


def _rewrite_video_tag(text: str) -> str:
    """把 grok2api 的 <video ... src="URL"></video> 改成 OpenWebUI 能识别的 block HTML.
    OpenWebUI HTMLToken.svelte 期望 URL 在 <video>...</video> 内容里 (不是 src 属性).
    marked.js 默认 <video> 不是 block-level tag, 必须包在 <div> 里才会当 block HTML token 处理.
    """
    # SSE 流里 JSON-escape 形式 (\" → ")
    out = re.sub(
        r'<video[^>]*\bsrc=\\"([^"\\]+)\\"[^>]*>\s*</video>',
        r'\\n\\n<div><video>\1</video></div>\\n\\n',
        text,
    )
    out = re.sub(
        r'<video[^>]*\bsrc="([^"]+)"[^>]*>\s*</video>',
        r'\n\n<div><video>\1</video></div>\n\n',
        out,
    )
    return out

logger = logging.getLogger("proxy")

router = APIRouter()


def err_response(qe: quota_svc.QuotaError) -> JSONResponse:
    return JSONResponse(
        status_code=qe.status_code,
        content={"error": {"code": qe.code, "message": qe.message, "details": qe.details}},
    )


def quota_error_sse(qe: quota_svc.QuotaError, model: str) -> StreamingResponse:
    """流式请求遇到 QuotaError 时, 把错误包装成 fake SSE markdown 流。
    OpenWebUI 当作正常 AI 回复显示, 用户必看到带充值链接的提示。
    比 402 + 红字错误体验好很多。"""
    chat_id = f"chatcmpl-quota-{uuid.uuid4().hex[:12]}"
    created = int(time.time())

    msg_md = f"⚠️ **{qe.message}**\n\n👉 [立即前往充值 my.tejiaapi.com](https://my.tejiaapi.com)"

    def chunk(delta: dict, finish_reason: Optional[str] = None) -> dict:
        return {
            "id": chat_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
        }

    chunks = [
        chunk({"role": "assistant", "content": ""}),
        chunk({"content": msg_md}),
        chunk({}, "stop"),
    ]

    async def gen():
        for c in chunks:
            yield f"data: {json.dumps(c, ensure_ascii=False)}\n\n".encode("utf-8")
        yield b"data: [DONE]\n\n"

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        status_code=200,
        headers={
            "Cache-Control": "no-cache",
            "X-Tejiaapi-Quota-Error": qe.code,
        },
    )


async def _proxy_grok_file(kind: str, id: str, default_ct: str) -> Response:
    """代理 grok2api 内网图/视频下载 — 让浏览器能从 chat.tejiaapi.com 取."""
    upstream = f"http://aizh-grok2api:8000/v1/files/{kind}?id={id}"
    try:
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.get(upstream)
    except httpx.RequestError as e:
        return Response(content=f"upstream error: {e}", status_code=502)
    return Response(
        content=r.content,
        status_code=r.status_code,
        media_type=r.headers.get("content-type", default_ct),
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/v1/files/image")
async def proxy_grok_image(id: str):
    """代理 grok2api 内网图片."""
    return await _proxy_grok_file("image", id, "image/jpeg")


@router.get("/v1/files/video")
async def proxy_grok_video(id: str):
    """代理 grok2api 内网视频."""
    return await _proxy_grok_file("video", id, "video/mp4")


@router.get("/v1/models")
async def list_models(
    db: Session = Depends(get_db),
    user_id: str = Depends(authed_user),
):
    """OpenAI 兼容: 按用户激活状态过滤模型可见性.
    - 用户曾经激活过该平台 (user_platform_balance.total_recharged_cents > 0) → 显示该平台所有 enabled 模型
    - 没激活的平台 → 模型不出现在 dropdown 里
    - 完全没激活任何平台 → 返回空列表 (新用户引导走 chat 站首页 / my.tejiaapi.com)
    余额检查在 /v1/chat/completions 时做 (能看到模型 = 曾经激活, 能调用 = 当前余额够日费).
    """
    # 该用户曾经付过钱的平台集合
    activated_plats = {
        upb.platform for upb in db.query(UserPlatformBalance.platform).filter(
            UserPlatformBalance.user_id == user_id,
            UserPlatformBalance.total_recharged_cents > 0,
        ).all()
    }
    if not activated_plats:
        return {"object": "list", "data": []}

    # 跟 enabled 平台取交集 (管理员可能临时下线某平台 → 跳过)
    enabled_plats = {p.code for p in db.query(Platform.code).filter(Platform.enabled == True).all()}
    visible_plats = activated_plats & enabled_plats
    if not visible_plats:
        return {"object": "list", "data": []}

    models = db.query(ModelPricing).filter(
        ModelPricing.platform_code.in_(visible_plats),
        ModelPricing.enabled == True,
    ).all()
    return {
        "object": "list",
        "data": [
            {
                "id": m.model_code,
                "object": "model",
                "owned_by": m.platform_code,
                "name": m.display_name or m.model_code,
            } for m in models
        ],
    }


async def _handle_completion(
    request: Request,
    db: Session,
    user_id: str,
    forward_path: str,
    expected_type: Optional[str] = None,
):
    """通用入口: chat / images / videos 都走类似流程"""
    import time
    _t0 = time.monotonic()
    body_bytes = await request.body()
    try:
        body = json.loads(body_bytes) if body_bytes else {}
    except Exception:
        return JSONResponse(status_code=400,
            content={"error": {"code": "BAD_JSON", "message": "Body 不是合法 JSON"}})

    model_code = body.get("model")
    if not model_code:
        return JSONResponse(status_code=400,
            content={"error": {"code": "MODEL_REQUIRED", "message": "请求体必须有 model 字段"}})

    is_stream = bool(body.get("stream"))
    _t_parse = time.monotonic()

    # 配额检查 + 预扣费
    try:
        platform_obj, type_, cost = quota_svc.check_quota_and_charge(db, user_id, model_code)
    except quota_svc.QuotaError as qe:
        # 流式请求 (OpenWebUI 聊天, 任何 model 类型) → 假装 AI 回复一段 markdown 错误, 含充值链接
        # 非流式请求 (image/video 直接 endpoint / API 调用) → 标准 JSON 错误
        if is_stream:
            return quota_error_sse(qe, model_code)
        return err_response(qe)
    _t_quota = time.monotonic()

    if expected_type and type_ != expected_type:
        return JSONResponse(status_code=400,
            content={"error": {"code": "TYPE_MISMATCH",
                               "message": f"模型 {model_code} 类型 {type_}，不能用于 {expected_type} 端点"}})

    db.commit()  # 锁住扣费状态再去转发
    _t_commit = time.monotonic()

    # 路由选择: platform 配了 upstream_url → 直连 (绕 newapi); 否则走 newapi.
    # 适用于上游不在 newapi 同内网的情况 (比如 bridge 在中国家里 + cloudflared, 走 newapi 等于绕远路).
    use_direct = bool(platform_obj.upstream_url)
    # 性能日志: 内部各阶段耗时 (用来定位 gateway 自身开销)
    logger.info(
        f"[perf] {model_code} stream={is_stream} direct={use_direct} "
        f"parse={int((_t_parse-_t0)*1000)}ms quota={int((_t_quota-_t_parse)*1000)}ms "
        f"commit={int((_t_commit-_t_quota)*1000)}ms (pre-forward total {int((_t_commit-_t0)*1000)}ms)"
    )
    if use_direct:
        logger.info(f"[route] {model_code} → direct upstream {platform_obj.upstream_url}")

    # 转发 (is_stream 已经在上面读过了)
    try:
        if is_stream:
            # 流式: 用 generator 边读边发
            if use_direct:
                resp, client = await upstream_svc.forward_streaming(
                    platform_obj.upstream_url, platform_obj.upstream_key, request, forward_path)
            else:
                resp, client = await newapi_svc.forward_streaming(request, forward_path)
            if resp.status_code != 200:
                # 失败退费
                quota_svc.refund_charge(db, user_id, platform_obj.code, cost)
                quota_svc.write_usage_log(db, user_id, platform_obj.code, type_,
                                           model_code, cost, "refunded")
                db.commit()
                content = await resp.aread()
                if client: await client.aclose()       # 全局 client 时为 None
                return Response(content=content, status_code=resp.status_code,
                                media_type=resp.headers.get("content-type"))

            # 成功 → 写日志
            quota_svc.write_usage_log(db, user_id, platform_obj.code, type_,
                                       model_code, cost, "success")
            db.commit()

            async def stream_gen():
                """边读边发. 不指定 chunk_size, httpx 按 socket 实际收到的数据立即 yield (避 buffer).
                同时把 grok2api 内网 URL / 视频标签改写成 OpenWebUI 能渲染的格式."""
                try:
                    async for chunk in resp.aiter_raw():
                        if not chunk:
                            continue
                        try:
                            text = chunk.decode("utf-8")
                            text = GROK_IMG_INTERNAL.sub(GROK_IMG_REWRITE, text)
                            text = _rewrite_video_tag(text)
                            yield text.encode("utf-8")
                        except UnicodeDecodeError:
                            yield chunk
                finally:
                    await resp.aclose()
                    if client: await client.aclose()    # 全局 client 时为 None

            out_headers = {k: v for k, v in resp.headers.items()
                           if k.lower() not in ("content-length", "content-encoding",
                                                 "transfer-encoding", "connection")}
            return StreamingResponse(
                stream_gen(),
                status_code=resp.status_code,
                headers=out_headers,
                media_type=resp.headers.get("content-type"),
            )
        else:
            _t_fwd0 = time.monotonic()
            if use_direct:
                resp = await upstream_svc.forward(
                    platform_obj.upstream_url, platform_obj.upstream_key, request, forward_path)
            else:
                resp = await newapi_svc.forward(request, forward_path)
            _t_fwd1 = time.monotonic()
            logger.info(
                f"[perf] {model_code} forward {int((_t_fwd1-_t_fwd0)*1000)}ms "
                f"(gateway pre-forward {int((_t_fwd0-_t0)*1000)}ms, total {int((_t_fwd1-_t0)*1000)}ms)"
            )
            if resp.status_code != 200:
                # 失败退费
                quota_svc.refund_charge(db, user_id, platform_obj.code, cost)
                quota_svc.write_usage_log(db, user_id, platform_obj.code, type_,
                                           model_code, cost, "refunded")
            else:
                quota_svc.write_usage_log(db, user_id, platform_obj.code, type_,
                                           model_code, cost, "success")
            db.commit()
            return resp
    except Exception as e:
        logger.exception("forward failed")
        quota_svc.refund_charge(db, user_id, platform_obj.code, cost)
        quota_svc.write_usage_log(db, user_id, platform_obj.code, type_,
                                   model_code, cost, "failed")
        db.commit()
        return JSONResponse(status_code=502,
            content={"error": {"code": "UPSTREAM_ERROR", "message": str(e)[:200]}})


@router.post("/v1/chat/completions")
async def chat_completions(
    request: Request,
    db: Session = Depends(get_db),
    user_id: str = Depends(authed_user),
):
    # 不限制 expected_type — OpenWebUI 把所有 model (text/image/video) 都用 chat completion 调,
    # 上游 grok2api 兼容这种, 自己根据 model 决定怎么处理
    return await _handle_completion(request, db, user_id, "chat/completions", expected_type=None)


@router.post("/v1/images/generations")
async def image_generations(
    request: Request,
    db: Session = Depends(get_db),
    user_id: str = Depends(authed_user),
):
    return await _handle_completion(request, db, user_id, "images/generations", expected_type="image")


@router.post("/v1/videos/generations")
async def video_generations(
    request: Request,
    db: Session = Depends(get_db),
    user_id: str = Depends(authed_user),
):
    return await _handle_completion(request, db, user_id, "videos/generations", expected_type="video")
