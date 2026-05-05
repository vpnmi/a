import asyncio
import base64
import json
import secrets
import time as _time
import types
import uuid
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import Request, HTTPException, Form, Security
from fastapi.responses import HTMLResponse, StreamingResponse, JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials
from starlette.background import BackgroundTask

import utils.globals as globals
from app import app, templates, security_scheme
from chatgpt.ChatService import ChatService
from chatgpt.authorization import refresh_all_tokens
from utils.Logger import logger
from utils.configs import api_prefix, scheduled_refresh
from utils.retry import async_retry

scheduler = AsyncIOScheduler()


# ============================================================
# 图片本地短链缓存：ChatGPT 的 estuary 签名 URL 需要登录态才能访问（浏览器直接
# 打开 = 裂图），而 base64 data URI 又太长把 markdown 撑爆（还会污染聊天历史）。
# 所以服务端下载好字节存进内存，给一条短 URL，markdown 里放这条短 URL。
# ============================================================

_IMAGE_CACHE: dict[str, tuple[bytes, str, float]] = {}
_IMAGE_CACHE_TTL = 6 * 3600  # 6 小时
_IMAGE_CACHE_MAX = 500       # 超过上限时，最老的先清掉


def _cache_image(content: bytes, mime: str) -> str:
    """把图片字节存进本地内存，返回一个随机短 token。"""
    now = _time.time()
    # 顺手清过期 / 超量条目
    expired = [k for k, (_, _, exp) in _IMAGE_CACHE.items() if exp < now]
    for k in expired:
        _IMAGE_CACHE.pop(k, None)
    while len(_IMAGE_CACHE) >= _IMAGE_CACHE_MAX:
        oldest = min(_IMAGE_CACHE.items(), key=lambda kv: kv[1][2])[0]
        _IMAGE_CACHE.pop(oldest, None)
    tok = secrets.token_urlsafe(12)
    _IMAGE_CACHE[tok] = (content, mime or "image/webp", now + _IMAGE_CACHE_TTL)
    return tok


def _cache_url(request: Request, tok: str) -> str:
    """基于当前请求推断绝对 URL，确保客户端浏览器能跨端口访问到这张图。

    容器跑在内网时, request.base_url=http://aizh-chat2api:5005 浏览器访问不到 → 图片裂.
    FILE_HOST env 显式覆盖到公网域名 (例: https://webapi.tejiaapi.com),
    由 token-manager 的 /v1/files/cache/{tok} 无鉴权 endpoint 反向代理回这里取字节.
    """
    import os as _os
    file_host_env = (_os.environ.get("FILE_HOST") or "").strip().rstrip("/")
    base = file_host_env or str(request.base_url).rstrip("/")
    if api_prefix:
        return f"{base}/{api_prefix}/v1/files/cache/{tok}"
    return f"{base}/v1/files/cache/{tok}"


@app.get(
    f"/{api_prefix}/v1/files/cache/{{tok}}" if api_prefix else "/v1/files/cache/{tok}"
)
async def get_cached_image(tok: str):
    v = _IMAGE_CACHE.get(tok)
    if not v or v[2] < _time.time():
        raise HTTPException(status_code=404, detail="cached image expired or missing")
    content, mime, _exp = v
    return Response(
        content=content,
        media_type=mime,
        headers={"Cache-Control": "public, max-age=3600"},
    )


# ============================================================
# 统一走浏览器重放（gpt-5-3）—— 文字/画图由模型自己决定，和 chatgpt.com 一致。
# 不再做任何关键字意图检测：
#   - 避免 Open WebUI 的"生成后续问题 / 标题 / 标签"等元请求被误判
#   - 避免用户隐式画图（"能来张图吗"）被漏掉
# 这里只做两件事：把 OpenAI messages 拍平成一段 prompt；拿到结果后包成 ChatCompletion。
# ============================================================


def _message_to_text(msg) -> str:
    if not isinstance(msg, dict):
        return ""
    content = msg.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, dict) and p.get("type") in (None, "text", "input_text"):
                t = p.get("text") or ""
                if t:
                    parts.append(t)
        return "\n".join(parts)
    return ""


