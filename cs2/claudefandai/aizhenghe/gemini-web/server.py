"""
Gemini Web Reverse Proxy → OpenAI 兼容端点
基于 HanaokaYuzu/Gemini-API (gemini-webapi)
"""
import os
import time
import json
import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import StreamingResponse, JSONResponse
from gemini_webapi import GeminiClient
from gemini_webapi.constants import Model as WebModel

client = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global client
    psid = os.getenv("GEMINI_1PSID", "").strip()
    psidts = os.getenv("GEMINI_1PSIDTS", "").strip()
    if not psid:
        raise RuntimeError("GEMINI_1PSID environment variable is required")

    client = GeminiClient(psid, psidts, proxy=None)
    try:
        await client.init(timeout=60, auto_close=False, verbose=False)
        print(f"Gemini client initialized; cookies will auto-refresh")
    except Exception as e:
        print(f"Failed to init: {e}")
        raise
    yield
    try:
        await client.close()
    except Exception:
        pass


app = FastAPI(title="gemini-web-proxy", lifespan=lifespan)

# 对外暴露的模型名（带 -web 后缀，标识走网页版）
EXPOSED = [
    "gemini-2.5-pro-web",
    "gemini-2.5-flash-web",
    "gemini-2.5-thinking-web",
]

# gemini-webapi 的 Model 枚举 (根据账号类型):
#   BASIC_*    普通 Google 账号 (免费)
#   PLUS_*     Gemini Plus 订阅
#   ADVANCED_* Gemini Advanced 订阅
# 这里先用 BASIC_* (兼容所有账号), 有 Advanced 订阅可切到 ADVANCED_*
MODEL_MAP = {
    "gemini-2.5-pro-web":   WebModel.BASIC_PRO,
    "gemini-2.5-flash-web": WebModel.BASIC_FLASH,
    "gemini-2.5-thinking-web": WebModel.BASIC_THINKING,
}


@app.get("/health")
async def health():
    return {"status": "ok", "client": bool(client)}


@app.get("/v1/models")
async def list_models():
    return {
        "object": "list",
        "data": [
            {"id": m, "object": "model", "owned_by": "gemini-web", "created": 0}
            for m in EXPOSED
        ],
    }


def _flatten_messages(messages):
    """把 OpenAI messages 拼成单个 prompt"""
    parts = []
    for m in messages:
        role = m.get("role", "user")
        content = m.get("content", "")
        if isinstance(content, list):
            content = "\n".join(
                c.get("text", "") for c in content if c.get("type") == "text"
            )
        tag = {"system": "[System]", "user": "[User]", "assistant": "[Assistant]"}.get(role, f"[{role}]")
        parts.append(f"{tag}\n{content}")
    return "\n\n".join(parts)


@app.post("/v1/chat/completions")
async def chat_completions(req: Request):
    body = await req.json()
    model_alias = body.get("model", "gemini-2.5-pro-web")
    messages = body.get("messages", [])
    stream = body.get("stream", False)

    prompt = _flatten_messages(messages)
    model = MODEL_MAP.get(model_alias, WebModel.BASIC_PRO)

    try:
        resp = await client.generate_content(prompt, model=model)
        text = resp.text or ""
    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={"error": {"message": str(e), "type": "gemini_web_error"}},
        )

    resp_id = f"chatcmpl-{int(time.time())}"
    created = int(time.time())

    if stream:
        async def gen():
            chunk = {
                "id": resp_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model_alias,
                "choices": [
                    {"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}
                ],
            }
            yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
            done = {
                "id": resp_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model_alias,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            }
            yield f"data: {json.dumps(done, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream")

    return {
        "id": resp_id,
        "object": "chat.completion",
        "created": created,
        "model": model_alias,
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }
