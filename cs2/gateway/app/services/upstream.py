"""转发到任意 OpenAI 兼容上游 (绕过 newapi).

判断标准: 平台的上游不在 newapi 同内网时使用 (比如 bridge 在中国家用机 + cloudflared).
跟 newapi.py 几乎一模一样, 只是 base_url + auth key 变成参数从 platforms 表取.

★ 性能关键: 复用全局 httpx.AsyncClient (HTTP/2 + connection pool + TLS keep-alive).
之前 streaming 每次 new 一个 client 导致跨国 TLS handshake 重做, 浪费 200-1500ms/次.
"""
import httpx
import asyncio
from typing import Dict, Tuple, Optional
from fastapi import Request, Response


# 全局复用客户端 — connection pool + TLS keep-alive 大幅省 cross-origin handshake.
# - HTTP/2 启用 (多路复用同一 TCP 连接), 跨国上游也能受益
# - 限制并发 (max_keepalive_connections + max_connections) 防资源失控
_LIMITS = httpx.Limits(max_keepalive_connections=20, max_connections=100, keepalive_expiry=300)
_client = httpx.AsyncClient(
    timeout=httpx.Timeout(connect=10, read=300, write=10, pool=5),
    limits=_LIMITS,
    http2=True,
)
_streaming_client = httpx.AsyncClient(
    timeout=httpx.Timeout(connect=10, read=600, write=10, pool=5),
    limits=_LIMITS,
    http2=True,
)


def _build_headers(request: Request, upstream_key: str) -> Dict[str, str]:
    headers: Dict[str, str] = {}
    for k, v in request.headers.items():
        kl = k.lower()
        if kl in ("host", "content-length", "connection", "authorization"):
            continue
        headers[k] = v
    if upstream_key:
        headers["Authorization"] = f"Bearer {upstream_key}"
    return headers


async def forward(upstream_url: str, upstream_key: str, request: Request, path: str) -> Response:
    """非流式转发. upstream_url 是不带 /v1 后缀的 base, path 是 'chat/completions' 等."""
    url = upstream_url.rstrip("/") + "/" + path.lstrip("/")
    headers = _build_headers(request, upstream_key)
    body = await request.body()

    try:
        resp = await _client.request(request.method, url, headers=headers, content=body)
    except httpx.RequestError as e:
        raise RuntimeError(f"upstream {upstream_url} unreachable: {e}")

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


async def forward_streaming(upstream_url: str, upstream_key: str, request: Request, path: str):
    """SSE 流式转发. 用全局 client (复用 connection), 返 (resp, None) 跟旧签名兼容,
    调用方 close 时 await client.aclose() 是 no-op (None.aclose 不存在 → 改成 if client: ...).
    """
    url = upstream_url.rstrip("/") + "/" + path.lstrip("/")
    headers = _build_headers(request, upstream_key)
    body = await request.body()
    req = _streaming_client.build_request(request.method, url, headers=headers, content=body)
    resp = await _streaming_client.send(req, stream=True)
    return resp, None  # client 是全局, 调用方不应 close


# 后台预热: 启动时建立到 bridge / 其他上游的 TLS 连接, 第一次请求不再付 handshake 成本.
_PREWARMED = False
async def prewarm(urls: Tuple[str, ...]):
    """对一组 upstream URL 发 HEAD 请求, 触发 TLS handshake + DNS 缓存."""
    global _PREWARMED
    if _PREWARMED: return
    _PREWARMED = True
    async def _one(u):
        try:
            await _client.head(u, timeout=httpx.Timeout(5))
        except Exception:
            pass
    await asyncio.gather(*[_one(u) for u in urls])
