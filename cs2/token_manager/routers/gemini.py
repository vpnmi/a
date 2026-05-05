"""Gemini token management API + proxy layer."""
import json
import os
import re
from typing import Optional
from datetime import datetime

import httpx
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from database import get_db
from models import Token, AuditLog, Proxy
from services.sync import mask_token

router = APIRouter(tags=["gemini"])

_GOOGLE_BROWSER_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Cache-Control": "max-age=0",
    "Sec-Ch-Ua": '"Not_A Brand";v="8", "Chromium";v="120", "Google Chrome";v="120"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"Windows"',
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
}

_JSON_PREFIX = re.compile(r"^\)\]\}'\s*")


def extract_gemini_cookies(cookie_str: str) -> dict:
    """Extract __Secure-1PSID, __Secure-1PSIDTS, and optional email hint from cookie text."""
    import urllib.parse

    def _pick(raw: str, key: str) -> Optional[str]:
        # name=value in normal cookie header
        m = re.search(rf"{re.escape(key)}\s*=\s*([^;\s]+)", raw)
        if m:
            return m.group(1).strip().strip("'\"")
        # "name":"value" (when copied from JSON payload / encoded blobs)
        m = re.search(rf"[\"']{re.escape(key)}[\"']\s*[:=]\s*[\"']([^\"']+)", raw)
        if m:
            return m.group(1).strip().strip("'\"")
        return None

    # Some users paste URL-encoded / escaped cookie blobs (%3B, %3D, \u003d, etc.).
    candidates = []
    s = cookie_str or ""
    for _ in range(3):
        if not s or s in candidates:
            break
        candidates.append(s)
        s = urllib.parse.unquote(s)

    psid, psidts = None, None
    for text in candidates:
        normalized = (
            text.replace("\\u003d", "=")
            .replace("\\u003b", ";")
            .replace("\\u0026", "&")
            .replace("\u003d", "=")
            .replace("\u003b", ";")
            .replace("\u0026", "&")
            .replace("cookie:", "")
        )
        if not psid:
            psid = _pick(normalized, "__Secure-1PSID")
        if not psidts:
            psidts = _pick(normalized, "__Secure-1PSIDTS")
        if psid and psidts:
            break

    decoded = candidates[-1] if candidates else cookie_str
    email_hint = None
    email_match = re.search(r"[\w.+-]+@[\w.-]+\.\w{2,}", decoded)
    if email_match:
        email_hint = email_match.group(0)

    return {"psid": psid, "psidts": psidts, "email_hint": email_hint}


def _cookie_header_for_requests(raw_cookie: str, psid: str, psidts: str) -> str:
    """Prefer full browser Cookie string so ListAccounts / Gemini see LSID/SID etc."""
    if raw_cookie and len(raw_cookie.strip()) > 40:
        return raw_cookie.strip()
    return f"__Secure-1PSID={psid}; __Secure-1PSIDTS={psidts}"


def _first_email_in_json(obj) -> Optional[str]:
    pat = re.compile(r"^[\w.+-]+@[\w.-]+\.\w{2,}$")
    if isinstance(obj, str) and pat.match(obj):
        return obj
    if isinstance(obj, list):
        for x in obj:
            e = _first_email_in_json(x)
            if e:
                return e
    if isinstance(obj, dict):
        for v in obj.values():
            e = _first_email_in_json(v)
            if e:
                return e
    return None


def _pick_best_email_from_text(text: str) -> Optional[str]:
    """Pick a plausible account email from HTML/JSON; avoid obvious noise."""
    emails = re.findall(r"[\w.+-]+@[\w.-]+\.\w{2,}", text)
    if not emails:
        return None
    noise = (
        "google.com",
        "gstatic.com",
        "googleapis.com",
        "chromium.org",
        "example.com",
        "googlemail.com",
    )
    cleaned = []
    for e in emails:
        low = e.lower()
        domain = low.split("@")[-1]
        if domain in noise and "gmail" not in low:
            continue
        if low.startswith("noreply@") or low.startswith("no-reply@"):
            continue
        cleaned.append(e)
    if not cleaned:
        cleaned = emails
    gmail = [e for e in cleaned if e.lower().endswith(("@gmail.com", "@googlemail.com"))]
    if len(gmail) == 1:
        return gmail[0]
    if gmail:
        return gmail[0]
    return cleaned[0]


