"""OpenAI-compatible image generation endpoint for chat2api.

Exposes::

    POST /v1/images/generations  # OpenAI standard
    (also intercepts /v1/chat/completions when model is an image model)

Default backend is Pollinations.ai (free, no auth). Set the following env vars
to forward to a real OpenAI-compatible image provider instead::

    IMAGE_UPSTREAM_URL  e.g. https://api.openai.com/v1/images/generations
    IMAGE_UPSTREAM_KEY  bearer key for that provider
    IMAGE_UPSTREAM_MODEL optional override model id sent upstream
    IMAGE_CHAT_EMBED  data_url (default) = inline base64 in chat for Open WebUI CSP; url = external link only

In chat completions mode, any of these model ids will be treated as image
generation requests:

    dall-e-2, dall-e-3, gpt-image-1, gpt-4o-image, image, sd3, flux,
    or any model whose id contains the substring ``image``.
"""
from __future__ import annotations

import base64
import os
import random
import time
import uuid
from typing import Optional
from urllib.parse import quote

from curl_cffi.requests import AsyncSession
from fastapi import HTTPException, Request, Security
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials

from app import app, security_scheme
from utils.configs import api_prefix
from utils.Logger import logger

POLLINATIONS_BASE = os.environ.get("IMAGE_POLLINATIONS_URL", "https://image.pollinations.ai").rstrip("/")
IMAGE_UPSTREAM_URL = os.environ.get("IMAGE_UPSTREAM_URL", "").strip()
IMAGE_UPSTREAM_KEY = os.environ.get("IMAGE_UPSTREAM_KEY", "").strip()
IMAGE_UPSTREAM_MODEL = os.environ.get("IMAGE_UPSTREAM_MODEL", "").strip()
# chat/completions 出图：data_url = 服务端拉取后再内联 base64（绕过 Open WebUI 等前端对外链图片的 CSP）
IMAGE_CHAT_EMBED = os.environ.get("IMAGE_CHAT_EMBED", "data_url").strip().lower()

IMAGE_MODEL_IDS = {
    "dall-e-2",
    "dall-e-3",
    "gpt-image-1",
    "gpt-4o-image",
    "image",
    "flux",
    "flux-pro",
    "flux-dev",
    "sd3",
    "sdxl",
    "pollinations",
}


def is_image_model(model_id: Optional[str]) -> bool:
    if not model_id:
        return False
    m = model_id.lower().strip()
    if m in IMAGE_MODEL_IDS:
        return True
    return "image" in m or "dall-e" in m or m.startswith("flux") or m.startswith("sd-")


SUPPORTED_SIZES = {
    "256x256", "512x512", "1024x1024",
    "1024x1792", "1792x1024",
    "1024x1536", "1536x1024",
}


def parse_size(size: Optional[str]) -> tuple[int, int]:
    default = (1024, 1024)
    if not size:
        return default
    try:
        w, h = size.lower().split("x")
        return max(64, min(int(w), 2048)), max(64, min(int(h), 2048))
    except Exception:
        return default


def _generate_via_pollinations(prompt: str, size: str, n: int) -> list[str]:
    """Return a list of image URLs. Pollinations serves images directly at the URL
    (the URL itself IS the image) – we return URLs without pre-fetching so the
    client triggers actual generation on first render (Open WebUI, browsers).
    """
    w, h = parse_size(size)
    encoded = quote(prompt, safe="")
    urls: list[str] = []
    for _ in range(max(1, min(n, 4))):
        seed = random.randint(1, 10_000_000)
        urls.append(f"{POLLINATIONS_BASE}/prompt/{encoded}?width={w}&height={h}&nologo=true&seed={seed}")
    return urls


