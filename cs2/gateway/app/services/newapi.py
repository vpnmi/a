"""转发请求到 newapi"""
import httpx
from typing import Dict, Any
from fastapi import Request, Response
from ..config import settings


# 全局 httpx 客户端，复用连接池 (HTTP/2 + TLS keep-alive 大幅省 handshake)
_LIMITS = httpx.Limits(max_keepalive_connections=20, max_connections=100, keepalive_expiry=300)
_client = httpx.AsyncClient(
    timeout=httpx.Timeout(connect=5, read=180, write=10, pool=5),
    limits=_LIMITS,
    http2=True,
)
_streaming_client = httpx.AsyncClient(
    timeout=httpx.Timeout(connect=5, read=300, write=10, pool=5),
    limits=_LIMITS,
    http2=True,
)


async def forward(request: Request, path: str) -> Response:
    """
    转发到 newapi.
    OpenWebUI 来的 Authorization 是 gateway 的 trust token, 我们要换成 newapi 的 master key.
    """
    url = settings.newapi_base_url.rstrip("/") + "/v1/" + path.lstrip("/")

    # 复制 header, 但替换 Authorization
    headers: Dict[str, str] = {}
    for k, v in request.headers.items():
        kl = k.lower()
        # 跳掉 host (httpx 会自己设)
        if kl in ("host", "content-length", "connection"):
            continue
        # 替换 auth
        if kl == "authorization":
            continue
        headers[k] = v
    if settings.newapi_master_key:
        headers["Authorization"] = f"Bearer {settings.newapi_master_key}"

    body = await request.body()

    try:
        resp = await _client.request(
            request.method,
            url,
            headers=headers,
            content=body,
        )
    except httpx.RequestError as e:
        raise RuntimeError(f"newapi unreachable: {e}")

    # 透传
    out_headers = {}
    for k, v in resp.headers.items():
        kl = k.lower()
        if kl in ("content-length", "content-encoding", "transfer-encoding", "connection"):
            continue
        out_headers[k] = v

    return Response(
        content=resp.content,
        status_code=resp.status_code,
        headers=out_headers,
        media_type=resp.headers.get("content-type"),
    )


async def forward_streaming(request: Request, path: str):
    """SSE 流式转发"""
    url = settings.newapi_base_url.rstrip("/") + "/v1/" + path.lstrip("/")

    headers: Dict[str, str] = {}
    for k, v in request.headers.items():
        kl = k.lower()
        if kl in ("host", "content-length", "connection", "authorization"):
            continue
        headers[k] = v
    if settings.newapi_master_key:
        headers["Authorization"] = f"Bearer {settings.newapi_master_key}"

    body = await request.body()
    req = _streaming_client.build_request(request.method, url, headers=headers, content=body)
    resp = await _streaming_client.send(req, stream=True)
    return resp, None  # 全局 client, 调用方不应 close
