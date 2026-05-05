#!/usr/bin/env python3
"""
卖出订单 Web 服务：根据店铺 uid 查询已卖出商品，与桌面端订单管理同数据源。
部署到服务器后设置环境变量 DB_HOST、DB_USER、DB_PASSWORD、DB_NAME，运行后访问 / 即可。
使用 FastAPI + uvicorn（与项目已有依赖一致）。
"""
import os
import sys

# 项目根目录加入 path，便于 import db
_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _root not in sys.path:
    sys.path.insert(0, _root)

# 加载 .env，使 DB_HOST/DB_USER/DB_PASSWORD/DB_NAME 生效（与桌面端一致）
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(_root, ".env"))
    load_dotenv(os.path.join(_root, ".env.local"))
except Exception:
    pass

from fastapi import FastAPI, Query, Header, Depends
from fastapi.responses import FileResponse, JSONResponse

app = FastAPI(title="闲鱼助手-卖出订单")

# 与本地 reply_server 鉴权统一：默认本地 5000 端口，可通过 REPLY_SERVER_URL 覆盖或置空关闭鉴权
REPLY_SERVER_URL = os.getenv("REPLY_SERVER_URL", "http://127.0.0.1:5000").strip().rstrip("/")
if os.getenv("REPLY_SERVER_URL", "").strip().lower() == "none":
    REPLY_SERVER_URL = ""


def _get_current_user(authorization: str = Header(None, alias="Authorization")):
    """通过 reply_server /api/me 校验 token，返回当前用户 dict 或 None。"""
    if not REPLY_SERVER_URL or not authorization or not authorization.strip():
        return None
    try:
        import requests
        r = requests.get(
            f"{REPLY_SERVER_URL}/api/me",
            headers={"Authorization": authorization.strip()},
            timeout=5,
        )
        if r.status_code == 200:
            return r.json()
        return None
    except Exception:
        return None

# 状态筛选逻辑（与 xianyu_browser_ui._order_mgmt_status_counts 及 ui_tab_order_mgmt 一致）
def _status_counts(orders):
    counts = {"all": len(orders), "pending_ship": 0, "pending_pay": 0, "shipped": 0, "refunding": 0, "success": 0, "closed": 0}
    for o in orders:
        ps = (o.get("payStatusStr") or "").strip()
        if "退款" in ps:
            counts["refunding"] += 1
        elif "关闭" in ps or "取消" in ps:
            counts["closed"] += 1
        elif "已发货" in ps:
            counts["shipped"] += 1
        elif "已经付款" in ps or "已經付款" in ps or "待发货" in ps or "待發貨" in ps or ("已付款" in ps and "发货" not in ps and "發貨" not in ps and "还没付款" not in ps and "還沒付款" not in ps):
            counts["pending_ship"] += 1
        elif "还没付款" in ps or "還沒付款" in ps:
            counts["pending_pay"] += 1
        elif "成功" in ps or "已完成" in ps:
            counts["success"] += 1
    return counts

def _match_status(o, status_filter):
    if status_filter == "all":
        return True
    ps = (o.get("payStatusStr") or "").strip()
    if status_filter == "pending_ship":
        return "已经付款" in ps or "已經付款" in ps or "待发货" in ps or "待發貨" in ps or ("已付款" in ps and "发货" not in ps and "發貨" not in ps and "还没付款" not in ps and "還沒付款" not in ps)
    if status_filter == "pending_pay":
        return "还没付款" in ps or "還沒付款" in ps
    if status_filter == "shipped":
        return "已发货" in ps
    if status_filter == "refunding":
        return "退款" in ps
    if status_filter == "success":
        return "成功" in ps or "已完成" in ps
    if status_filter == "closed":
        return "关闭" in ps or "取消" in ps
    return True

def _get_db():
    try:
        from db.db_manager import DBManager
        return DBManager()
    except Exception:
        return None

@app.get("/")
def index():
    return FileResponse(os.path.join(os.path.dirname(__file__), "index.html"))


@app.get("/api/config")
def api_config():
    """前端用：是否需登录、reply_server 地址（用于登录请求）。"""
    return {"needLogin": bool(REPLY_SERVER_URL), "replyServerUrl": REPLY_SERVER_URL or ""}

