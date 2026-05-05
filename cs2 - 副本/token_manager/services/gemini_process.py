"""Manage gemini-api Go processes: start/stop/restart per token."""
import os
import sys
import signal
import socket
import subprocess
import shutil
from datetime import datetime
from sqlalchemy.orm import Session

def _default_gemini_api_dir() -> str:
    return os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "gemini-api"))


GEMINI_API_DIR = os.environ.get("GEMINI_API_DIR") or _default_gemini_api_dir()
GEMINI_DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data", "gemini_instances")
# 与 token_manager(5010)、chat2api(常见 5005) 错开；每台实例一个端口，在此区间内占用
BASE_PORT = 6100
MAX_PORT = 6999

if sys.platform == "win32":
    GEMINI_BIN = os.path.join(GEMINI_API_DIR, "gemini-api.exe")
else:
    GEMINI_BIN = os.path.join(GEMINI_API_DIR, "gemini-api-linux")

_processes = {}


def _find_free_port(db: Session) -> int:
    """Find an available port not assigned to any active Gemini token."""
    from models import Token
    used = set(
        t.gemini_port for t in db.query(Token).filter(
            Token.provider == "gemini",
            Token.gemini_port != None
        ).all()
    )
    for port in range(BASE_PORT, MAX_PORT + 1):
        if port not in used:
            return port
    return None


def _instance_dir(token_id: int) -> str:
    d = os.path.join(GEMINI_DATA_DIR, f"instance_{token_id}")
    os.makedirs(d, exist_ok=True)
    return d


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


def _kill_port_squatter(port: int) -> list:
    """Kill any leftover gemini-api process holding the given port.

    Returns a list of killed PIDs (best-effort; empty if none / not supported).
    """
    killed = []
    if sys.platform == "win32":
        try:
            out = subprocess.run(
                ["netstat", "-ano", "-p", "tcp"],
                capture_output=True, text=True, timeout=5,
            ).stdout
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 5 and f":{port}" in parts[1] and parts[3].upper() == "LISTENING":
                    pid = parts[-1]
                    if pid.isdigit() and int(pid) != os.getpid():
                        subprocess.run(["taskkill", "/F", "/PID", pid],
                                       capture_output=True, timeout=5)
                        killed.append(int(pid))
        except Exception:
            pass
        return killed

    try:
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            pid = int(entry)
            if pid == os.getpid():
                continue
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    cmd = f.read().replace(b"\x00", b" ").decode("utf-8", "ignore")
            except Exception:
                continue
            if "gemini-api" not in cmd:
                continue
            try:
                with open(f"/proc/{pid}/net/tcp", "r") as f:
                    tcp = f.read()
            except Exception:
                tcp = ""
            hex_port = f":{port:04X}"
            if hex_port in tcp:
                try:
                    os.kill(pid, signal.SIGKILL)
                    killed.append(pid)
                except Exception:
                    pass
    except Exception:
        pass
    return killed


def _write_env(instance_dir: str, psid: str, psidts: str, port: int):
    env_path = os.path.join(instance_dir, ".env")
    with open(env_path, "w", encoding="utf-8") as f:
        f.write(f"PORT={port}\n")
        f.write(f"LOG_LEVEL=info\n")
        f.write(f"APP_ENV=production\n")
        f.write(f"RATE_LIMIT_ENABLED=false\n")
        f.write(f"GEMINI_1PSID={psid}\n")
        f.write(f"GEMINI_1PSIDTS={psidts}\n")
        f.write(f"GEMINI_REFRESH_INTERVAL=1440\n")
        f.write(f"GEMINI_MAX_RETRIES=3\n")