def _parse_list_accounts_body(text: str) -> Optional[str]:
    t = text.strip()
    if not t:
        return None
    t = _JSON_PREFIX.sub("", t)
    try:
        data = json.loads(t)
        return _first_email_in_json(data)
    except json.JSONDecodeError:
        return _pick_best_email_from_text(t)


def _extract_account_from_gemini_html(html: str) -> Optional[str]:
    for pat in (
        r'"email"\s*:\s*"([^"\\]+@[^"\\]+)"',
        r'"userEmail"\s*:\s*"([^"\\]+@[^"\\]+)"',
        r'data-email="([^"]+@[^"]+)"',
        r'"obfuscatedEmail"\s*:\s*"([^"]+@[^"]+)"',
    ):
        m = re.search(pat, html, re.I)
        if m:
            return m.group(1)
    return _pick_best_email_from_text(html)


async def fetch_google_account_label(cookie_header: str, proxy: Optional[str] = None) -> Optional[str]:
    """
    Resolve Google account email (or best label) using the same session cookies as the browser.
    Tries ListAccounts JSON first, then Gemini app HTML, then myaccount.
    """
    proxy = proxy or os.environ.get("GEMINI_FETCH_PROXY") or None
    client_kw = {"timeout": 22.0, "follow_redirects": True}
    if proxy:
        client_kw["proxy"] = proxy

    async with httpx.AsyncClient(**client_kw) as client:
        # 1) GAIA list (works when full google.com cookie jar is present)
        try:
            r = await client.get(
                "https://accounts.google.com/ListAccounts?json=standard",
                headers={
                    **_GOOGLE_BROWSER_HEADERS,
                    "Cookie": cookie_header,
                    "Referer": "https://accounts.google.com/",
                    "Sec-Fetch-Site": "none",
                },
            )
            if r.status_code == 200 and r.text:
                label = _parse_list_accounts_body(r.text)
                if label:
                    return label
        except Exception:
            pass

        # 2) Gemini app (embeds user/session context in HTML)
        gemini_headers = {
            **_GOOGLE_BROWSER_HEADERS,
            "Cookie": cookie_header,
            "Referer": "https://gemini.google.com/",
            "Origin": "https://gemini.google.com",
            "Sec-Fetch-Site": "same-origin",
            "Accept-Encoding": "gzip, deflate, br",
        }
        for url in (
            "https://gemini.google.com/app?hl=en",
            "https://gemini.google.com/?hl=en",
        ):
            try:
                r = await client.get(url, headers=gemini_headers)
                if r.status_code == 200 and r.text:
                    label = _extract_account_from_gemini_html(r.text)
                    if label:
                        return label
            except Exception:
                continue

        # 3) Account settings (often lists primary email)
        try:
            r = await client.get(
                "https://myaccount.google.com/personal-info",
                headers={
                    **_GOOGLE_BROWSER_HEADERS,
                    "Cookie": cookie_header,
                    "Referer": "https://myaccount.google.com/",
                    "Sec-Fetch-Site": "same-origin",
                },
            )
            if r.status_code == 200 and r.text:
                label = _extract_account_from_gemini_html(r.text)
                if label:
                    return label
        except Exception:
            pass

    return None


def _resolve_fetch_proxy(db: Session, body: dict) -> Optional[str]:
    if body.get("fetch_proxy"):
        return str(body["fetch_proxy"]).strip() or None
    p = db.query(Proxy).filter(Proxy.enabled.is_(True)).first()
    return p.url if p else None


# ─── Gemini Token CRUD ───

