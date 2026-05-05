"""Browser-replay native image endpoint.

POST /v1/native/image
    body: {"prompt": "<用户画图指令>"}

这条路完全独立于 /v1/chat/completions —— 不改、不动、不影响 Open WebUI 已用的普通
聊天路径。它干的事：

1. 从 Bearer token 复用 ChatService 已有的 token 池、sentinel、dpl、客户端指纹等准备流程
   （这些不能绕过，否则过不了风控）；
2. **只替换** 请求 URL 和 JSON payload，严格按 chatgpt.com 官网抓包里的真实字段：
       POST /backend-api/f/conversation
       body = { ...exact browser shape..., "model": "gpt-5-3" }
3. 让 ChatGPT 自己识别画图意图并调用 `t2uay3k.sj1i4kz` (image_gen/DALL-E) 工具；
4. 流式消费 SSE，匹配 `image_asset_pointer` 拿到 file_id；
5. 走 /files/{id}/download 拿签名 URL，返回给调用方。

这样 chat2api 原有的 payload/字段集全部保持不动，sentinel 不会再返 403。
"""
from __future__ import annotations

import asyncio
import json
import random
import re
import time
import uuid
from typing import Any, Optional

from fastapi import HTTPException, Request, Security
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials

from app import app, security_scheme
from chatgpt.ChatService import ChatService
from utils.configs import api_prefix
from utils.Logger import logger


ASSET_POINTER_RE = re.compile(
    r'"asset_pointer"\s*:\s*"(?P<ptr>[^"]+)"'
)
FILE_ID_RE = re.compile(r"(?P<fid>file[-_][A-Za-z0-9_\-]{10,})")
ASSET_POINTER_KEY = '"asset_pointer"'

POLL_INTERVAL_SEC = 2.0
POLL_MAX_WAIT_SEC = 120.0


async def _prepare_service(request_token: str, override_proxy_url=None) -> ChatService:
    """复用 ChatService 的 token/sentinel/dpl 准备；不触发 prepare_send_conversation."""
    svc = ChatService(request_token, override_proxy_url=override_proxy_url)
    # set_dynamic_data 里要看 data.messages，我们传最小占位，走完 session/token 初始化。
    await svc.set_dynamic_data({
        "model": "gpt-4o",
        "messages": [{"role": "user", "content": "ping"}],
        "stream": True,
    })
    await svc.get_chat_requirements()
    return svc


def _build_browser_payload(
    prompt: str,
    image_metas: list[dict] | None = None,
    chat_model: str = "gpt-5-3",
) -> dict:
    """严格按官网 (chatgpt.com) 抓包里 /backend-api/f/conversation 的 body 字段集来构造。

    关键字段：
      - model = "gpt-5-3"（GPT-5 智能路由，会自动调 image_gen 工具）
      - parent_message_id = "client-created-root"（字面量字符串，不是 uuid）
      - supported_encodings = ["v1"]
      - timezone = "Asia/Shanghai"
      - client_prepare_state = "failure"（官网自己也这么传）
      - messages[].metadata 里带 developer_mode_connector_ids / selected_sources 等空数组

    多模态：
      - image_metas 非空时把 content 改成 multimodal_text，parts 顺序
        `[image_asset_pointer..., 文本]`，同时在 metadata 加 `attachments`。
    """
    msg_id = str(uuid.uuid4())
    metadata = {
        "developer_mode_connector_ids": [],
        "selected_sources": [],
        "selected_github_repos": [],
        "selected_all_github_repos": False,
        "serialization_metadata": {"custom_symbol_offsets": []},
    }
    if image_metas:
        parts: list = []
        for m in image_metas:
            parts.append({
                "content_type": "image_asset_pointer",
                "asset_pointer": f"file-service://{m['file_id']}",
                "size_bytes": m.get("size_bytes") or 0,
                "width": m.get("width") or 0,
                "height": m.get("height") or 0,
            })
        parts.append(prompt or "")
        content = {"content_type": "multimodal_text", "parts": parts}
        metadata["attachments"] = [
            {
                "id": m["file_id"],
                "name": m.get("file_name") or f"{m['file_id']}.png",
                "mimeType": m.get("mime_type") or "image/png",
                "width": m.get("width") or 0,
                "height": m.get("height") or 0,
                "size": m.get("size_bytes") or 0,
            }
            for m in image_metas
        ]
    else:
        content = {"content_type": "text", "parts": [prompt]}

    return {
        "action": "next",
        "messages": [
            {
                "id": msg_id,
                "author": {"role": "user"},
                "create_time": time.time(),
                "content": content,
                "metadata": metadata,
            }
        ],
        "parent_message_id": "client-created-root",
        "model": chat_model,
        # 试 "success" 看 chatgpt 后端是否给完整答案; 之前 "failure" 导致回复 ~50 字截断.
        "client_prepare_state": "success",
        "timezone_offset_min": -480,
        "timezone": "Asia/Shanghai",
        "conversation_mode": {"kind": "primary_assistant"},
        "enable_message_followups": True,
        "system_hints": [],
        "supports_buffering": True,
        "supported_encodings": ["v1"],
        "client_contextual_info": {
            "is_dark_mode": False,
            "time_since_loaded": random.randint(50, 500),
            "page_height": random.randint(800, 1100),
            "page_width": random.randint(1200, 1600),
            "pixel_ratio": 1.5,
            "screen_height": 1440,
            "screen_width": 2560,
            "app_name": "chatgpt.com",
        },
        "paragen_cot_summary_display_override": "allow",
        "force_parallel_switch": "auto",
    }