async def _fetch_image_bytes(url: str) -> tuple[bytes, str] | None:
    """从 `data:image/...;base64,...` 或 `http(s)://...` 拿到 (bytes, mime_type)。"""
    if not isinstance(url, str) or not url:
        return None
    if url.startswith("data:"):
        try:
            header, b64 = url.split(",", 1)
            mime = "image/png"
            if ":" in header and ";" in header:
                mime = header.split(":", 1)[1].split(";", 1)[0] or "image/png"
            return base64.b64decode(b64), mime
        except Exception as e:
            logger.warning(f"[chat2api] bad data URI: {e}")
            return None
    if url.startswith(("http://", "https://")):
        try:
            import httpx
            async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as cli:
                r = await cli.get(url)
                if r.status_code == 200:
                    mime = (r.headers.get("content-type") or "image/png").split(";")[0].strip()
                    if not mime.startswith("image/"):
                        mime = "image/png"
                    return r.content, mime
                logger.warning(f"[chat2api] fetch image {url!r} got {r.status_code}")
        except Exception as e:
            logger.warning(f"[chat2api] fetch image {url!r} failed: {e}")
    return None


async def _extract_image_inputs(messages) -> list[tuple[bytes, str]]:
    """只从**最后一条** user 消息的 content[] 里抽 image part；
    多轮里旧 user/assistant 消息里的图片不再重复上传。"""
    if not isinstance(messages, list):
        return []
    last_user = None
    for m in reversed(messages):
        if isinstance(m, dict) and m.get("role") == "user":
            last_user = m
            break
    if not last_user:
        return []
    content = last_user.get("content")
    if not isinstance(content, list):
        return []
    out: list[tuple[bytes, str]] = []
    for p in content:
        if not isinstance(p, dict):
            continue
        ptype = p.get("type")
        url = None
        if ptype == "image_url":
            iu = p.get("image_url")
            if isinstance(iu, dict):
                url = iu.get("url")
            elif isinstance(iu, str):
                url = iu
        elif ptype in ("input_image", "image"):
            url = p.get("image_url") or p.get("url") or p.get("image")
        if isinstance(url, str) and url:
            data = await _fetch_image_bytes(url)
            if data:
                out.append(data)
            else:
                logger.warning(f"[chat2api] skip unusable image part: {url[:80]!r}")
    return out


def _build_prompt_from_messages(messages) -> str:
    """把 OpenAI messages[] 拍平成单段 prompt 扔给 gpt-5-3。

    单条 user 消息（最常见）原样返回；多轮时按 "User: ... / Assistant: ..." 拼接，
    让模型看到上下文。系统消息放最前面当指令。
    """
    if not isinstance(messages, list) or not messages:
        return ""
    non_empty = [m for m in messages if _message_to_text(m).strip()]
    if len(non_empty) == 1 and non_empty[0].get("role") == "user":
        return _message_to_text(non_empty[0]).strip()

    parts: list[str] = []
    for m in non_empty:
        role = m.get("role")
        text = _message_to_text(m).strip()
        if not text:
            continue
        if role == "system":
            parts.append(f"[System instructions]\n{text}")
        elif role == "user":
            parts.append(f"User: {text}")
        elif role == "assistant":
            parts.append(f"Assistant: {text}")
        else:
            parts.append(text)
    return "\n\n".join(parts)


def _build_chat_completion_response(
    model_name: str, content: str, completion_id: str | None = None
) -> dict:
    return {
        "id": completion_id or f"chatcmpl-{uuid.uuid4().hex[:24]}",
        "object": "chat.completion",
        "created": int(_time.time()),
        "model": model_name,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }


