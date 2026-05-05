"""Token health check by calling chat2api."""
import os
import time
import httpx
from datetime import datetime
from sqlalchemy.orm import Session


def _chat2api_chat_completions_url() -> str:
    base = (os.environ.get("CHAT2API_BASE_URL") or "http://127.0.0.1:5005").rstrip("/")
    return f"{base}/v1/chat/completions"


def _quick_timeout_seconds() -> float:
    try:
        return float(os.environ.get("TOKEN_TEST_QUICK_TIMEOUT_SEC", "25"))
    except Exception:
        return 25.0


def _full_timeout_seconds() -> float:
    try:
        return float(os.environ.get("TOKEN_TEST_FULL_TIMEOUT_SEC", "70"))
    except Exception:
        return 70.0


def _extract_error_text(resp: httpx.Response) -> str:
    try:
        if "application/json" in (resp.headers.get("content-type") or "").lower():
            data = resp.json()
            if isinstance(data, dict):
                detail = data.get("detail") or data.get("message") or data.get("error")
                if detail:
                    return str(detail)[:200]
            return str(data)[:200]
    except Exception:
        pass
    return (resp.text or "")[:200]


async def test_token(raw_token: str, model: str = "gpt-4o-mini", mode: str = "full",
                     proxy_url: str | None = None) -> dict:
    """Test a single token by sending it directly to chat2api.

    mode:
      - quick: fast smoke check, single attempt, short timeout
      - full: full non-stream completion check (slower but stricter)

    proxy_url: 如果非空, 通过 X-Proxy-Url header 让 chat2api 用该代理出去调 chatgpt.com.
    覆盖 chat2api 默认 .env PROXY_URL. 留空走全局.
    """
    token = (raw_token or "").strip()
    mode = (mode or "full").strip().lower()
    if mode not in ("quick", "full"):
        mode = "quick"
    # Guardrail: cookie/session blobs are not valid Bearer tokens for this path.
    if (";" in token and "=" in token) or token.startswith("{"):
        return {
            "success": False,
            "status_code": 401,
            "latency_ms": 0.0,
            "mode": mode,
            "error_msg": (
                "Token format invalid for Bearer auth. "
                "Use accessToken (starts with 'eyJ...'), not cookie/session JSON."
            ),
        }

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        # Health checks should be deterministic and fast; disable upstream retry fan-out.
        "X-No-Retry": "1",
    }
    if proxy_url:
        headers["X-Proxy-Url"] = proxy_url.strip()
    start = time.time()
    try:
        if mode == "quick":
            payload = {
                "model": model,
                "messages": [{"role": "user", "content": "ping"}],
                "stream": True,
                "max_tokens": 1,
            }
            timeout = httpx.Timeout(_quick_timeout_seconds(), connect=8.0)
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream(
                    "POST",
                    _chat2api_chat_completions_url(),
                    headers=headers,
                    json=payload,
                ) as resp:
                    if resp.status_code != 200:
                        detail = (await resp.aread()).decode(errors="ignore")[:200]
                        latency = round((time.time() - start) * 1000, 1)
                        return {
                            "success": False,
                            "status_code": resp.status_code,
                            "latency_ms": latency,
                            "mode": mode,
                            "error_msg": detail or "quick check failed",
                        }
                    # Consume only first SSE line; do not wait for full completion body.
                    got_first_sse = False
                    async for line in resp.aiter_lines():
                        if line and line.startswith("data: "):
                            got_first_sse = True
                            break
            latency = round((time.time() - start) * 1000, 1)
            return {
                "success": True,
                "status_code": 200,
                "latency_ms": latency,
                "mode": mode,
                "error_msg": None if got_first_sse else "stream opened but no token chunk observed",
            }

        payload = {
            "model": model,
            "messages": [{"role": "user", "content": "hi"}],
            "stream": False,
            "max_tokens": 5,
        }
        timeout = httpx.Timeout(_full_timeout_seconds(), connect=10.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            r = await client.post(_chat2api_chat_completions_url(), headers=headers, json=payload)
        latency = round((time.time() - start) * 1000, 1)
        success = r.status_code == 200
        return {
            "success": success,
            "status_code": r.status_code,
            "latency_ms": latency,
            "mode": mode,
            "error_msg": None if success else _extract_error_text(r),
        }
    except httpx.TimeoutException:
        latency = round((time.time() - start) * 1000, 1)
        timeout_s = _quick_timeout_seconds() if mode == "quick" else _full_timeout_seconds()
        return {
            "success": False,
            "status_code": 0,
            "latency_ms": latency,
            "mode": mode,
            "error_msg": f"chat2api request timed out ({int(timeout_s)}s).",
        }
    except Exception as e:
        latency = round((time.time() - start) * 1000, 1)
        msg = str(e).strip() or repr(e)
        return {
            "success": False,
            "status_code": 0,
            "latency_ms": latency,
            "mode": mode,
            "error_msg": msg[:200],
        }


def update_token_after_test(db: Session, token_obj, result: dict, settings: dict):
    """Update token status after health check."""
    from models import TokenLog
    from services.sync import write_back_to_files

    token_obj.last_tested_at = datetime.utcnow()
    token_obj.updated_at = datetime.utcnow()

    log = TokenLog(
        token_id=token_obj.id,
        display_token=token_obj.display_token,
        model=result.get("model", "gpt-4o-mini"),
        status_code=result["status_code"],
        latency_ms=result["latency_ms"],
        success=result["success"],
        error_msg=result.get("error_msg"),
    )
    db.add(log)

    if result["success"]:
        token_obj.fail_count = 0
        token_obj.last_error = None
        if token_obj.status in ("dead", "cooldown"):
            token_obj.status = "active"
            token_obj.cooldown_until = None
    else:
        token_obj.fail_count += 1
        token_obj.last_error = result.get("error_msg")
        status_code = result.get("status_code", 0)

        auto_kick = int(settings.get("auto_kick_threshold", 5))
        cooldown_minutes = int(settings.get("cooldown_minutes", 30))

        if status_code in (429, 403):
            from datetime import timedelta
            token_obj.status = "cooldown"
            token_obj.cooldown_until = datetime.utcnow() + timedelta(minutes=cooldown_minutes)
        elif token_obj.fail_count >= auto_kick:
            token_obj.status = "dead"

    db.commit()
    write_back_to_files(db)