async def _consume_sse_for_image(
    stream_resp, dump_path: Optional[str] = None
) -> tuple[list[str], str, Optional[str], bool]:
    """消费 SSE 流，同时收集：
      - `file_ids`   : SSE 直接返的 image 文件 id（罕见，图一般在 SSE 之后才追加）
      - `text_buf`   : 用户可见的 assistant 文本
      - `conversation_id`
      - `has_image_task` : 是否在 SSE 中看到 image_gen 工具被调用（决定要不要轮询）

    v1 编码下服务器会发增量 patch `{"v":"...","p":"/...","o":"append"}`；对 tool-call
    (content_type=code) 的那条消息，也会发 append patch 到 `/parts/0` 或 `/content/text`，
    但我们绝不能把它当 assistant 文本拼进 text_buf，否则会泄露 DALL-E 的 JSON 入参。
    """
    file_ids: list[str] = []
    text_buf: list[str] = []
    conversation_id: Optional[str] = None
    all_raw_data: list[str] = []
    active_content_type: Optional[str] = None
    has_image_task = False
    # ChatGPT 后端的"延续型 patch" 优化: 第一个 chunk 完整带 {p, o, v},
    # 后续连续同 path 同 op 的 chunks 只发 {v}, 省略 p 和 o.
    # 我们必须记住上一次的 p/o, 否则中间大段文本全丢 → 回答只显示开头几字.
    last_p: str = ""
    last_o: str = ""

    async for raw in stream_resp.aiter_lines():
        if not raw:
            continue
        if isinstance(raw, (bytes, bytearray)):
            try:
                raw = raw.decode("utf-8", errors="ignore")
            except Exception:
                continue
        line = raw.strip()
        if not line.startswith("data:"):
            continue
        body = line[5:].strip()
        if body in ("", "[DONE]"):
            continue
        all_raw_data.append(body)

        # 0) 粗检：只要原文里出现 image_gen 工具相关字样，标记"正在生图"。
        # 这些字段是 ChatGPT 官网在调用 DALL-E 时才会出现的，纯文字对话永远不会有。
        if not has_image_task and (
            "image_gen_task_id" in body
            or "ui_card_shimmer" in body
            or "t2uay3k.sj1i4kz" in body
            or "dalle" in body.lower()
        ):
            has_image_task = True
            logger.info("[native_image] image task signal detected in SSE")

        # 1) 不管 JSON 能不能解析，先在原文里扫 asset_pointer / file-xxx / file_xxx
        for m in ASSET_POINTER_RE.finditer(body):
            ptr = m.group("ptr")
            fm = FILE_ID_RE.search(ptr)
            if fm:
                fid = fm.group("fid")
                if fid not in file_ids:
                    file_ids.append(fid)
                    logger.info(f"[native_image] captured asset_pointer fid={fid} ({ptr})")
        for m in FILE_ID_RE.finditer(body):
            fid = m.group("fid")
            if fid not in file_ids:
                # 不是所有 file-xxx 都是图片；过滤长度≥20 的大概率是资源
                if len(fid) >= 20:
                    file_ids.append(fid)
                    logger.info(f"[native_image] captured inline fid={fid}")

        # 2) 按 JSON 解析，拿 conversation_id / 激活消息 content_type / assistant 文本
        try:
            evt = json.loads(body)
        except Exception:
            continue
        if not isinstance(evt, dict):
            continue

        cid = evt.get("conversation_id")
        if cid and not conversation_id:
            conversation_id = cid

        v_val = evt.get("v")
        o_val = evt.get("o")

        def _on_full_message(m: dict, *, is_init: bool):
            """ChatGPT 新开一条消息（add / replace）时调。只有这条是
            **assistant 角色的正在流式的 text 消息**时，才把它设为当前激活
            （后续 patch 数组里对 `/message/content/parts/0` 的 append 才算 assistant 文本）。
            user / system / tool-call / finished 消息都不激活，避免回声和 JSON 泄露。"""
            nonlocal active_content_type
            if not is_init:
                return
            author = (m.get("author") or {}).get("role")
            content = m.get("content") or {}
            ctype = content.get("content_type") if isinstance(content, dict) else None
            status = m.get("status")
            if (
                author == "assistant"
                and ctype == "text"
                and status in (None, "in_progress")
            ):
                active_content_type = "text"
                parts = content.get("parts") or []
                for p in parts:
                    if isinstance(p, str) and p:
                        text_buf.append(p)
            else:
                active_content_type = None

        def _apply_op(op: dict):
            """处理单个 v1 patch op: {"p":"/message/content/parts/0","o":"append","v":"..."}。
            只在当前激活消息是 text 类型、且路径指向文本位时才追加；否则丢弃（防止
            tool-call 的 code 内容 / JSON 入参被当文本泄露）。"""
            op_o = op.get("o")
            op_p = op.get("p") or ""
            op_v = op.get("v")
            if op_o == "append" and isinstance(op_v, str) and active_content_type == "text":
                if (
                    op_p.endswith("/content/parts/0")
                    or op_p.endswith("/content/text")
                    or op_p == "/message/content/parts/0"
                ):
                    text_buf.append(op_v)

        # v 有三种形态：
        #   - dict 且带 "message"       → 完整 message 载荷（add / 初次 replace）
        #   - list                      → v1 patch 数组（gpt-5-3 增量文本的主要载体）
        #   - str                       → 顶层单 op append (新版后端的"延续型"省略 p/o)
        if isinstance(v_val, dict) and isinstance(v_val.get("message"), dict):
            _on_full_message(
                v_val["message"],
                is_init=o_val in (None, "add", "replace"),
            )
        elif isinstance(v_val, list):
            for op in v_val:
                if isinstance(op, dict):
                    _apply_op(op)
                    # 列表 patch 里有 p/o 时也更新 "上次状态"
                    if op.get("p"): last_p = op["p"]
                    if op.get("o"): last_o = op["o"]
        elif isinstance(v_val, str):
            # 兼容两种格式:
            # 1) 完整: {p,o,v} — chat2api 项目原本只支持这个
            # 2) 延续型: {v}  — 沿用上一次 p/o (chatgpt 新后端优化, 中间文本全在这里)
            p_path = evt.get("p") or last_p
            op_o = o_val or last_o
            if op_o == "append" and active_content_type == "text" and (
                p_path.endswith("/parts/0") or p_path.endswith("/content/text")
            ):
                text_buf.append(v_val)
            # 更新"上次状态"供下一个延续型 chunk 用
            if evt.get("p"): last_p = evt["p"]
            if o_val: last_o = o_val

    if dump_path:
        try:
            with open(dump_path, "w", encoding="utf-8") as f:
                f.write("\n".join(all_raw_data))
            logger.info(f"[native_image] raw SSE dumped to {dump_path} ({len(all_raw_data)} lines)")
        except Exception as e:
            logger.warning(f"[native_image] dump failed: {e}")

    return file_ids, "".join(text_buf), conversation_id, has_image_task