def _sniff_image_mime(raw: bytes) -> str:
    if len(raw) >= 8 and raw[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if len(raw) >= 2 and raw[:2] == b"\xff\xd8":
        return "image/jpeg"
    if len(raw) >= 6 and raw[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


async def _fetch_image_b64(url: str) -> tuple[str, str]:
    async with AsyncSession(timeout=120.0) as session:
        r = await session.get(url, allow_redirects=True)
        if r.status_code >= 400:
            raise RuntimeError(f"download failed: HTTP {r.status_code}")
        raw = r.content
        header_ct = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
        if header_ct.startswith("image/"):
            mime = header_ct
        else:
            mime = _sniff_image_mime(raw)
        return base64.b64encode(raw).decode(), mime


async def _fetch_b64(url: str) -> str:
    b64, _ = await _fetch_image_b64(url)
    return b64


async def _generate_via_upstream(prompt: str, size: str, n: int, model: str) -> list[dict]:
    """Forward to an OpenAI-compatible upstream image provider and return its
    raw ``data`` array (list of {url|b64_json}).
    """
    model_to_send = IMAGE_UPSTREAM_MODEL or model or "dall-e-3"
    payload = {"model": model_to_send, "prompt": prompt, "n": min(n, 4), "size": size}
    headers = {"Content-Type": "application/json"}
    if IMAGE_UPSTREAM_KEY:
        headers["Authorization"] = f"Bearer {IMAGE_UPSTREAM_KEY}"
    async with AsyncSession(timeout=120.0) as session:
        r = await session.post(IMAGE_UPSTREAM_URL, json=payload, headers=headers)
        if r.status_code >= 400:
            raise HTTPException(status_code=r.status_code, detail=r.text)
        data = r.json()
        return data.get("data") or []


async def generate_images(prompt: str, size: str, n: int, model: str, response_format: str) -> list[dict]:
    """Return OpenAI-shaped ``data`` list of {url|b64_json, revised_prompt}."""
    if IMAGE_UPSTREAM_URL:
        return await _generate_via_upstream(prompt, size, n, model)
    urls = _generate_via_pollinations(prompt, size, n)
    out: list[dict] = []
    for u in urls:
        item: dict = {"revised_prompt": prompt}
        if response_format == "b64_json":
            try:
                b64, mime = await _fetch_image_b64(u)
                item["b64_json"] = b64
                item["_mime"] = mime  # stripped before HTTP JSON responses
            except Exception as exc:
                logger.warning(f"b64 fetch failed, falling back to url: {exc}")
                item["url"] = u
        else:
            item["url"] = u
        out.append(item)
    return out


def extract_prompt_from_messages(messages) -> str:
    """Pick the last user-turn text as the image prompt."""
    if not isinstance(messages, list):
        return ""
    for msg in reversed(messages):
        if not isinstance(msg, dict):
            continue
        if msg.get("role") != "user":
            continue
        content = msg.get("content")
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts = []
            for p in content:
                if isinstance(p, dict) and p.get("type") in ("text", "input_text") and p.get("text"):
                    parts.append(str(p["text"]))
                elif isinstance(p, str):
                    parts.append(p)
            if parts:
                return "\n".join(parts).strip()
    return ""


async def chat_completion_as_image(request_data: dict) -> dict:
    """Turn a chat-completions request into an image-generation response.

    Returns an OpenAI chat completion payload whose assistant message embeds
    the generated image(s) as markdown so that clients like Open WebUI render
    them inline.
    """
    model = str(request_data.get("model") or "dall-e-3")
    size = str(request_data.get("size") or "1024x1024")
    n = int(request_data.get("n") or 1)
    prompt = extract_prompt_from_messages(request_data.get("messages"))
    if not prompt:
        raise HTTPException(status_code=400, detail="no user prompt found for image generation")

    chat_fmt = "url" if IMAGE_CHAT_EMBED in ("url", "link", "external") else "b64_json"
    try:
        data = await generate_images(prompt, size, n, model, response_format=chat_fmt)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"image generation failed: {exc}")
        raise HTTPException(status_code=502, detail=f"image backend error: {exc}")

    pieces = []
    for idx, item in enumerate(data, start=1):
        url = item.get("url")
        if url:
            pieces.append(f"![image {idx}]({url})")
        elif item.get("b64_json"):
            mime = (item.get("_mime") or "image/png").split(";")[0].strip()
            if not mime.startswith("image/"):
                mime = "image/png"
            pieces.append(f"![image {idx}](data:{mime};base64,{item['b64_json']})")
    body = f"已为你生成图片：\n\n" + "\n\n".join(pieces) if pieces else "图片生成失败"

    return {
        "id": f"chatcmpl-img-{uuid.uuid4().hex[:16]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": body},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": len(prompt), "completion_tokens": 0, "total_tokens": len(prompt)},
    }


@app.post(f"/{api_prefix}/v1/images/generations" if api_prefix else "/v1/images/generations")
async def images_generations(request: Request, credentials: HTTPAuthorizationCredentials = Security(security_scheme)):
    _ = credentials  # any bearer accepted; upstream key (if any) comes from env
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail={"error": "Invalid JSON body"})
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail={"error": "body must be a JSON object"})

    prompt = str(body.get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail={"error": "prompt is required"})
    size = str(body.get("size") or "1024x1024")
    n = int(body.get("n") or 1)
    model = str(body.get("model") or "dall-e-3")
    response_format = str(body.get("response_format") or "url")
    if response_format not in ("url", "b64_json"):
        response_format = "url"

    try:
        data = await generate_images(prompt, size, n, model, response_format)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"image generation failed: {exc}")
        raise HTTPException(status_code=502, detail=f"image backend error: {exc}")

    for row in data:
        row.pop("_mime", None)

    return JSONResponse({"created": int(time.time()), "data": data})


@app.get(f"/{api_prefix}/v1/images/generations" if api_prefix else "/v1/images/generations")
async def images_generations_hint():
    return JSONResponse(
        {
            "detail": "只接受 POST。Body 示例：{\"model\":\"dall-e-3\",\"prompt\":\"一只戴帽子的柴犬\",\"n\":1,\"size\":\"1024x1024\"}",
            "method_required": "POST",
        }
    )