def start_instance(db: Session, token_id: int) -> dict:
    """Start a gemini-api instance for a specific Gemini token."""
    from models import Token, AuditLog

    token = db.query(Token).filter(Token.id == token_id).first()
    if not token or token.provider != "gemini":
        return {"error": "Token not found or not Gemini provider"}

    if not token.psid or not token.psidts:
        return {"error": "Missing PSID or PSIDTS"}

    existing_pid = token.gemini_pid
    if existing_pid and existing_pid in _processes and _processes[existing_pid].poll() is None:
        return {"error": "Instance already running"}

    port = token.gemini_port or _find_free_port(db)
    if not port:
        return {"error": "No available port"}

    instance_dir = _instance_dir(token_id)
    _write_env(instance_dir, token.psid, token.psidts, port)

    if _port_in_use(port):
        if existing_pid and existing_pid in _processes and _processes[existing_pid].poll() is None:
            token.gemini_status = "running"
            token.updated_at = datetime.utcnow()
            db.commit()
            return {"ok": True, "port": port, "pid": existing_pid, "adopted": True}
        killed = _kill_port_squatter(port)
        if killed:
            import time as _t
            _t.sleep(0.5)

    use_go_run = not os.path.exists(GEMINI_BIN)

    try:
        if use_go_run:
            cmd = ["go", "run", "./cmd/server"]
            cwd = GEMINI_API_DIR
        else:
            cmd = [GEMINI_BIN]
            cwd = instance_dir

        env = os.environ.copy()
        env["PORT"] = str(port)
        env["GEMINI_1PSID"] = token.psid
        env["GEMINI_1PSIDTS"] = token.psidts
        env["GEMINI_REFRESH_INTERVAL"] = "1440"
        env["GEMINI_MAX_RETRIES"] = "3"
        env["APP_ENV"] = "production"
        env["RATE_LIMIT_ENABLED"] = "false"
        env["LOG_LEVEL"] = "info"

        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )

        _processes[proc.pid] = proc

        token.gemini_port = port
        token.gemini_pid = proc.pid
        token.gemini_status = "running"
        token.last_error = None
        token.updated_at = datetime.utcnow()
        db.commit()

        log = AuditLog(action="gemini_start", target=token.display_token,
                       detail=f"port={port} pid={proc.pid}")
        db.add(log)
        db.commit()

        return {"ok": True, "port": port, "pid": proc.pid}

    except Exception as e:
        token.gemini_status = "error"
        token.last_error = str(e)[:200]
        db.commit()
        return {"error": str(e)}


def stop_instance(db: Session, token_id: int) -> dict:
    """Stop a gemini-api instance."""
    from models import Token, AuditLog

    token = db.query(Token).filter(Token.id == token_id).first()
    if not token:
        return {"error": "Token not found"}

    pid = token.gemini_pid
    if pid and pid in _processes:
        proc = _processes[pid]
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        del _processes[pid]

    elif pid:
        try:
            if sys.platform == "win32":
                os.system(f"taskkill /F /PID {pid} >nul 2>&1")
            else:
                os.kill(pid, signal.SIGTERM)
        except Exception:
            pass

    token.gemini_pid = None
    token.gemini_status = "stopped"
    token.updated_at = datetime.utcnow()
    db.commit()

    log = AuditLog(action="gemini_stop", target=token.display_token)
    db.add(log)
    db.commit()

    return {"ok": True}


def restart_instance(db: Session, token_id: int) -> dict:
    stop_instance(db, token_id)
    return start_instance(db, token_id)


def check_health(db: Session, token_id: int) -> dict:
    """Check if the gemini-api instance is responsive."""
    import httpx

    token = db.query(Token).filter(Token.id == token_id).first()
    if not token or not token.gemini_port:
        return {"healthy": False, "reason": "no port assigned"}

    try:
        r = httpx.get(f"http://127.0.0.1:{token.gemini_port}/health", timeout=5)
        return {"healthy": r.status_code == 200, "status_code": r.status_code}
    except Exception as e:
        token.gemini_status = "error"
        token.last_error = str(e)[:100]
        db.commit()
        return {"healthy": False, "reason": str(e)[:100]}


