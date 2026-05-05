import os
import uvicorn
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from starlette.middleware.base import BaseHTTPMiddleware
from contextlib import asynccontextmanager

from database import engine, SessionLocal
from cs2_auth import validate_cs2_cookie
import models

BASE_DIR = os.path.dirname(__file__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    models.Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        from services.sync import import_from_files
        from routers.settings import ensure_defaults
        ensure_defaults(db)
        imported = import_from_files(db)
        if imported:
            print(f"[Manager] 从 chat2api 文件导入 {imported} 个 token")
        try:
            from routers.tokens import _extract_gpt_account
            from models import Token
            from datetime import datetime
            filled = 0
            for t in db.query(Token).filter(Token.provider == "gpt", Token.account_name.is_(None)).all():
                email, _ = _extract_gpt_account(t.raw_token)
                if email:
                    t.account_name = email
                    t.updated_at = datetime.utcnow()
                    filled += 1
            if filled:
                db.commit()
                print(f"[Manager] 自动回填 {filled} 个 GPT 账号邮箱")
        except Exception as exc:
            print(f"[Manager] 回填 GPT 邮箱失败: {exc}")
    finally:
        db.close()
    from services.scheduler import start_scheduler
    start_scheduler()
    print("[Manager] Token 管理面板已启动: http://0.0.0.0:5010")
    yield
    from services.scheduler import stop_scheduler
    stop_scheduler()


app = FastAPI(title="Token 管理面板", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

_PUBLIC_PREFIXES = (
    "/static",
    "/favicon",
    "/health",
    "/gemini-proxy",
    "/v1",
)
_NEWAPI_PORT = int(os.environ.get("PUBLIC_NEWAPI_PORT", "3000"))
# 公网登录入口完整 URL (比如 https://api.tejiaapi.com); 为空则回退 http://host:PORT
_PUBLIC_NEWAPI_BASE = os.environ.get("PUBLIC_NEWAPI_BASE", "").rstrip("/")
# 绕过 CS2 鉴权 (测试模式 / 外部 Basic Auth / Cloudflare Access 等已在前置做鉴权时)
_DISABLE_CS2_AUTH = os.environ.get("DISABLE_CS2_AUTH", "").lower() in ("1", "true", "yes")


class CS2AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if _DISABLE_CS2_AUTH:
            return await call_next(request)
        path = request.url.path
        if any(path.startswith(p) for p in _PUBLIC_PREFIXES):
            return await call_next(request)
        cookie = request.cookies.get("cs2_admin")
        if cookie and validate_cs2_cookie(cookie):
            return await call_next(request)
        # 尊重反向代理的 X-Forwarded-* 头, 构造真实 public URL
        fwd_proto = request.headers.get("x-forwarded-proto", request.url.scheme)
        host_hdr = request.headers.get("host", "").split(":")[0] or "127.0.0.1"
        current_url = f"{fwd_proto}://{request.headers.get('host','')}{request.url.path}"
        if request.url.query:
            current_url += "?" + request.url.query
        if _PUBLIC_NEWAPI_BASE:
            login_base = _PUBLIC_NEWAPI_BASE
        else:
            login_base = f"http://{host_hdr}:{_NEWAPI_PORT}"
        login_url = f"{login_base}/login?redirect_to={current_url}"
        return RedirectResponse(url=login_url, status_code=302)


app.add_middleware(CS2AuthMiddleware)

app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))
# 页脚/健康检测：浏览器访问宿主机上的 chat2api、grok2api 端口（与 docker-compose 映射一致）
templates.env.globals["public_chat2api_port"] = int(os.environ.get("PUBLIC_CHAT2API_PORT", "5005"))
templates.env.globals["public_grok2api_port"] = int(os.environ.get("PUBLIC_GROK2API_PORT", "8000"))

from routers import tokens, dashboard, logs, settings as settings_router, proxy as proxy_router, gemini as gemini_router, grok_panel as grok_panel_router, keys as keys_router
app.include_router(tokens.router)
app.include_router(dashboard.router)
app.include_router(logs.router)
app.include_router(settings_router.router)
app.include_router(proxy_router.router)
app.include_router(proxy_router.public_v1_router)  # 对外 OpenAI 兼容: /v1/* 带 sk-webapi-xxx 鉴权
app.include_router(gemini_router.router)
app.include_router(grok_panel_router.router)
app.include_router(keys_router.router)


@app.get("/")
async def index(request: Request):
    return templates.TemplateResponse("dashboard.html", {"request": request, "page": "dashboard"})


@app.get("/tokens")
async def tokens_page(request: Request):
    return templates.TemplateResponse("tokens.html", {"request": request, "page": "tokens"})


@app.get("/logs")
async def logs_page(request: Request):
    return templates.TemplateResponse("logs.html", {"request": request, "page": "logs"})


@app.get("/gemini")
async def gemini_page(request: Request):
    return templates.TemplateResponse("gemini.html", {"request": request, "page": "gemini"})


@app.get("/grok")
async def grok_page(request: Request):
    return templates.TemplateResponse("grok.html", {"request": request, "page": "grok"})


@app.get("/settings")
async def settings_page(request: Request):
    return templates.TemplateResponse("settings.html", {"request": request, "page": "settings"})


if __name__ == "__main__":
    uvicorn.run("app:app", host="0.0.0.0", port=5010, reload=False)