def _extract_image_file_ids(conversation_json: dict) -> tuple[list[str], str]:
    """遍历 conversation.mapping.*.message.content.parts 找图片 file-xxxx。

    返回 (file_ids, assistant_text)。
    """
    ids: list[str] = []
    text_chunks: list[str] = []
    mapping = conversation_json.get("mapping") or {}
    for node in mapping.values():
        msg = (node or {}).get("message") or {}
        if not isinstance(msg, dict):
            continue
        author = (msg.get("author") or {}).get("role")
        content = msg.get("content") or {}
        if not isinstance(content, dict):
            continue
        ctype = content.get("content_type")
        parts = content.get("parts") or []
        if not isinstance(parts, list):
            continue
        for p in parts:
            if isinstance(p, dict):
                ptr = p.get("asset_pointer") or ""
                if isinstance(ptr, str):
                    m = FILE_ID_RE.search(ptr)
                    if m:
                        fid = m.group("fid")
                        if fid not in ids:
                            ids.append(fid)
            elif isinstance(p, str):
                for m in FILE_ID_RE.finditer(p):
                    fid = m.group("fid")
                    if fid not in ids and len(fid) >= 20:
                        ids.append(fid)
                # 只纳入用户可见的 assistant 文本（text 类型），跳过 code（tool-call 入参）
                if author == "assistant" and ctype == "text" and p.strip():
                    text_chunks.append(p)
    return ids, "\n".join(text_chunks)