def selfcheck_instance(db: Session, token_id: int) -> dict:
    """Deep self-check: process + port + Gemini provider + cookie validity.

    Returns a dict with human-readable ``status`` (ok / port_dead / cookie_invalid
    / provider_not_ready / unknown), ``ok`` bool, and diagnostic fields.
    Also persists the result to token.gemini_status / token.last_error.
    """
    import httpx
    from models import Token

    token = db.query(Token).filter(Token.id == token_id).first()
    if not token or token.provider != "gemini":
        return {"ok": False, "status": "not_found", "reason": "token not found"}

    result = {
        "ok": False,
        "status": "unknown",
        "port": token.gemini_port,
        "pid": token.gemini_pid,
        "process_alive": False,
        "port_listening": False,
        "models_count": 0,
        "reason": "",
    }

    port = token.gemini_port
    if not port:
        result.update(status="port_dead", reason="no port assigned (instance never started)")
        token.gemini_status = "error"
        token.last_error = result["reason"]
        db.commit()
        return result

    pid = token.gemini_pid
    if pid:
        if pid in _processes:
            result["process_alive"] = _processes[pid].poll() is None
        else:
            try:
                os.kill(pid, 0)
                result["process_alive"] = True
            except Exception:
                result["process_alive"] = False

    result["port_listening"] = _port_in_use(port)
    if not result["port_listening"]:
        result.update(status="port_dead", reason="port not listening (process not running)")
        token.gemini_status = "error"
        token.last_error = result["reason"]
        db.commit()
        return result

    models_url = f"http://127.0.0.1:{port}/openai/v1/models"
    try:
        r = httpx.get(models_url, timeout=5.0)
        if r.status_code != 200:
            result.update(status="provider_not_ready",
                          reason=f"/models returned HTTP {r.status_code}: {r.text[:120]}")
            token.gemini_status = "error"
            token.last_error = result["reason"][:200]
            db.commit()
            return result
        data = (r.json() or {}).get("data") or []
        result["models_count"] = len(data)
        if not data:
            result.update(status="cookie_invalid",
                          reason="Gemini provider 未初始化成功（cookie 可能已失效或缺少 __Secure-1PSIDTS）")
            token.gemini_status = "error"
            token.last_error = "cookie invalid: provider not initialized (models empty)"
            db.commit()
            return result
    except Exception as e:
        result.update(status="provider_not_ready", reason=f"query /models failed: {str(e)[:150]}")
        token.gemini_status = "error"
        token.last_error = result["reason"][:200]
        db.commit()
        return result

    chat_url = f"http://127.0.0.1:{port}/openai/v1/chat/completions"
    probe_model = data[0].get("id") if isinstance(data[0], dict) else "gemini-2.5-flash"
    try:
        r2 = httpx.post(
            chat_url,
            json={
                "model": probe_model,
                "messages": [{"role": "user", "content": "ping"}],
                "max_tokens": 4,
                "stream": False,
            },
            timeout=20.0,
        )
        result["probe_status"] = r2.status_code
        result["probe_model"] = probe_model
        if r2.status_code == 200:
            result.update(ok=True, status="ok", reason="")
            token.gemini_status = "running"
            token.last_error = None
            db.commit()
            return result
        body = r2.text[:200]
        lower = body.lower()
        if "cookie" in lower or "auth" in lower or "unauthor" in lower:
            result.update(status="cookie_invalid",
                          reason=f"chat probe HTTP {r2.status_code}: {body}")
            token.gemini_status = "error"
            token.last_error = f"cookie invalid: {body}"[:200]
        else:
            result.update(status="provider_not_ready",
                          reason=f"chat probe HTTP {r2.status_code}: {body}")
            token.gemini_status = "error"
            token.last_error = result["reason"][:200]
        db.commit()
        return result
    except Exception as e:
        result.update(status="provider_not_ready", reason=f"chat probe failed: {str(e)[:150]}")
        token.gemini_status = "error"
        token.last_error = result["reason"][:200]
        db.commit()
        return result


def get_running_instances(db: Session) -> list:
    """Get all running Gemini instances."""
    from models import Token
    return db.query(Token).filter(
        Token.provider == "gemini",
        Token.gemini_status == "running",
        Token.gemini_port != None,
    ).all()


def cleanup_dead_processes(db: Session):
    """Check all running/error instances and sync DB state with reality.

    Rules:
      - If we still track the subprocess in ``_processes``, use ``proc.poll()``.
      - Otherwise, fall back to both ``os.kill(pid, 0)`` AND a TCP port probe;
        treat the instance as alive if *either* check passes. This avoids false
        negatives after uvicorn restarts, across PID namespaces, or when the DB
        holds a stale PID but a working server is still serving the port.
      - If the process is clearly dead but the port is still in use (orphan
        from a previous run), don't mark as error - just repair ``gemini_pid``
        so the UI reflects reality.
    """
    from models import Token
    tokens = db.query(Token).filter(
        Token.provider == "gemini",
        Token.gemini_status.in_(["running", "error"]),
    ).all()
    for token in tokens:
        port = token.gemini_port
        pid = token.gemini_pid

        if pid and pid in _processes:
            proc = _processes[pid]
            if proc.poll() is not None:
                rc = proc.returncode
                stderr_tail = ""
                try:
                    if proc.stderr is not None:
                        stderr_tail = proc.stderr.read().decode("utf-8", "ignore")[-200:]
                except Exception:
                    pass
                del _processes[pid]

                if port and _port_in_use(port):
                    token.gemini_status = "running"
                else:
                    token.gemini_status = "error"
                    token.last_error = (
                        f"Process exited (code={rc}); {stderr_tail}".strip()[:200]
                        if stderr_tail else f"Process exited with code {rc}"
                    )
                    token.gemini_pid = None
            else:
                if token.gemini_status != "running":
                    token.gemini_status = "running"
            continue

        pid_alive = False
        if pid:
            try:
                if sys.platform == "win32":
                    result = subprocess.run(
                        ["tasklist", "/FI", f"PID eq {pid}"],
                        capture_output=True, text=True, timeout=5,
                    )
                    pid_alive = str(pid) in result.stdout
                else:
                    os.kill(pid, 0)
                    pid_alive = True
            except (OSError, subprocess.TimeoutExpired):
                pid_alive = False

        port_alive = bool(port and _port_in_use(port))

        if pid_alive or port_alive:
            if token.gemini_status != "running":
                token.gemini_status = "running"
            if not pid_alive and port_alive:
                token.last_error = None
            continue

        if token.gemini_status != "error":
            token.gemini_status = "error"
            token.last_error = (
                f"Process {pid} not found (likely crashed or orphaned)"
                if pid else "Process not running and port not listening"
            )
        token.gemini_pid = None
    db.commit()