@app.get("/api/shop_uids")
def api_shop_uids(current_user: dict = Depends(_get_current_user)):
    """返回当前用户可见的店铺 uid 列表。若配置 REPLY_SERVER_URL 且带 Authorization，则按鉴权返回可见列表；否则返回全表（兼容旧行为）。"""
    db = _get_db()
    if not db or not getattr(db, "get_connection", None):
        return JSONResponse({"error": "数据库未配置或不可用", "shop_uids": []}, status_code=500)
    try:
        if REPLY_SERVER_URL and current_user is None:
            return JSONResponse({"error": "未登录或 token 无效", "shop_uids": []}, status_code=401)
        if current_user and REPLY_SERVER_URL:
            uid = current_user.get("user_id")
            role = (current_user.get("role") or "").strip() or "user"
            parent = current_user.get("parent_user_id")
            if not getattr(db, "get_visible_shop_uids", None):
                pass
            else:
                shop_uids = db.get_visible_shop_uids(uid, role, parent) or []
                return {"shop_uids": sorted(shop_uids)}
        conn = db.get_connection()
        cur = conn.cursor()
        db._execute_sql_remote(cur, "SELECT DISTINCT user_key FROM sell_orders ORDER BY user_key", ())
        rows = cur.fetchall()
        cur.close()
        shop_uids = [r[0] for r in rows if r and (r[0] or "").strip()]
        return {"shop_uids": shop_uids}
    except Exception as e:
        return JSONResponse({"error": str(e), "shop_uids": []}, status_code=500)

@app.get("/api/sell_orders")
def api_sell_orders(
    shop_uid: str = Query("", description="店铺 uid"),
    status: str = Query("all", description="状态筛选"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    order_id: str = Query("", description="订单号精确查询"),
    current_user: dict = Depends(_get_current_user),
):
    """查询卖出订单。若配置 REPLY_SERVER_URL 且带 Authorization，则仅允许查询当前用户可见的 shop_uid。"""
    shop_uid = (shop_uid or "").strip()
    if not shop_uid:
        return JSONResponse(
            {"error": "请提供 shop_uid（店铺 uid）", "orders": [], "total": 0, "counts": {}, "page": 1, "page_size": 20},
            status_code=400,
        )

    db = _get_db()
    if not db or not getattr(db, "get_sell_orders", None):
        return JSONResponse(
            {"error": "数据库未配置或不可用", "orders": [], "total": 0, "counts": {}, "page": 1, "page_size": 20},
            status_code=500,
        )

    if REPLY_SERVER_URL and current_user is None:
        return JSONResponse(
            {"error": "未登录或 token 无效", "orders": [], "total": 0, "counts": {}, "page": 1, "page_size": 20},
            status_code=401,
        )
    if current_user and REPLY_SERVER_URL and getattr(db, "get_visible_shop_uids", None):
        visible = db.get_visible_shop_uids(
            current_user["user_id"],
            (current_user.get("role") or "").strip() or "user",
            current_user.get("parent_user_id"),
        )
        if shop_uid not in (visible or []):
            return JSONResponse(
                {"error": "无权限查看该店铺订单", "orders": [], "total": 0, "counts": {}, "page": 1, "page_size": 20},
                status_code=403,
            )

    try:
        orders = db.get_sell_orders(shop_uid) or []
    except Exception as e:
        return JSONResponse(
            {"error": str(e), "orders": [], "total": 0, "counts": {}, "page": 1, "page_size": 20},
            status_code=500,
        )

    status_filter = (status or "all").strip() or "all"
    order_id_kw = (order_id or "").strip()
    page = max(1, page)
    page_size = max(1, min(100, page_size))

    filtered = []
    for o in orders:
        if order_id_kw and order_id_kw not in str(o.get("orderId") or ""):
            continue
        if _match_status(o, status_filter):
            filtered.append(o)

    counts = _status_counts(orders)
    total = len(filtered)
    start = (page - 1) * page_size
    page_orders = filtered[start : start + page_size]

    return {
        "orders": page_orders,
        "total": total,
        "counts": counts,
        "page": page,
        "page_size": page_size,
    }