async def stream_text_via_browser_replay(
    request_data: dict, req_token: str, override_proxy_url=None
):
    """**真流式** OpenAI SSE generator: chatgpt.com → 实时 yield text chunks.
    跟 chatgpt 网页等价 (chunk 来一个推一个), 不等全部收完.
    仅纯文本场景; 画图走旧 _handle_via_browser_replay 路径 (要轮询签名 URL).
    """
    from api.native_image import _prepare_service, _build_browser_payload

    messages = request_data.get("messages") or []
    prompt = _build_prompt_from_messages(messages).strip()
    if not prompt:
        return

    user_model = (request_data.get("model") or "gpt-5-3").strip() or "gpt-5-3"
    cid = f"chatcmpl-{uuid.uuid4().hex[:24]}"
    created = int(_time.time())
    base = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": user_model}

    def _wrap(delta: dict, finish=None):
        evt = {**base, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
        return f"data: {json.dumps(evt, ensure_ascii=False)}\n\n"

    # chatgpt 后端 chunks 粗 (~40 字/chunk), 前端没 typewriter 就是"一段段"出.
    # 拆成单字 yield + 12ms sleep, 跟 gemini-bridge v6 同款逐字效果.
    # 总耗时增加 (字数 * 12ms ≈ 6 秒/500 字), 但用户体感跟 chatgpt 网页对齐.
    PER_CHAR_MS = 0.012

    async def _yield_text_chars(s: str):
        for ch in s:
            yield _wrap({"content": ch})
            await asyncio.sleep(PER_CHAR_MS)

    # 1. role chunk
    yield _wrap({"role": "assistant"})

    svc = await _prepare_service(req_token, override_proxy_url=override_proxy_url)
    try:
        payload = _build_browser_payload(prompt, None, chat_model=user_model)
        url = f"{svc.host_url}/backend-api/f/conversation"
        # 跟 native_image.py:434 同款 header 拼装 — 缺 sentinel 一坨会被 chatgpt 后端 400
        headers = svc.base_headers.copy()
        headers.update({
            "accept": "text/event-stream",
            "openai-sentinel-chat-requirements-token": svc.chat_token,
            "openai-sentinel-proof-token": svc.proof_token,
            "x-openai-target-path": "/backend-api/f/conversation",
            "x-openai-target-route": "/backend-api/f/conversation",
        })
        if getattr(svc, "ark0se_token", None):
            headers["openai-sentinel-ark" + "ose-token"] = svc.ark0se_token
        if getattr(svc, "turnstile_token", None):
            headers["openai-sentinel-turnstile-token"] = svc.turnstile_token
        r = await svc.s.post_stream(url, headers=headers, json=payload, timeout=300, stream=True)
        if r.status_code != 200:
            try: err = (r.text or "")[:200]
            except Exception: err = ""
            yield _wrap({"content": f"[upstream {r.status_code}: {err}]"}, finish="stop")
            yield "data: [DONE]\n\n"
            return

        # 实时 SSE 解析 (跟 _consume_sse_for_image 同逻辑, 但每个 text chunk 立即 yield)
        active_ctype: Optional[str] = None
        last_p = ""
        last_o = ""

        async for raw in r.aiter_lines():
            if not raw or not isinstance(raw, str):
                if isinstance(raw, (bytes, bytearray)):
                    raw = raw.decode("utf-8", errors="ignore")
                if not raw: continue
            line = raw.strip()
            if not line.startswith("data:"): continue
            body = line[5:].strip()
            if body in ("", "[DONE]"): continue
            try:
                evt = json.loads(body)
            except Exception:
                continue
            if not isinstance(evt, dict): continue

            v_val = evt.get("v")
            o_val = evt.get("o")

            # 完整 message dict (init / final-replace)
            if isinstance(v_val, dict) and isinstance(v_val.get("message"), dict):
                m = v_val["message"]
                author = (m.get("author") or {}).get("role")
                content = m.get("content") or {}
                ctype = content.get("content_type") if isinstance(content, dict) else None
                if author == "assistant" and ctype == "text" and m.get("status") in (None, "in_progress"):
                    active_ctype = "text"
                    for p in (content.get("parts") or []):
                        if isinstance(p, str) and p:
                            async for c in _yield_text_chars(p): yield c
                else:
                    active_ctype = None
                continue

            # patch list (gpt-5-3 增量主载体)
            if isinstance(v_val, list):
                for op in v_val:
                    if not isinstance(op, dict): continue
                    op_p = op.get("p") or ""
                    op_v = op.get("v")
                    if op.get("o") == "append" and isinstance(op_v, str) and active_ctype == "text" and (
                        op_p.endswith("/content/parts/0") or op_p.endswith("/content/text") or op_p == "/message/content/parts/0"
                    ):
                        async for c in _yield_text_chars(op_v): yield c
                    if op.get("p"): last_p = op["p"]
                    if op.get("o"): last_o = op["o"]
                continue

            # 顶层单 op append + 延续型 {v} (省略 p/o, 沿用 last_p/last_o)
            if isinstance(v_val, str):
                p_path = evt.get("p") or last_p
                effective_o = o_val or last_o
                if effective_o == "append" and active_ctype == "text" and (
                    p_path.endswith("/parts/0") or p_path.endswith("/content/text")
                ):
                    async for c in _yield_text_chars(v_val): yield c
                if evt.get("p"): last_p = evt["p"]
                if o_val: last_o = o_val

        # finish + done
        yield _wrap({}, finish="stop")
        yield "data: [DONE]\n\n"
    finally:
        try: await svc.close_client()
        except Exception: pass


async def _stream_chat_completion(model_name: str, content: str):
    """把一段 markdown 拆成 SSE chunks，伪装成 OpenAI 流式 chat completion。"""
    cid = f"chatcmpl-{uuid.uuid4().hex[:24]}"
    created = int(_time.time())
    base = {
        "id": cid,
        "object": "chat.completion.chunk",
        "created": created,
        "model": model_name,
    }
    # role chunk
    first = {**base, "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]}
    yield f"data: {json.dumps(first)}\n\n"
    # content chunks (粗粒度即可，图片 URL 不宜切碎)
    chunk_size = 120
    for i in range(0, len(content), chunk_size):
        piece = content[i : i + chunk_size]
        evt = {**base, "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}]}
        yield f"data: {json.dumps(evt, ensure_ascii=False)}\n\n"
        await asyncio.sleep(0)
    done = {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
    yield f"data: {json.dumps(done)}\n\n"
    yield "data: [DONE]\n\n"


def _humanize_image_failure(text: str) -> str:
    """image_gen 工具被调起但最终没返图 → 把英文原话换成一句清晰中文提示。"""
    low = (text or "").lower()
    if "free plan limit" in low or "image generations" in low or "limit resets" in low:
        return (
            "图片生成免费额度已用完，本账号需等待 ChatGPT 免费额度重置（通常 24 小时内）"
            "后再试；如需立即生图，请换一个 ChatGPT 账号或升级 Plus。"
        )
    if "content policy" in low or "safety system" in low or "i can't create" in low or "i cannot create" in low:
        return "ChatGPT 判定本次画图请求违反内容策略，拒绝生成。请换个描述再试。"
    if "unable" in low or "error" in low or "try again" in low:
        return "这次图片生成失败了，请稍后换个描述再试一次。"
    return "图片生成超时：ChatGPT 后台正在排队，稍后请再试一次，或者换一条更具体的描述。"


async def _handle_via_browser_replay(
    request: Request, request_data: dict, req_token: str, override_proxy_url=None
):
    """**每条**请求都走浏览器重放路径（chatgpt.com → gpt-5-3），由模型自己判断
    是否要画图。拿到 SSE 文本 + 可能的 async 图片 → 包成标准 ChatCompletion。

    失败（异常 / 完全空结果）返回 None，上层会回落到旧的 ChatService 流程。
    """
    messages = request_data.get("messages") or []
    prompt = _build_prompt_from_messages(messages).strip()
    image_inputs = await _extract_image_inputs(messages)
    if not prompt and not image_inputs:
        return None
    # 纯图片没配文案时给一个默认提问，免得 multimodal_text 的 text 段是空串
    if image_inputs and not prompt:
        prompt = "这张图是什么？请详细描述。"

    logger.info(
        f"[chat2api] browser-replay gpt-5-3, prompt[:80]={prompt[:80]!r} "
        f"(messages={len(messages)}, images={len(image_inputs)})"
    )

    from api.native_image import generate_image_from_prompt

    # 用户传的 model 透传给 chatgpt.com 后端 (默认 gpt-5-3 智能路由).
    user_model = (request_data.get("model") or "gpt-5-3").strip() or "gpt-5-3"

    try:
        result = await generate_image_from_prompt(
            req_token, prompt, image_inputs=image_inputs or None,
            override_proxy_url=override_proxy_url,
            chat_model=user_model,
        )
    except HTTPException as e:
        logger.warning(f"[chat2api] browser-replay HTTP {e.status_code}: {e.detail}")
        raise
    except Exception as e:
        logger.error(f"[chat2api] browser-replay unexpected error: {e}")
        return None

    text = (result.get("assistant_text") or "").strip()
    has_image_task = bool(result.get("has_image_task"))

    # 直接用原始字节落本地短链，不走 data URI —— 避免把一大段 base64 塞进聊天记录
    # 导致 markdown 渲染失败和后续请求的 context 爆炸。
    payloads = result.get("image_payloads") or []
    short_urls: list[str] = []
    for p in payloads:
        try:
            raw = base64.b64decode(p["b64"])
            tok = _cache_image(raw, p.get("mime") or "image/webp")
            short_urls.append(_cache_url(request, tok))
        except Exception as e:
            logger.warning(f"[chat2api] cache image failed: {e}")

    md = "\n".join(f"![image]({u})" for u in short_urls)

    if md:
        content = f"{text}\n\n{md}".strip() if text else md
    elif has_image_task:
        content = _humanize_image_failure(text)
        logger.info(
            f"[chat2api] image task ran but no url; humanize fallback: "
            f"'{content}' (raw_text[:120]={text[:120]!r})"
        )
    elif text:
        content = text
    else:
        logger.warning("[chat2api] browser-replay returned empty result")
        return None

    model_name = (request_data.get("model") or "gpt-4o").strip()
    stream = bool(request_data.get("stream"))
    if stream:
        return StreamingResponse(
            _stream_chat_completion(model_name, content),
            media_type="text/event-stream",
        )
    return JSONResponse(_build_chat_completion_response(model_name, content))


@app.on_event("startup")
async def app_start():
    if scheduled_refresh:
        scheduler.add_job(id='refresh', func=refresh_all_tokens, trigger='cron', hour=3, minute=0, day='*/2',
                          kwargs={'force_refresh': True})
        scheduler.start()
        asyncio.get_event_loop().call_later(0, lambda: asyncio.create_task(refresh_all_tokens(force_refresh=False)))


async def to_send_conversation(request_data, req_token, override_proxy_url=None):
    chat_service = ChatService(req_token, override_proxy_url=override_proxy_url)
    try:
        await chat_service.set_dynamic_data(request_data)
        await chat_service.get_chat_requirements()
        return chat_service
    except HTTPException as e:
        await chat_service.close_client()
        raise HTTPException(status_code=e.status_code, detail=e.detail)
    except Exception as e:
        await chat_service.close_client()
        logger.error(f"Server error, {str(e)}")
        raise HTTPException(status_code=500, detail="Server error")


async def process(request_data, req_token, override_proxy_url=None):
    chat_service = await to_send_conversation(request_data, req_token, override_proxy_url=override_proxy_url)
    await chat_service.prepare_send_conversation()
    res = await chat_service.send_conversation()
    return chat_service, res


@app.get(f"/{api_prefix}/v1/models" if api_prefix else "/v1/models")
async def list_models():
    """OpenAI-compatible model list.

    We intentionally expose a single, curated model id so clients (Open WebUI
    etc.) don't ask the user to pick between chat models and dedicated image
    models. Image generation is delivered through ChatGPT's native DALL-E tool
    call — just say "画一张 xxx" and the response already contains the image.
    """
    import time as _t
    created = int(_t.time())
    ids = ["gpt-4o"]
    data = [{"id": m, "object": "model", "created": created, "owned_by": "chat2api"} for m in ids]
    return JSONResponse({"object": "list", "data": data})


@app.get(f"/{api_prefix}/v1/chat/completions" if api_prefix else "/v1/chat/completions")
async def chat_completions_browser_hint():
    """浏览器地址栏只会发 GET；真实对话必须用 POST，否则会落入 app 里兜底路由误报 Gateway is disabled。"""
    return JSONResponse(
        {
            "detail": (
                "此接口只接受 POST（JSON body + Authorization: Bearer <整段 Cookie>）。"
                "你在浏览器里打开看到的是 GET，会误显示 Gateway is disabled，属于正常现象。"
                "请用 curl / Postman / python test_web2api_chat.py 或 Open WebUI 连接本服务。"
            ),
            "method_required": "POST",
            "example": 'curl -s http://127.0.0.1:5005/v1/chat/completions -H "Authorization: Bearer <cookie>" -H "Content-Type: application/json" -d "{\\"model\\":\\"gpt-4o-mini\\",\\"messages\\":[{\\"role\\":\\"user\\",\\"content\\":\\"hi\\"}]}"',
        }
    )


@app.post(f"/{api_prefix}/v1/chat/completions" if api_prefix else "/v1/chat/completions")
async def send_conversation(request: Request, credentials: HTTPAuthorizationCredentials = Security(security_scheme)):
    req_token = credentials.credentials
    try:
        request_data = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail={"error": "Invalid JSON body"})

    # token-manager 通过 X-Proxy-Url header 注入 per-token 代理;
    # 没传则后续走 fp_map / .env PROXY_URL 列表的默认行为.
    override_proxy_url = (request.headers.get("x-proxy-url") or "").strip() or None

    # 真流式分支: stream=true 且没图片输入 + 不是画图意图 → 直接 chunk 来一个推一个
    # (跟 chatgpt.com 网页等价的体验, 之前是"先收完后假装流式" 等 8-12 秒)
    # 画图请求 fallback 到旧 path: 因为流式 generator 不解析 image_asset_pointer 信号
    # → 画图响应在流式分支里 yield 0 chunk → 用户看到空白.
    if bool(request_data.get("stream")):
        _msgs = request_data.get("messages") or []
        _imgs = await _extract_image_inputs(_msgs)
        _last_user = ""
        for _m in reversed(_msgs):
            if isinstance(_m, dict) and _m.get("role") == "user":
                _last_user = _message_to_text(_m).lower()
                break
        # 画图意图关键字 (中英常见说法). 命中走旧 path 拿真实图片.
        _IMG_INTENT = (
            "画", "绘", "draw", "image", "picture", "photo", "illustration",
            "生成图", "生成一张", "生成一幅", "logo", "icon", "海报", "壁纸",
            "插画", "肖像", "卡通", "漫画", "草图", "风格化",
        )
        _is_image_intent = any(kw in _last_user for kw in _IMG_INTENT)
        if not _imgs and not _is_image_intent:
            return StreamingResponse(
                stream_text_via_browser_replay(request_data, req_token, override_proxy_url=override_proxy_url),
                media_type="text/event-stream",
            )

    # 所有请求默认都走浏览器重放路径（chatgpt.com 官方行为）：
    #   - 模型 = gpt-5-3，由它自己决定是纯文字还是要调 image_gen 工具；
    #   - SSE 里侦测到 image task 信号才额外轮询 conversation 拉图；
    #   - 文字 / 文字+图 统一包成 OpenAI ChatCompletion 返回。
    # 只有当该路径彻底无法给出任何结果（抛异常 / 返回空）时，才回落到旧的
    # ChatService 流程兜底，保证至少能给用户一个回答。
    try:
        browser_resp = await _handle_via_browser_replay(request, request_data, req_token, override_proxy_url=override_proxy_url)
    except HTTPException:
        raise
    except Exception as _e:
        logger.warning(f"[chat2api] browser-replay raised, fallback to legacy: {_e}")
        browser_resp = None
    if browser_resp is not None:
        return browser_resp

    # Legacy fallback：原 chat2api 链路（user-provided model，如 gpt-4o）。
    no_retry_header = str(request.headers.get("x-no-retry", "")).lower() in ("1", "true", "yes")
    if no_retry_header:
        chat_service, res = await async_retry(process, request_data, req_token, max_retries=0, override_proxy_url=override_proxy_url)
    else:
        chat_service, res = await async_retry(process, request_data, req_token, override_proxy_url=override_proxy_url)
    try:
        if isinstance(res, types.AsyncGeneratorType):
            background = BackgroundTask(chat_service.close_client)
            return StreamingResponse(res, media_type="text/event-stream", background=background)
        else:
            background = BackgroundTask(chat_service.close_client)
            return JSONResponse(res, media_type="application/json", background=background)
    except HTTPException as e:
        await chat_service.close_client()
        if e.status_code == 500:
            logger.error(f"Server error, {str(e)}")
            raise HTTPException(status_code=500, detail="Server error")
        raise HTTPException(status_code=e.status_code, detail=e.detail)
    except Exception as e:
        await chat_service.close_client()
        logger.error(f"Server error, {str(e)}")
        raise HTTPException(status_code=500, detail="Server error")


@app.get(f"/{api_prefix}/tokens" if api_prefix else "/tokens", response_class=HTMLResponse)
async def upload_html(request: Request):
    tokens_count = len(set(globals.token_list) - set(globals.error_token_list))
    return templates.TemplateResponse("tokens.html",
                                      {"request": request, "api_prefix": api_prefix, "tokens_count": tokens_count})


@app.post(f"/{api_prefix}/tokens/upload" if api_prefix else "/tokens/upload")
async def upload_post(text: str = Form(...)):
    lines = text.split("\n")
    skipped = 0
    for line in lines:
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if not globals._is_valid_chatgpt_token(s):
            logger.warning(f"tokens/upload: skip non-ChatGPT token (prefix={s[:12]!r})")
            skipped += 1
            continue
        globals.token_list.append(s)
        with open(globals.TOKENS_FILE, "a", encoding="utf-8") as f:
            f.write(s + "\n")
    logger.info(
        f"Token count: {len(globals.token_list)}, "
        f"Error token count: {len(globals.error_token_list)}, skipped={skipped}"
    )
    tokens_count = len(set(globals.token_list) - set(globals.error_token_list))
    return {"status": "success", "tokens_count": tokens_count, "skipped": skipped}


@app.post(f"/{api_prefix}/tokens/clear" if api_prefix else "/tokens/clear")
async def clear_tokens():
    globals.token_list.clear()
    globals.error_token_list.clear()
    with open(globals.TOKENS_FILE, "w", encoding="utf-8") as f:
        pass
    logger.info(f"Token count: {len(globals.token_list)}, Error token count: {len(globals.error_token_list)}")
    tokens_count = len(set(globals.token_list) - set(globals.error_token_list))
    return {"status": "success", "tokens_count": tokens_count}


@app.post(f"/{api_prefix}/tokens/error" if api_prefix else "/tokens/error")
async def error_tokens():
    error_tokens_list = list(set(globals.error_token_list))
    return {"status": "success", "error_tokens": error_tokens_list}


@app.get(f"/{api_prefix}/tokens/add/{{token}}" if api_prefix else "/tokens/add/{token}")
async def add_token(token: str):
    s = token.strip()
    if not s or s.startswith("#"):
        pass
    elif not globals._is_valid_chatgpt_token(s):
        logger.warning(f"tokens/add: reject non-ChatGPT token (prefix={s[:12]!r})")
    else:
        globals.token_list.append(s)
        with open(globals.TOKENS_FILE, "a", encoding="utf-8") as f:
            f.write(s + "\n")
    logger.info(f"Token count: {len(globals.token_list)}, Error token count: {len(globals.error_token_list)}")
    tokens_count = len(set(globals.token_list) - set(globals.error_token_list))
    return {"status": "success", "tokens_count": tokens_count}


@app.post(f"/{api_prefix}/seed_tokens/clear" if api_prefix else "/seed_tokens/clear")
async def clear_seed_tokens():
    globals.seed_map.clear()
    globals.conversation_map.clear()
    with open(globals.SEED_MAP_FILE, "w", encoding="utf-8") as f:
        f.write("{}")
    with open(globals.CONVERSATION_MAP_FILE, "w", encoding="utf-8") as f:
        f.write("{}")
    logger.info(f"Seed token count: {len(globals.seed_map)}")
    return {"status": "success", "seed_tokens_count": len(globals.seed_map)}