async def _poll_conversation_for_image(
    svc: ChatService,
    conversation_id: str,
    max_wait: float = POLL_MAX_WAIT_SEC,
    interval: float = POLL_INTERVAL_SEC,
) -> tuple[list[str], str]:
    """轮询 conversation 直到出现 image_asset_pointer，或超时。"""
    url = f"{svc.base_url}/conversation/{conversation_id}"
    headers = svc.base_headers.copy()
    deadline = time.time() + max_wait
    attempt = 0
    last_text = ""
    while time.time() < deadline:
        attempt += 1
        try:
            r = await svc.s.get(url, headers=headers, timeout=15)
            if r.status_code == 200:
                data = r.json()
                ids, text = _extract_image_file_ids(data)
                if text:
                    last_text = text
                if ids:
                    logger.info(
                        f"[native_image] poll hit after {attempt} tries, file_ids={ids}"
                    )
                    return ids, last_text
            else:
                logger.debug(
                    f"[native_image] poll #{attempt} status={r.status_code}"
                )
        except Exception as e:
            logger.debug(f"[native_image] poll #{attempt} error: {e}")
        await asyncio.sleep(interval)
    logger.warning(
        f"[native_image] poll timeout after {attempt} tries ({max_wait}s)"
    )
    return [], last_text


