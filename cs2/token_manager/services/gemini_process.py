"""
Gemini 单进程多账户管理。

旧架构: 每个 cookie → Popen 启动一个独立 gemini-api 进程 (多进程)
新架构: 启动 1 个 gemini-api 主进程 (空 pool), 每个 cookie 通过 HTTP POST /admin/accounts 同步到 pool

对外接口 (start_instance / stop_instance / restart_instance) 保持签名不变,
内部实现换成 HTTP 调用.
"""
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

from sqlalchemy.orm import Session


def _default_gemini_api_dir() -> str:
    return os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "gemini-api"))


GEMINI_API_DIR = os.environ.get("GEMINI_API_DIR") or _default_gemini_api_dir()
GEMINI_DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data", "gemini_main")
os.makedirs(GEMINI_DATA_DIR, exist_ok=True)

# 固定主进程端口 (单进程模式)
MAIN_PORT = 6100
# 外部 URL 优先 (容器部署时指向 compose 网络的 gemini-api)
MAIN_BASE = os.environ.get("GEMINI_API_URL", f"http://127.0.0.1:{MAIN_PORT}").rstrip("/")
# 标识: 若显式设了 GEMINI_API_URL, 认为 gemini-api 在外部容器, token_manager 自己不 Popen
EXTERNAL_GEMINI = bool(os.environ.get("GEMINI_API_URL"))

if sys.platform == "win32":
    GEMINI_BIN = os.path.join(GEMINI_API_DIR, "gemini-api.exe")
else:
    GEMINI_BIN = os.path.join(GEMINI_API_DIR, "gemini-api-linux")

# 主进程 subprocess.Popen 句柄 (全模块单例)
_main_proc: subprocess.Popen | None = None


# -------------------- 主进程生命周期 --------------------

def _port_in_use(port: int) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


