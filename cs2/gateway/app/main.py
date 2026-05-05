"""Gateway 主入口"""
import logging
import os
import secrets
from contextlib import asynccontextmanager

import bcrypt
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse, FileResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .db import SessionLocal, engine
from .models import AdminUser
from .routers import proxy, user, admin, auth as auth_router, user_self
from .tasks.daily_charge import run_daily_charge


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("gateway")

scheduler = BackgroundScheduler(timezone=settings.timezone)


def bootstrap_admin():
    """启动时若 admin_users 表为空，根据 ADMIN_INITIAL_PASSWORD 自动建一把 superadmin"""
    db = SessionLocal()
    try:
        if db.query(AdminUser).count() > 0:
            return
        if not settings.admin_initial_password:
            logger.warning("admin_users empty and ADMIN_INITIAL_PASSWORD not set; "
                           "no admin will be created. Set the env and restart.")
            return
        pwd_hash = bcrypt.hashpw(
            settings.admin_initial_password.encode(), bcrypt.gensalt()
        ).decode()
        token = secrets.token_urlsafe(32)
        admin = AdminUser(
            username="admin",
            password_hash=pwd_hash,
            role="superadmin",
            api_token=token,
        )
        db.add(admin)
        db.commit()
        logger.warning("=" * 60)
        logger.warning("BOOTSTRAP: created admin user 'admin'")
        logger.warning(f"BOOTSTRAP: api_token = {token}")
        logger.warning("Save this token! It's used for /admin/* requests.")
        logger.warning("=" * 60)
    finally:
        db.close()


def daily_charge_job():
    db = SessionLocal()
    try:
        result = run_daily_charge(db)
        db.commit()
        logger.info(f"daily_charge: {result}")
    except Exception as e:
        logger.exception("daily_charge failed")
        db.rollback()
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    bootstrap_admin()
    # 0:00 每天扣费
    scheduler.add_job(
        daily_charge_job,
        CronTrigger(hour=0, minute=0, second=0),
        id="daily_charge",
        replace_existing=True,
    )
    scheduler.start()
    logger.info(f"gateway started. timezone={settings.timezone} db={settings.db_host}/{settings.db_name}")

    # 预热: 后台触发跨国 upstream 的 TLS handshake, 第一次真请求不再付握手成本.
    try:
        from .services import upstream as upstream_svc
        from .db import SessionLocal
        from .models import Platform
        with SessionLocal() as db:
            urls = [p.upstream_url for p in db.query(Platform).filter(Platform.upstream_url != None).all() if p.upstream_url]
        if urls:
            import asyncio
            asyncio.create_task(upstream_svc.prewarm(tuple(urls)))
            logger.info(f"prewarming TLS for {len(urls)} upstream(s): {urls}")
    except Exception as e:
        logger.warning(f"prewarm skipped: {e}")

    yield
    scheduler.shutdown(wait=False)


app = FastAPI(
    title="Gateway",
    description="OpenWebUI → quota gateway → newapi",
    version="0.1.0",
    lifespan=lifespan,
)

# CORS (按需收紧)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health():
    return {"status": "ok"}


# 临时调试: 看 OpenWebUI 调过来的请求带了啥 header
@app.middleware("http")
async def debug_headers(request, call_next):
    if request.url.path in ("/v1/models", "/v1/chat/completions"):
        u = request.headers.get("x-openwebui-user-id", "<MISSING>")
        e = request.headers.get("x-openwebui-user-email", "<MISSING>")
        a = (request.headers.get("authorization") or "<MISSING>")[:20]
        logger.info(f"[debug] {request.url.path} user_id={u} email={e} auth={a}...")
    return await call_next(request)


@app.get("/")
async def root_redirect():
    return RedirectResponse(url="/static/login.html")


# 静态文件目录 (要在 /signup 路由前定义)
_static_dir = os.path.join(os.path.dirname(__file__), "static")


# /signup/<platform>/<code>, /signup/<platform>, /signup — 都返回同一个 signup.html
# 前端 JS 解析 location.pathname 自动填充. Apache 反代规则会把 /signup* 全部送进来.
@app.get("/signup")
@app.get("/signup/{platform}")
@app.get("/signup/{platform}/{code}")
async def signup_page(platform: str = None, code: str = None):
    return FileResponse(os.path.join(_static_dir, "signup.html"))


app.include_router(proxy.router)
app.include_router(user.router)
app.include_router(admin.router)
app.include_router(auth_router.router)
app.include_router(user_self.router)

# 静态文件 (admin web UI)
if os.path.isdir(_static_dir):
    app.mount("/static", StaticFiles(directory=_static_dir, html=True), name="static")