@router.get("/api/gemini/tokens")
def list_gemini_tokens(
    status: Optional[str] = None,
    q: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
    db: Session = Depends(get_db),
):
    query = db.query(Token).filter(Token.provider == "gemini")
    if status and status != "all":
        query = query.filter(Token.status == status)
    if q:
        query = query.filter(Token.display_token.contains(q))
    total = query.count()
    tokens = query.order_by(Token.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return {
        "total": total,
        "items": [_gemini_token_dict(t, db) for t in tokens],
    }


@router.get("/api/gemini/stats")
def gemini_stats(db: Session = Depends(get_db)):
    from models import TokenLog
    from datetime import timedelta

    total = db.query(Token).filter(Token.provider == "gemini").count()
    active = db.query(Token).filter(Token.provider == "gemini", Token.status == "active").count()
    dead = db.query(Token).filter(Token.provider == "gemini", Token.status == "dead").count()
    running = db.query(Token).filter(Token.provider == "gemini", Token.gemini_status == "running").count()
    stopped = db.query(Token).filter(Token.provider == "gemini", Token.gemini_status == "stopped").count()
    error = db.query(Token).filter(Token.provider == "gemini", Token.gemini_status == "error").count()

    gemini_ids = [t.id for t in db.query(Token.id).filter(Token.provider == "gemini").all()]
    total_calls = db.query(TokenLog).filter(TokenLog.token_id.in_(gemini_ids)).count() if gemini_ids else 0
    since_24h = datetime.utcnow() - timedelta(hours=24)
    calls_24h = db.query(TokenLog).filter(TokenLog.token_id.in_(gemini_ids), TokenLog.created_at >= since_24h).count() if gemini_ids else 0
    image_calls = db.query(TokenLog).filter(TokenLog.token_id.in_(gemini_ids), TokenLog.call_type == "image").count() if gemini_ids else 0
    video_calls = db.query(TokenLog).filter(TokenLog.token_id.in_(gemini_ids), TokenLog.call_type == "video").count() if gemini_ids else 0

    return {
        "total": total, "active": active, "dead": dead,
        "running": running, "stopped": stopped, "error": error,
        "total_calls": total_calls, "calls_24h": calls_24h,
        "image_calls": image_calls, "video_calls": video_calls,
    }


@router.post("/api/gemini/tokens")
async def add_gemini_token(request: Request, db: Session = Depends(get_db)):
    body = await request.json()
    group_name = body.get("group_name", "default")

    cookie = body.get("cookie", "")
    account_name = None
    if cookie:
        extracted = extract_gemini_cookies(cookie)
        psid = extracted["psid"]
        psidts = extracted["psidts"]
        email_hint = extracted.get("email_hint")
    else:
        psid = body.get("psid", "").strip()
        psidts = body.get("psidts", "").strip()
        email_hint = None

    if not psid or not psidts:
        return {"error": "无法从 Cookie 中提取 PSID 和 PSIDTS，请确认 Cookie 是从 gemini.google.com 复制的"}

    display = mask_token(psid)
    existing = db.query(Token).filter(Token.raw_token == psid, Token.provider == "gemini").first()
    if existing:
        return {"error": "Token already exists", "skipped": 1}

    manual_name = (body.get("account_name") or "").strip()
    if manual_name:
        account_name = manual_name
    else:
        fetch_proxy = _resolve_fetch_proxy(db, body)
        ch = _cookie_header_for_requests(cookie, psid, psidts)
        account_name = await fetch_google_account_label(ch, fetch_proxy)
        if not account_name:
            account_name = email_hint

    proxy_url = (body.get("proxy_url") or "").strip() or None
    token = Token(
        raw_token=psid,
        display_token=display,
        provider="gemini",
        group_name=group_name,
        status="active",
        gray_passed=True,
        psid=psid,
        psidts=psidts,
        account_name=account_name,
        proxy_url=proxy_url,
    )
    db.add(token)
    db.commit()

    log = AuditLog(action="add_gemini", target=display, detail=f"group={group_name}")
    db.add(log)
    db.commit()
    return {"ok": True, "id": token.id, "account_name": token.account_name}


@router.post("/api/gemini/tokens/batch")
async def batch_add_gemini(request: Request, db: Session = Depends(get_db)):
    """Batch add: each line is a full cookie string, or PSID||PSIDTS format."""
    body = await request.json()
    raw = body.get("tokens", "")
    group_name = body.get("group_name", "default")
    lines = [l.strip() for l in raw.strip().splitlines() if l.strip()]
    added, skipped = 0, 0
    fetch_proxy = _resolve_fetch_proxy(db, body)
    for line in lines:
        account_name = None
        if "||" in line:
            parts = line.split("||", 1)
            psid, psidts = parts[0].strip(), parts[1].strip()
            email_hint = None
            ch = _cookie_header_for_requests("", psid, psidts)
        else:
            extracted = extract_gemini_cookies(line)
            psid, psidts = extracted["psid"], extracted["psidts"]
            email_hint = extracted.get("email_hint")
            ch = _cookie_header_for_requests(line, psid, psidts)

        if not psid or not psidts:
            skipped += 1
            continue
        existing = db.query(Token).filter(Token.raw_token == psid, Token.provider == "gemini").first()
        if existing:
            skipped += 1
            continue
        account_name = await fetch_google_account_label(ch, fetch_proxy)
        if not account_name:
            account_name = email_hint
        token = Token(
            raw_token=psid,
            display_token=mask_token(psid),
            provider="gemini",
            group_name=group_name,
            status="active",
            gray_passed=True,
            psid=psid,
            psidts=psidts,
            account_name=account_name,
        )
        db.add(token)
        added += 1
    db.commit()
    log = AuditLog(action="batch_add_gemini", detail=f"添加 {added} 个，跳过 {skipped} 个")
    db.add(log)
    db.commit()
    return {"added": added, "skipped": skipped}


@router.patch("/api/gemini/tokens/{token_id}")
async def update_gemini_token(token_id: int, request: Request, db: Session = Depends(get_db)):
    body = await request.json()
    t = db.query(Token).filter(Token.id == token_id, Token.provider == "gemini").first()
    if not t:
        return {"error": "not found"}

    cookie = body.get("cookie", "")
    fetch_proxy = _resolve_fetch_proxy(db, body)
    if cookie:
        extracted = extract_gemini_cookies(cookie)
        if extracted["psid"] and extracted["psidts"]:
            t.psid = extracted["psid"]
            t.psidts = extracted["psidts"]
            t.raw_token = extracted["psid"]
            t.display_token = mask_token(extracted["psid"])
            if "account_name" not in body or not (body.get("account_name") or "").strip():
                ch = _cookie_header_for_requests(cookie, extracted["psid"], extracted["psidts"])
                label = await fetch_google_account_label(ch, fetch_proxy)
                if label:
                    t.account_name = label
                elif extracted.get("email_hint"):
                    t.account_name = extracted["email_hint"]

    if "group_name" in body:
        t.group_name = body["group_name"]
    if "account_name" in body and (body.get("account_name") or "").strip():
        t.account_name = body["account_name"].strip()
    if "status" in body:
        t.status = body["status"]
    if "proxy_url" in body:
        pv = (body.get("proxy_url") or "").strip()
        t.proxy_url = pv or None

    t.updated_at = datetime.utcnow()
    db.commit()
    log = AuditLog(action="edit_gemini", target=t.display_token)
    db.add(log)
    db.commit()
    return {"ok": True}


@router.delete("/api/gemini/tokens/{token_id}")
def delete_gemini_token(token_id: int, db: Session = Depends(get_db)):
    t = db.query(Token).filter(Token.id == token_id, Token.provider == "gemini").first()
    if not t:
        return {"error": "not found"}
    # 始终通知池删除（不论状态），避免 accounts.json 留下孤儿导致后续添加同 PSID 时 409
    try:
        from services.gemini_process import _delete_account
        _delete_account(token_id)
    except Exception:
        pass
    display = t.display_token
    db.delete(t)
    db.commit()
    log = AuditLog(action="delete_gemini", target=display)
    db.add(log)
    db.commit()
    return {"ok": True}


# ─── Process Management ───

@router.post("/api/gemini/tokens/{token_id}/start")
def start_gemini(token_id: int, db: Session = Depends(get_db)):
    from services.gemini_process import start_instance
    return start_instance(db, token_id)


@router.post("/api/gemini/tokens/{token_id}/stop")
def stop_gemini(token_id: int, db: Session = Depends(get_db)):
    from services.gemini_process import stop_instance
    return stop_instance(db, token_id)


@router.post("/api/gemini/tokens/{token_id}/restart")
def restart_gemini(token_id: int, db: Session = Depends(get_db)):
    from services.gemini_process import restart_instance
    return restart_instance(db, token_id)


@router.get("/api/gemini/tokens/{token_id}/health")
def health_check(token_id: int, db: Session = Depends(get_db)):
    from services.gemini_process import check_health
    return check_health(db, token_id)


@router.post("/api/gemini/tokens/{token_id}/selfcheck")
def selfcheck_gemini(token_id: int, db: Session = Depends(get_db)):
    from services.gemini_process import selfcheck_instance
    return selfcheck_instance(db, token_id)


@router.post("/api/gemini/batch/selfcheck")
@router.post("/api/gemini/tokens/batch/selfcheck")
async def batch_selfcheck_gemini(request: Request, db: Session = Depends(get_db)):
    """Run deep self-check for multiple tokens (or all if ids empty)."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    raw_ids = body.get("ids") or []
    ids = []
    for x in raw_ids:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    ids = list(dict.fromkeys(ids))

    if not ids:
        ids = [
            t.id for t in db.query(Token).filter(Token.provider == "gemini").all()
        ]

    from services.gemini_process import selfcheck_instance

    ok = 0
    results = []
    for tid in ids:
        try:
            r = selfcheck_instance(db, tid)
        except Exception as e:
            r = {"ok": False, "status": "exception", "reason": str(e)[:200]}
        r["id"] = tid
        if r.get("ok"):
            ok += 1
        results.append(r)

    log = AuditLog(
        action="gemini_batch_selfcheck",
        detail=f"n={len(ids)} ok={ok} failed={len(ids) - ok}",
    )
    db.add(log)
    db.commit()
    return {"ok": True, "total": len(ids), "passed": ok, "results": results}


@router.post("/api/gemini/batch/start")
@router.post("/api/gemini/tokens/batch/start")
async def batch_start_gemini(request: Request, db: Session = Depends(get_db)):
    """Start gemini-api for multiple token ids (current page selection)."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    raw_ids = body.get("ids") or []
    ids = []
    for x in raw_ids:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    ids = list(dict.fromkeys(ids))
    if not ids:
        return {"error": "请先勾选或传入 ids", "started": 0, "skipped": 0, "errors": []}

    from services.gemini_process import start_instance

    started, skipped = 0, 0
    errors = []
    for tid in ids:
        try:
            r = start_instance(db, tid)
        except Exception as e:
            r = {"error": str(e)}
        if r.get("error"):
            if r["error"] == "Instance already running":
                skipped += 1
            else:
                errors.append({"id": tid, "error": r["error"]})
        else:
            started += 1

    log = AuditLog(
        action="gemini_batch_start",
        detail=f"n={len(ids)} started={started} skipped={skipped} failed={len(errors)}",
    )
    db.add(log)
    db.commit()
    return {"ok": True, "started": started, "skipped": skipped, "errors": errors}


@router.post("/api/gemini/batch/stop")
@router.post("/api/gemini/tokens/batch/stop")
async def batch_stop_gemini(request: Request, db: Session = Depends(get_db)):
    """Stop gemini-api for multiple token ids."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    raw_ids = body.get("ids") or []
    ids = []
    for x in raw_ids:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    ids = list(dict.fromkeys(ids))
    if not ids:
        return {"error": "请先勾选或传入 ids", "stopped": 0, "errors": []}

    from services.gemini_process import stop_instance

    stopped = 0
    errors = []
    for tid in ids:
        try:
            r = stop_instance(db, tid)
        except Exception as e:
            r = {"error": str(e)}
        if r.get("error"):
            errors.append({"id": tid, "error": r["error"]})
        else:
            stopped += 1

    log = AuditLog(
        action="gemini_batch_stop",
        detail=f"n={len(ids)} stopped={stopped} failed={len(errors)}",
    )
    db.add(log)
    db.commit()
    return {"ok": True, "stopped": stopped, "errors": errors}


# ─── Gemini 对外接入：key 管理 ───

def _get_outbound_key(db: Session) -> str:
    from models import Setting
    row = db.query(Setting).filter(Setting.key == "gemini_outbound_key").first()
    return (row.value if row else "") or ""


def _get_outbound_base(db: Session, request: Request | None = None) -> str:
    from models import Setting
    row = db.query(Setting).filter(Setting.key == "gemini_outbound_base_url").first()
    base = (row.value if row else "") or ""
    base = base.strip().rstrip("/")
    if base:
        return base
    if request is not None:
        scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
        host = request.headers.get("host") or request.url.netloc
        return f"{scheme}://{host}"
    return ""


@router.get("/api/gemini/outbound")
def get_outbound_config(request: Request, db: Session = Depends(get_db)):
    key = _get_outbound_key(db)
    base = _get_outbound_base(db, request)
    return {
        "api_key": key,
        "base_url": base,
        "endpoint": f"{base}/gemini-proxy/v1" if base else "/gemini-proxy/v1",
    }


@router.post("/api/gemini/outbound/regenerate")
def regenerate_outbound_key(db: Session = Depends(get_db)):
    import secrets
    from models import Setting
    new_key = "gm_" + secrets.token_urlsafe(32)
    row = db.query(Setting).filter(Setting.key == "gemini_outbound_key").first()
    if row:
        row.value = new_key
    else:
        db.add(Setting(key="gemini_outbound_key", value=new_key))
    db.add(AuditLog(action="regenerate_gemini_outbound_key"))
    db.commit()
    return {"ok": True, "api_key": new_key}


@router.post("/api/gemini/outbound/save")
async def save_outbound_config(request: Request, db: Session = Depends(get_db)):
    body = await request.json()
    from models import Setting
    if "base_url" in body:
        row = db.query(Setting).filter(Setting.key == "gemini_outbound_base_url").first()
        val = (body.get("base_url") or "").strip().rstrip("/")
        if row:
            row.value = val
        else:
            db.add(Setting(key="gemini_outbound_base_url", value=val))
    if "api_key" in body:
        new_key = (body.get("api_key") or "").strip()
        if new_key:
            row = db.query(Setting).filter(Setting.key == "gemini_outbound_key").first()
            if row:
                row.value = new_key
            else:
                db.add(Setting(key="gemini_outbound_key", value=new_key))
    db.commit()
    return {"ok": True}


# ─── Gemini Proxy (round-robin active instances) ───

_rr_index = 0

@router.api_route("/gemini-proxy/v1/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
async def gemini_proxy(request: Request, path: str, db: Session = Depends(get_db)):
    global _rr_index

    # 鉴权：如果设置了 outbound key，要求请求带 Authorization: Bearer 或 x-api-key
    expected_key = _get_outbound_key(db)
    if expected_key:
        auth = (request.headers.get("authorization") or "").strip()
        x_key = (request.headers.get("x-api-key") or "").strip()
        provided = ""
        if auth.lower().startswith("bearer "):
            provided = auth[7:].strip()
        elif auth:
            provided = auth
        if not provided and x_key:
            provided = x_key
        if provided != expected_key:
            return Response(
                content=json.dumps({"error": "Invalid or missing API key. Pass it as 'Authorization: Bearer <key>' or 'x-api-key: <key>'."}),
                status_code=401,
                media_type="application/json",
            )

    from services.gemini_process import get_running_instances

    instances = get_running_instances(db)
    if not instances:
        return Response(
            content=json.dumps({"error": "No running Gemini instances"}),
            status_code=503,
            media_type="application/json"
        )

    # Check if request might be image/video and filter by quota
    body_bytes_peek = await request.body()
    try:
        body_peek = json.loads(body_bytes_peek) if body_bytes_peek else {}
    except Exception:
        body_peek = {}
    req_model = body_peek.get("model", "")

    from services.content_detect import detect_call_type, get_feature_for_quota
    from routers.proxy import today_cst, get_or_create_quota
    from models import Setting

    pre_type = detect_call_type(req_model, "")
    feature = get_feature_for_quota("gemini", pre_type)

    if feature:
        date = today_cst()
        settings_rows = db.query(Setting).all()
        settings = {r.key: r.value for r in settings_rows}
        limit = int(settings.get(f"quota_{feature}", 999))

        available = []
        for inst in instances:
            quota = get_or_create_quota(db, inst.id, inst.display_token, feature, date)
            if not quota.exhausted and quota.used < limit:
                available.append(inst)
        if not available:
            return Response(
                content=json.dumps({"error": f"所有 Gemini token 今日 {feature} 配额已耗尽"}),
                status_code=429,
                media_type="application/json"
            )
        _rr_index = (_rr_index + 1) % len(available)
        selected = available[_rr_index]
    else:
        _rr_index = (_rr_index + 1) % len(instances)
        selected = instances[_rr_index]

    body_bytes = body_bytes_peek
    target_url = f"http://127.0.0.1:{selected.gemini_port}/openai/v1/{path}"

    body_bytes = await request.body()
    headers = {"Content-Type": "application/json"}

    import time
    from models import TokenLog, TokenQuota, Setting
    from services.content_detect import detect_call_type, get_feature_for_quota
    from routers.proxy import today_cst, get_or_create_quota

    start = time.time()

    model = body_peek.get("model", "gemini")

    try:
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.request(
                request.method, target_url,
                headers=headers, content=body_bytes,
            )
        latency = round((time.time() - start) * 1000, 1)
        success = resp.status_code == 200
        resp_text = resp.text[:5000] if success else ""

        call_type = detect_call_type(model, resp_text) if success else "text"

        log = TokenLog(
            token_id=selected.id,
            display_token=selected.display_token,
            model=model,
            status_code=resp.status_code,
            latency_ms=latency,
            success=success,
            error_msg=None if success else resp.text[:200],
            call_type=call_type,
        )
        db.add(log)

        if success:
            feature = get_feature_for_quota("gemini", call_type)
            if feature:
                date = today_cst()
                settings_rows = db.query(Setting).all()
                settings = {r.key: r.value for r in settings_rows}
                limit = int(settings.get(f"quota_{feature}", 999))
                quota = get_or_create_quota(db, selected.id, selected.display_token, feature, date)
                quota.used += 1
                if quota.used >= limit:
                    quota.exhausted = True

        db.commit()
        return Response(content=resp.content, status_code=resp.status_code, media_type="application/json")

    except Exception as e:
        latency = round((time.time() - start) * 1000, 1)
        selected.gemini_status = "error"
        selected.last_error = str(e)[:200]

        log = TokenLog(
            token_id=selected.id,
            display_token=selected.display_token,
            model=model,
            status_code=0,
            latency_ms=latency,
            success=False,
            error_msg=str(e)[:200],
            call_type="text",
        )
        db.add(log)
        db.commit()

        return Response(
            content=json.dumps({"error": f"Instance {selected.gemini_port} failed: {str(e)[:100]}"}),
            status_code=502,
            media_type="application/json"
        )


def _gemini_token_dict(t: Token, db: Session = None) -> dict:
    call_count, image_count, video_count = 0, 0, 0
    if db:
        from models import TokenLog
        call_count = db.query(TokenLog).filter(TokenLog.token_id == t.id).count()
        image_count = db.query(TokenLog).filter(TokenLog.token_id == t.id, TokenLog.call_type == "image").count()
        video_count = db.query(TokenLog).filter(TokenLog.token_id == t.id, TokenLog.call_type == "video").count()
    return {
        "id": t.id,
        "display_token": t.display_token,
        "account_name": t.account_name,
        "provider": t.provider,
        "group_name": t.group_name,
        "status": t.status,
        "psid_preview": (t.psid[:8] + "..." + t.psid[-4:]) if t.psid and len(t.psid) > 12 else t.psid,
        "psidts_preview": (t.psidts[:8] + "...") if t.psidts and len(t.psidts) > 12 else t.psidts,
        "gemini_port": t.gemini_port,
        "gemini_pid": t.gemini_pid,
        "gemini_status": t.gemini_status,
        "proxy_url": t.proxy_url,
        "fail_count": t.fail_count,
        "call_count": call_count,
        "image_count": image_count,
        "video_count": video_count,
        "last_error": t.last_error,
        "last_tested_at": t.last_tested_at.isoformat() if t.last_tested_at else None,
        "created_at": t.created_at.isoformat() if t.created_at else None,
    }