def _wait_ready(timeout: int = 60) -> bool:
    """等 gemini-api /health 返回 200"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = urllib.request.urlopen(f"{MAIN_BASE}/health", timeout=2)
            if r.status == 200:
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def ensure_main_api() -> subprocess.Popen | None:
    """确保主 gemini-api 进程在跑. 返回 Popen 句柄 (或 None 表示失败)"""
    global _main_proc

    # 外部模式: gemini-api 在别的容器, 不 Popen, 只靠 URL 健康检查
    if EXTERNAL_GEMINI:
        if _wait_ready(timeout=30):
            print(f"[gemini_process] external gemini-api reachable at {MAIN_BASE}")
        else:
            print(f"[gemini_process] WARNING external gemini-api not ready at {MAIN_BASE}")
        return None

    # 已有句柄且存活
    if _main_proc is not None and _main_proc.poll() is None:
        return _main_proc

    # 端口已被占 (可能是上次留下的孤儿进程) → 假设它是我们的, 不重启
    if _port_in_use(MAIN_PORT):
        print(f"[gemini_process] port {MAIN_PORT} already in use, adopting existing process")
        return None  # 没句柄, 但端口有人服务

    # 启动新进程
    if not os.path.exists(GEMINI_BIN):
        print(f"[gemini_process] binary not found: {GEMINI_BIN}")
        return None

    env = os.environ.copy()
    env["PORT"] = str(MAIN_PORT)
    env["APP_ENV"] = "production"
    env["RATE_LIMIT_ENABLED"] = "false"
    env["LOG_LEVEL"] = "info"
    env["GEMINI_DATA_DIR"] = GEMINI_DATA_DIR
    # 空启动: 不传 PSID/PSIDTS, 让 pool 从磁盘或 admin API 填充
    env.pop("GEMINI_1PSID", None)
    env.pop("GEMINI_1PSIDTS", None)

    # 用文件存 stdout/stderr 避免 PIPE 缓冲堵塞导致进程挂起
    log_dir = os.path.join(GEMINI_DATA_DIR, "logs")
    os.makedirs(log_dir, exist_ok=True)
    stdout_f = open(os.path.join(log_dir, "stdout.log"), "ab", buffering=0)
    stderr_f = open(os.path.join(log_dir, "stderr.log"), "ab", buffering=0)
    try:
        _main_proc = subprocess.Popen(
            [GEMINI_BIN],
            cwd=GEMINI_DATA_DIR,
            env=env,
            stdout=stdout_f,
            stderr=stderr_f,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        print(f"[gemini_process] started main gemini-api pid={_main_proc.pid} port={MAIN_PORT}")
        if not _wait_ready(timeout=30):
            print(f"[gemini_process] main gemini-api not ready after 30s")
        return _main_proc
    except Exception as e:
        print(f"[gemini_process] failed to start main gemini-api: {e}")
        return None


def stop_main_api() -> None:
    """停止主 gemini-api 进程 (应用关闭时用)"""
    global _main_proc
    if _main_proc is not None and _main_proc.poll() is None:
        try:
            _main_proc.terminate()
            _main_proc.wait(timeout=5)
        except Exception:
            try:
                _main_proc.kill()
            except Exception:
                pass
    _main_proc = None


# -------------------- HTTP 同步到 /admin/accounts --------------------

def _http(method: str, path: str, body: dict | None = None, timeout: int = 15) -> tuple[int, dict | str | None]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"{MAIN_BASE}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
        raw = resp.read().decode()
        try:
            return resp.status, json.loads(raw)
        except Exception:
            return resp.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw
    except Exception as e:
        return 0, str(e)


def _post_account(token) -> tuple[int, dict | str]:
    """把一个 DB Token 注入 gemini-api pool (用 Token.id 作为 account id)"""
    body = {
        "id": str(token.id),
        "name": token.account_name or token.display_token or f"account-{token.id}",
        "psid": token.psid,
        "psidts": token.psidts,
        "proxy_url": token.proxy_url or "",
    }
    return _http("POST", "/admin/accounts", body)


def _put_account(token) -> tuple[int, dict | str]:
    body = {
        "name": token.account_name or "",
        "psid": token.psid,
        "psidts": token.psidts,
        "proxy_url": token.proxy_url or "",
    }
    return _http("PUT", f"/admin/accounts/{token.id}", body)


def _delete_account(token_id: int) -> tuple[int, dict | str]:
    return _http("DELETE", f"/admin/accounts/{token_id}")


# -------------------- 公开 API (保留签名兼容 routers) --------------------

def get_running_instances(db: Session):
    """返回 DB 里 gemini_status='running' 的 Gemini token 列表，供 /gemini-proxy/v1/* 代理 round-robin。"""
    from models import Token
    return db.query(Token).filter(
        Token.provider == "gemini",
        Token.gemini_status == "running",
    ).all()


def start_instance(db: Session, token_id: int) -> dict:
    """启用一个 Gemini token. 单进程模式 = 把 cookie 注入 pool"""
    from models import Token, AuditLog

    token = db.query(Token).filter(Token.id == token_id).first()
    if not token or token.provider != "gemini":
        return {"error": "Token not found or not Gemini provider"}
    if not token.psid or not token.psidts:
        return {"error": "Missing PSID or PSIDTS"}

    ensure_main_api()

    # 如果 pool 里已有此 id, 用 PUT 更新; 否则 POST 添加
    status, _ = _http("GET", f"/admin/accounts/{token.id}")
    if status == 200:
        code, resp = _put_account(token)
    else:
        code, resp = _post_account(token)

    # 撞 409 (account with this psid already exists id=N) → 把孤儿删掉重试
    if code == 409:
        import re
        m = re.search(r"id=(\w+)", str(resp))
        if m and m.group(1) != str(token.id):
            _http("DELETE", f"/admin/accounts/{m.group(1)}")
            code, resp = _post_account(token)

    if code not in (200, 201):
        token.gemini_status = "error"
        token.last_error = f"sync to pool failed: {code} {str(resp)[:200]}"
        db.commit()
        return {"error": token.last_error}

    main_pid = _main_proc.pid if _main_proc is not None else 0
    token.gemini_port = MAIN_PORT
    token.gemini_pid = main_pid
    token.gemini_status = "running"
    token.last_error = None
    token.updated_at = datetime.utcnow()
    db.commit()

    AuditLog.__call__ if hasattr(AuditLog, "__call__") else None
    log = AuditLog(action="gemini_sync_add", target=token.display_token, detail=f"pool id={token.id}")
    db.add(log)
    db.commit()

    return {"ok": True, "port": MAIN_PORT, "pid": main_pid, "account_id": str(token.id)}


def stop_instance(db: Session, token_id: int) -> dict:
    """从 pool 里移除该账户 (不杀主进程)"""
    from models import Token, AuditLog

    token = db.query(Token).filter(Token.id == token_id).first()
    if not token:
        return {"error": "Token not found"}

    code, resp = _delete_account(token_id)
    # 404 也算成功 (本来就没在 pool)
    if code not in (200, 404):
        return {"error": f"sync DELETE failed: {code} {str(resp)[:200]}"}

    token.gemini_status = "stopped"
    token.gemini_pid = None
    token.updated_at = datetime.utcnow()
    db.commit()

    log = AuditLog(action="gemini_sync_remove", target=token.display_token)
    db.add(log)
    db.commit()

    return {"ok": True}


def restart_instance(db: Session, token_id: int) -> dict:
    """等价于: 从 pool 移除 + 重新加入 (会触发 inner client 重建)"""
    stop_instance(db, token_id)
    time.sleep(0.3)
    return start_instance(db, token_id)


def check_health(db: Session, token_id: int) -> dict:
    """查询账户在 pool 里的状态"""
    from models import Token

    token = db.query(Token).filter(Token.id == token_id).first()
    if not token:
        return {"error": "Token not found"}
    status, resp = _http("GET", f"/admin/accounts/{token_id}")
    if status != 200:
        token.gemini_status = "error"
        db.commit()
        return {"error": f"pool returned {status}", "detail": resp}
    data = resp.get("data") if isinstance(resp, dict) else None
    pool_status = (data or {}).get("status", "unknown")
    token.gemini_status = "running" if pool_status == "active" else pool_status
    db.commit()
    return {"ok": True, "pool_status": pool_status, "detail": data}


def selfcheck_instance(db: Session, token_id: int) -> dict:
    """自检返回的 status 字段使用 UI 约定的取值:
       ok / cookie_invalid / provider_not_ready / port_dead / not_found / exception
    """
    from models import Token

    token = db.query(Token).filter(Token.id == token_id).first()
    if not token or token.provider != "gemini":
        return {"ok": False, "status": "not_found", "reason": "token not found"}

    # 1. 确保主 API 在跑
    ensure_main_api()

    # 2. 查 pool 状态
    st, resp = _http("GET", f"/admin/accounts/{token_id}")
    if st == 404:
        # 可能没同步进 pool, 先注入
        c, _ = _post_account(token)
        if c not in (200, 201):
            return {"ok": False, "status": "provider_not_ready", "reason": f"sync to pool failed: {c}"}
        st, resp = _http("GET", f"/admin/accounts/{token_id}")

    if st != 200:
        return {"ok": False, "status": "provider_not_ready", "reason": f"pool GET failed: {st} {str(resp)[:200]}"}

    data = resp.get("data") if isinstance(resp, dict) else {}
    pool_status = (data or {}).get("status", "unknown")

    # pool 状态 dead/cooldown -> cookie 大概率失效
    if pool_status == "dead":
        token.gemini_status = "error"
        token.last_error = (data or {}).get("last_error") or "account dead in pool"
        db.commit()
        return {"ok": False, "status": "cookie_invalid", "reason": token.last_error, "port": MAIN_PORT}
    if pool_status in ("cooldown", "disabled"):
        token.gemini_status = pool_status
        token.last_error = (data or {}).get("last_error") or f"pool status = {pool_status}"
        db.commit()
        return {"ok": False, "status": "exception", "reason": token.last_error, "port": MAIN_PORT}

    # 3. active 状态再做一次实际 chat 测试
    import json as _json
    import urllib.error
    import urllib.request
    body = _json.dumps({
        "model": "gemini-2.5-flash",
        "messages": [{"role": "user", "content": "Reply with just: ok"}],
    }).encode()
    req = urllib.request.Request(
        f"{MAIN_BASE}/openai/v1/chat/completions",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    try:
        r = urllib.request.urlopen(req, timeout=30)
        raw = r.read().decode()
        try:
            d = _json.loads(raw)
            reply = d["choices"][0]["message"]["content"][:100]
        except Exception:
            reply = raw[:200]
        token.gemini_status = "running"
        token.last_tested_at = datetime.utcnow()
        # 成功也写 last_error (加 ✓ 前缀), 直接在 UI "最近错误" 列显示
        ts = token.last_tested_at.strftime("%m-%d %H:%M:%S")
        token.last_error = f"✓ 自检通过 @ {ts}"
        db.commit()
        # UI 约定: status="ok" 表示自检通过
        return {
            "ok": True,
            "status": "ok",
            "reply": reply,
            "port": MAIN_PORT,
            "models_count": (data or {}).get("use_count", 0),
            "probe_status": 200,
        }
    except urllib.error.HTTPError as e:
        err_body = e.read().decode(errors="replace")[:300]
        token.gemini_status = "error"
        token.last_error = f"chat HTTP {e.code}: {err_body}"
        db.commit()
        # 根据 HTTP code 判断: 5xx cookie 问题, 其他 exception
        status = "cookie_invalid" if e.code in (401, 403) or "1060" in err_body else "exception"
        return {
            "ok": False,
            "status": status,
            "reason": token.last_error,
            "port": MAIN_PORT,
            "probe_status": e.code,
        }
    except Exception as e:
        token.gemini_status = "error"
        token.last_error = f"chat exception: {str(e)[:200]}"
        db.commit()
        # 超时通常是 cookie / 代理问题 (站在用户角度)
        reason_lower = str(e).lower()
        if "timed out" in reason_lower or "timeout" in reason_lower:
            status = "cookie_invalid"
        else:
            status = "exception"
        return {
            "ok": False,
            "status": status,
            "reason": token.last_error,
            "port": MAIN_PORT,
        }


def reset_status(db: Session, token_id: int) -> dict:
    """管理操作: 把账户从 dead/cooldown 恢复到 active"""
    code, resp = _http("POST", f"/admin/accounts/{token_id}/reset")
    if code != 200:
        return {"error": f"reset failed: {code} {str(resp)[:200]}"}
    from models import Token
    token = db.query(Token).filter(Token.id == token_id).first()
    if token:
        token.gemini_status = "running"
        token.last_error = None
        db.commit()
    return {"ok": True}


# -------------------- 启动时批量同步 --------------------

def sync_all_tokens(db: Session) -> dict:
    """启动时调用: 把 DB 所有 Gemini token 同步到 gemini-api pool"""
    from models import Token

    ensure_main_api()
    if not _wait_ready(timeout=30):
        return {"error": "main gemini-api not ready"}

    tokens = db.query(Token).filter(Token.provider == "gemini").all()
    added, updated, failed = 0, 0, 0
    for t in tokens:
        if not t.psid or not t.psidts:
            failed += 1
            continue
        # 先检查 pool 里是否已有
        st, _ = _http("GET", f"/admin/accounts/{t.id}")
        if st == 200:
            c, _ = _put_account(t)
            if c == 200:
                updated += 1
            else:
                failed += 1
        else:
            c, _ = _post_account(t)
            if c in (200, 201):
                added += 1
                t.gemini_port = MAIN_PORT
                t.gemini_pid = _main_proc.pid if _main_proc is not None else 0
                t.gemini_status = "running"
            else:
                failed += 1

    db.commit()
    print(f"[gemini_process] sync complete: added={added} updated={updated} failed={failed} total={len(tokens)}")
    return {"added": added, "updated": updated, "failed": failed, "total": len(tokens)}


# -------------------- 兼容旧 API (避免其他模块调用时崩溃) --------------------

def _find_free_port(db: Session) -> int:
    """兼容旧接口: 单进程模式下永远返回 MAIN_PORT"""
    return MAIN_PORT


def _instance_dir(token_id: int) -> str:
    """兼容旧接口"""
    return GEMINI_DATA_DIR


def _kill_port_squatter(port: int) -> list:
    """兼容旧接口"""
    return []