async def generate_image_from_prompt(
    req_token: str,
    prompt: str,
    *,
    dump_sse: bool = False,   # 默认关闭 dump (诊断完毕)
    image_inputs: list[tuple[bytes, str]] | None = None,
    override_proxy_url=None,
    chat_model: str = "gpt-5-3",
) -> dict:
    """核心流程：token 准备 → POST /f/conversation → 消费 SSE → 轮询 mapping →
    拿签名 URL。供 /v1/native/image 和 /v1/chat/completions 共享。
    override_proxy_url 由 /v1/chat/completions 的 X-Proxy-Url header 透传, per-token 代理.
    """
    svc = await _prepare_service(req_token, override_proxy_url=override_proxy_url)
    try:
        image_metas: list[dict] = []
        if image_inputs:
            for content_bytes, mime in image_inputs:
                try:
                    meta = await svc.upload_file(content_bytes, mime)
                except Exception as up_e:
                    logger.error(f"[native_image] upload_file raised: {up_e}")
                    meta = None
                if meta and meta.get("file_id"):
                    image_metas.append(meta)
                    logger.info(
                        f"[native_image] uploaded image file_id={meta['file_id']} "
                        f"mime={meta.get('mime_type')} "
                        f"size={meta.get('size_bytes')} "
                        f"{meta.get('width')}x{meta.get('height')}"
                    )
                else:
                    logger.warning(
                        f"[native_image] image upload failed (mime={mime}, "
                        f"bytes={len(content_bytes)}); skip"
                    )

        headers = svc.base_headers.copy()
        headers.update({
            "accept": "text/event-stream",
            "openai-sentinel-chat-requirements-token": svc.chat_token,
            "openai-sentinel-proof-token": svc.proof_token,
            "x-openai-target-path": "/backend-api/f/conversation",
            "x-openai-target-route": "/backend-api/f/conversation",
        })
        if svc.ark0se_token:
            headers["openai-sentinel-ark" + "ose-token"] = svc.ark0se_token
        if svc.turnstile_token:
            headers["openai-sentinel-turnstile-token"] = svc.turnstile_token

        url = f"{svc.host_url}/backend-api/f/conversation"
        payload = _build_browser_payload(prompt, image_metas or None, chat_model=chat_model)
        logger.info(
            f"[native_image] POST {url} model={payload['model']} "
            f"images={len(image_metas)} prompt={prompt!r}"
        )

        r = await svc.s.post_stream(
            url, headers=headers, json=payload, timeout=60, stream=True
        )
        if r.status_code != 200:
            err_text = await r.atext()
            logger.warning(
                f"[native_image] upstream {r.status_code}: {err_text[:200]}"
            )
            raise HTTPException(status_code=r.status_code, detail=err_text[:400])

        dump_path = f"/tmp/native_image_sse_{int(time.time())}.txt" if dump_sse else None
        file_ids, assistant_text, conversation_id, has_image_task = \
            await _consume_sse_for_image(r, dump_path=dump_path)

        # 只有模型真的决定去画图（SSE 里能检测到 image_gen 相关信号）才去轮询，
        # 否则纯文字对话直接返回，不浪费几十秒。
        if conversation_id and has_image_task and not file_ids:
            logger.info(
                f"[native_image] image task queued; "
                f"polling conversation {conversation_id} for async image..."
            )
            polled_ids, polled_text = await _poll_conversation_for_image(
                svc, conversation_id
            )
            if polled_ids:
                file_ids = polled_ids
            if polled_text and not assistant_text:
                assistant_text = polled_text
        elif not has_image_task:
            logger.info(
                f"[native_image] no image task in SSE (pure text reply, "
                f"len={len(assistant_text)}); skip polling"
            )

        signed_urls: list[str] = []
        for fid in file_ids:
            try:
                if conversation_id:
                    u = await svc.get_attachment_url(fid, conversation_id)
                else:
                    u = ""
                if not u:
                    u = await svc.get_download_url(fid)
                if u:
                    signed_urls.append(u)
            except Exception as e:
                logger.warning(f"[native_image] resolve {fid} failed: {e}")

        # ChatGPT 的 `estuary/content?...&sig=...` 需要 ChatGPT 登录态才能访问，
        # 浏览器直接打开必然 401 → 裂图。所以服务端用已认证 session 把字节拿下来。
        # 拿到字节的同时**两种形态都返**：data URI 给 /v1/native/image 这类对内调用者；
        # (bytes, mime) 列表给 chat2api 之类想落本地短链缓存的调用者。base64 body
        # 在 markdown 里过长会被某些渲染器当纯文本吐出来（用户看到一屏乱码），所以
        # /v1/chat/completions 走**短链路径**，不再直接嵌 data URI。
        import base64 as _b64
        inline_urls: list[str] = []    # data URI 形式（体积大，仅保留给程序用途）
        image_payloads: list[dict] = []  # [{"mime": "...", "b64": "...", "signed_url": "..."}]
        for u in signed_urls:
            content: bytes | None = None
            mime = "image/webp"
            try:
                resp = await svc.s.get(u, headers=svc.base_headers.copy(), timeout=30)
                if resp.status_code == 200:
                    content = resp.content
                    ct = (resp.headers.get("content-type") or "image/webp").split(";")[0].strip()
                    if ct.startswith("image/"):
                        mime = ct
                    logger.info(
                        f"[native_image] downloaded signed URL ({mime}, {len(content)} bytes)"
                    )
                else:
                    logger.warning(
                        f"[native_image] download signed URL failed: {resp.status_code}"
                    )
            except Exception as e:
                logger.warning(f"[native_image] download signed URL raised: {e}")

            if content is not None:
                b64 = _b64.b64encode(content).decode("ascii")
                inline_urls.append(f"data:{mime};base64,{b64}")
                image_payloads.append({"mime": mime, "b64": b64, "signed_url": u})
            else:
                # 下载失败保留原签名 URL（至少后端容器内还能访问用于诊断）
                inline_urls.append(u)

        return {
            "success": bool(signed_urls) or bool(assistant_text),
            "prompt": prompt,
            "conversation_id": conversation_id,
            "file_ids": file_ids,
            "image_urls": inline_urls,
            "image_payloads": image_payloads,
            "has_image_task": has_image_task,
            "markdown": "\n".join(f"![image]({u})" for u in inline_urls) if inline_urls else "",
            "assistant_text": assistant_text,
        }
    finally:
        try:
            await svc.close_client()
        except Exception:
            pass


# 给 chat2api 调用的别名：名字和语义比 "image" 更准确。
generate_via_browser_replay = generate_image_from_prompt


@app.post(f"/{api_prefix}/v1/native/image" if api_prefix else "/v1/native/image")
async def native_image(request: Request, credentials: HTTPAuthorizationCredentials = Security(security_scheme)):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail={"error": "Invalid JSON body"})

    prompt = (body.get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail={"error": "prompt is required"})

    result = await generate_image_from_prompt(
        credentials.credentials, prompt, dump_sse=True
    )
    return JSONResponse(result)
