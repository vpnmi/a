# -*- coding: utf-8 -*-
"""WB API 请求：商品列表、销售漏斗等。使用 config 中的 Token。"""
import errno
import io
import json
import os
import re
import ssl
import time
import uuid
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime, timedelta
from typing import Any


def _wb_https_ssl_context() -> ssl.SSLContext | None:
    """
    Windows/部分环境访问 content-api.wildberries.ru 可能因根证书链失败。
    - 已安装 certifi 时优先用其 CA 包；
    - 排查可设 WB_INSECURE_SSL=1（跳过校验，仅本机调试用）。
    """
    if os.environ.get("WB_INSECURE_SSL", "").strip().lower() in ("1", "true", "yes"):
        return ssl._create_unverified_context()
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return None


def _https_urlopen(req: urllib.request.Request, timeout: float):
    url = getattr(req, "full_url", "") or ""
    kw: dict = {"timeout": timeout}
    if url.lower().startswith("https:"):
        ctx = _wb_https_ssl_context()
        if ctx is not None:
            kw["context"] = ctx
    return urllib.request.urlopen(req, **kw)


# ===== 客户端漏桶 + Retry-After =====
# 实测 WB 限流按卖家账号维度：同 uid 下多 token 共享同一配额。
# 这里按 (host, token 前 8 位作 uid 代替键) 做本地漏桶，默认 1 req/s。
# 命中 429 时严格读取 Retry-After header 精确休眠，不再瞎指数退避。

import threading as _wb_threading

_WB_RATE_LOCK = _wb_threading.Lock()
_WB_RATE_LAST: dict[str, float] = {}  # key -> 上次发出时刻（perf_counter）


def _wb_rate_key(url: str, token: str) -> str:
    try:
        host = urllib.parse.urlparse(url).hostname or "wb"
    except Exception:
        host = "wb"
    tok_tail = (token or "")[-16:] if token else ""
    return f"{host}::{tok_tail}"


def _wb_rate_min_interval(url: str) -> float:
    """
    每个 host 的最小发送间隔（秒）。默认 1.05（略超 1 req/s，给对端一点缓冲）。
    可用环境变量覆盖，例如 WB_RATE_STATISTICS_INTERVAL=60、WB_RATE_COMMON_INTERVAL=1.05。
    """
    try:
        host = urllib.parse.urlparse(url).hostname or ""
    except Exception:
        host = ""
    # 粗映射到环境变量前缀
    if "statistics-api" in host:
        env_key = "WB_RATE_STATISTICS_INTERVAL"
        default = 60.5   # Statistics API 文档说 每端点 1 req/min
    elif "seller-analytics-api" in host:
        env_key = "WB_RATE_ANALYTICS_INTERVAL"
        default = 1.05
    elif "marketplace-api" in host:
        env_key = "WB_RATE_MARKETPLACE_INTERVAL"
        default = 0.35
    elif "discounts-prices-api" in host:
        env_key = "WB_RATE_PRICES_INTERVAL"
        default = 1.05
    elif "content-api" in host:
        env_key = "WB_RATE_CONTENT_INTERVAL"
        default = 0.35
    elif "common-api" in host:
        env_key = "WB_RATE_COMMON_INTERVAL"
        default = 1.05
    else:
        env_key = "WB_RATE_DEFAULT_INTERVAL"
        default = 0.5
    try:
        v = float((os.environ.get(env_key) or "").strip())
        if v >= 0:
            return v
    except ValueError:
        pass
    return default


def _wb_rate_wait(url: str, token: str) -> None:
    """阻塞直到距离上次对 (host, token) 的调用 >= min_interval。"""
    key = _wb_rate_key(url, token)
    interval = _wb_rate_min_interval(url)
    if interval <= 0:
        return
    while True:
        with _WB_RATE_LOCK:
            now = time.perf_counter()
            last = _WB_RATE_LAST.get(key, 0.0)
            wait_s = interval - (now - last)
            if wait_s <= 0:
                _WB_RATE_LAST[key] = now
                return
        time.sleep(wait_s)


def _wb_parse_retry_after(exc: urllib.error.HTTPError) -> float:
    """解析 429 的 Retry-After header，返回秒数；失败返回 0。"""
    try:
        hdr = exc.headers.get("Retry-After") if getattr(exc, "headers", None) else None
    except Exception:
        hdr = None
    if not hdr:
        return 0.0
    s = str(hdr).strip()
    try:
        return max(0.0, float(s))
    except ValueError:
        pass
    # HTTP 日期格式
    try:
        from email.utils import parsedate_to_datetime
        dtv = parsedate_to_datetime(s)
        if dtv is not None:
            delta = (dtv - datetime.utcnow().replace(tzinfo=dtv.tzinfo)).total_seconds()
            return max(0.0, delta)
    except Exception:
        pass
    return 0.0


def _wb_urlopen_gated(
    req: urllib.request.Request,
    timeout: float,
    *,
    token: str = "",
    max_429_retries: int = 3,
    retry_after_cap: float = 120.0,
):
    """
    带"客户端漏桶 + 429 Retry-After 精确等待"的 _https_urlopen 包装。
    - 发出前按 host+token 排队，满足 1 req/s（或对应 host 的配置）
    - 命中 429 时读 Retry-After，sleep 之后重试；无 header 时回落到 min_interval
    成功返回 response；最终失败抛 HTTPError/其它异常，与原 _https_urlopen 行为一致。
    """
    url = getattr(req, "full_url", "") or ""
    attempts = 0
    while True:
        _wb_rate_wait(url, token)
        try:
            return _https_urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempts >= max_429_retries:
                raise
            wait_s = _wb_parse_retry_after(e)
            if wait_s <= 0:
                wait_s = _wb_rate_min_interval(url)
            wait_s = min(max(wait_s, 0.1), retry_after_cap)
            try:
                _ = e.read()
            except Exception:
                pass
            time.sleep(wait_s)
            attempts += 1


def _wb_transient_ose_errno_set() -> set[int]:
    s: set[int] = {10054, 10053}
    for _name in ("ECONNRESET", "ETIMEDOUT", "EPIPE"):
        _ev = getattr(errno, _name, None)
        if _ev is not None:
            try:
                s.add(int(_ev))
            except Exception:
                pass
    return s


def _wb_is_transient_network_exc(e: Exception) -> bool:
    """
    是否属于“瞬断类网络错误”（适合小次数重试）。
    覆盖：SSL/TLS 握手、EOF、连接重置、超时、EPIPE、URLError(reason=...) 等。
    """
    if isinstance(e, ssl.SSLError):
        return True
    if isinstance(e, (ConnectionResetError, BrokenPipeError, TimeoutError)):
        return True
    if isinstance(e, urllib.error.URLError):
        r = getattr(e, "reason", None)
        if isinstance(r, ssl.SSLError):
            return True
        if isinstance(r, (ConnectionResetError, BrokenPipeError, TimeoutError)):
            return True
        if isinstance(r, OSError) and getattr(r, "errno", None) in _wb_transient_ose_errno_set():
            return True
    if isinstance(e, OSError) and getattr(e, "errno", None) in _wb_transient_ose_errno_set():
        return True
    # 兜底：字符串特征匹配（与旧逻辑 _ssl_or_eof_transient 保持一致）
    try:
        return _ssl_or_eof_transient(e)
    except Exception:
        return False


def _wb_transient_retry_conf(prefix: str) -> tuple[int, float]:
    """
    返回 (max_attempts, sleep_sec)。attempts>=1。
    prefix 示例：WB_HTTP_TRANSIENT / WB_MARKETPLACE_TRANSIENT / WB_DISCOUNTS_TRANSIENT
    """
    try:
        max_att = int((os.environ.get(prefix + "_MAX_ATTEMPTS") or "2").strip())
    except ValueError:
        max_att = 2
    max_att = max(1, min(max_att, 6))
    try:
        sleep_s = float((os.environ.get(prefix + "_SLEEP_SEC") or "0.6").strip())
    except ValueError:
        sleep_s = 0.6
    sleep_s = max(0.0, min(sleep_s, 10.0))
    return max_att, sleep_s

CONTENT_API_BASE = "https://content-api.wildberries.ru"
CARDS_LIST_URL = CONTENT_API_BASE + "/content/v2/get/cards/list"
# 类目下发布必填/可选特征（与 POST /content/v2/cards/upload 的 characteristics 对应）
OBJECT_CHARCS_URL = CONTENT_API_BASE + "/content/v2/object/charcs"
# 类目树（subjectID / subjectName），见文档「获取对象列表」
OBJECT_ALL_URL = CONTENT_API_BASE + "/content/v2/object/all"
CARDS_TRASH_URL = CONTENT_API_BASE + "/content/v2/get/cards/trash"
CARDS_DELETE_TRASH_URL = CONTENT_API_BASE + "/content/v2/cards/delete/trash"
CARDS_UPLOAD_URL = CONTENT_API_BASE + "/content/v2/cards/upload"
# 已上架卡改文案/尺寸等：官方单独「更新」接口；仅用 upload 时部分账号表现为 HTTP 200 但后台不变
CARDS_UPDATE_URL = CONTENT_API_BASE + "/content/v2/cards/update"
CARDS_MOVE_NM_URL = CONTENT_API_BASE + "/content/v2/cards/moveNm"
CARDS_ERROR_LIST_URL = CONTENT_API_BASE + "/content/v2/cards/error/list"
TAGS_LIST_URL = CONTENT_API_BASE + "/content/v2/tags"
TAG_CREATE_URL = CONTENT_API_BASE + "/content/v2/tag"
TAG_NOMENCLATURE_LINK_URL = CONTENT_API_BASE + "/content/v2/tag/nomenclature/link"
# 价格与折扣（需 Prices and Discounts 权限；可与 Content 共用同一 Token）
DISCOUNTS_PRICES_API_BASE = "https://discounts-prices-api.wildberries.ru"
PRICES_UPLOAD_TASK_URL = DISCOUNTS_PRICES_API_BASE + "/api/v2/upload/task"
# 按 nm 拉取各尺码现价/划线价（与 content 卡 sizes 互补；需 Prices and Discounts 权限）
PRICES_LIST_GOODS_FILTER_URL = DISCOUNTS_PRICES_API_BASE + "/api/v2/list/goods/filter"
MEDIA_FILE_URL = CONTENT_API_BASE + "/content/v3/media/file"
MEDIA_SAVE_URL = CONTENT_API_BASE + "/content/v3/media/save"
# 参考值字典（颜色、国家等），与 charcs 中部分属性对应；见文档「Категории, предметы и характеристики」
CONTENT_DIRECTORY_BASE = CONTENT_API_BASE + "/content/v2/directory"
_ALLOWED_DIRECTORY_KINDS = frozenset(
    {"colors", "countries", "kinds", "seasons", "vat", "collections", "video"}
)


def get_content_api_locale() -> str | None:
    """
    Content API 可选查询参数 locale（如 zh），用于 object/all、object/charcs 等返回本地化文案。
    环境变量 WB_CONTENT_LOCALE：未设置或空时默认 zh；设为 none/off/0/- 时不传 locale（兼容旧行为）。
    """
    raw = (os.environ.get("WB_CONTENT_LOCALE") or "zh").strip()
    if not raw or raw.lower() in ("none", "off", "0", "-", "no"):
        return None
    return raw


def _url_with_locale(base_url: str, locale: str | None) -> str:
    if not locale:
        return base_url
    q = urllib.parse.urlencode({"locale": locale})
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}{q}"


ANALYTICS_API_BASE = "https://seller-analytics-api.wildberries.ru"
SALES_FUNNEL_PRODUCTS_URL = ANALYTICS_API_BASE + "/api/analytics/v3/sales-funnel/products"

# Statistics API：订单/销售/库存原始流水（行级数据，适合图表）
# 单 IP 限流严格：每端点每分钟 1 次（/stocks 每分钟 1 次），后端须做缓存。
STATISTICS_API_BASE = "https://statistics-api.wildberries.ru"
STATISTICS_ORDERS_URL = STATISTICS_API_BASE + "/api/v1/supplier/orders"
STATISTICS_SALES_URL = STATISTICS_API_BASE + "/api/v1/supplier/sales"
STATISTICS_STOCKS_URL = STATISTICS_API_BASE + "/api/v1/supplier/stocks"

# Marketplace API（仓库、库存等；部分路径需 Marketplace 权限 Token）
MARKETPLACE_API_BASE = "https://marketplace-api.wildberries.ru"
WAREHOUSES_LIST_URL = MARKETPLACE_API_BASE + "/api/v3/warehouses"
# 卖家可选 office/网点目录（创建仓库前在后台选择的点；非 GET /warehouses 已绑定列表）
OFFICES_LIST_URL = MARKETPLACE_API_BASE + "/api/v3/offices"

# 卖家信息（通用接口，任意类别 Token 均可）
COMMON_API_BASE = "https://common-api.wildberries.ru"
SELLER_INFO_URL = COMMON_API_BASE + "/api/v1/seller-info"

# 用户管理（需 Users 类别 Personal token）
USER_MANAGEMENT_API_BASE = "https://user-management-api.wildberries.ru"
SELLER_USERS_URL = USER_MANAGEMENT_API_BASE + "/api/v1/users"


CARDS_BARCODES_GENERATE_URL = CONTENT_API_BASE + "/content/v2/barcodes"


def generate_barcodes(token: str, count: int):
    """
    POST /content/v2/barcodes  — 让 WB 给本卖家批量预留全平台唯一的 EAN-13 条码。
    用于：批量列队发布时，原本"本地 CRC 凑数 EAN"会撞上别人的 SKU；
        改成发布前先调一次本接口拿足量 WB-issued 条码，灌进 sizes[].skus[]，
        从根上不会再撞。
    每个 token 单次最多 5000 条；本卖家额度足够应对正常单批发布。
    返回: { "success": bool, "data": [str, ...], "error": str }
    """
    if not token:
        return {"success": False, "data": [], "error": "未配置 API Token"}
    try:
        n = int(count)
    except (TypeError, ValueError):
        return {"success": False, "data": [], "error": "count 无效"}
    if n <= 0:
        return {"success": True, "data": [], "error": ""}
    n = min(n, 5000)
    headers = {"Content-Type": "application/json"}
    if token.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {token}"
    else:
        headers["Authorization"] = f"ApiKey {token}"
    body = json.dumps({"count": n}).encode("utf-8")
    req = urllib.request.Request(
        CARDS_BARCODES_GENERATE_URL, data=body, headers=headers, method="POST"
    )
    try:
        with _wb_urlopen_gated(req, timeout=20, token=token) as resp:
            raw = resp.read().decode("utf-8")
        data = json.loads(raw) if raw.strip() else {}
        if not isinstance(data, dict):
            return {"success": False, "data": [], "error": f"响应非对象: {raw[:200]}"}
        # 部分版本：{"data": [...], "error": false} ；也兼容 {"data": {"barcodes": [...]}}
        arr_obj = data.get("data")
        codes: list[str] = []
        if isinstance(arr_obj, list):
            for x in arr_obj:
                s = str(x or "").strip()
                if s:
                    codes.append(s)
        elif isinstance(arr_obj, dict):
            inner = arr_obj.get("barcodes")
            if isinstance(inner, list):
                for x in inner:
                    s = str(x or "").strip()
                    if s:
                        codes.append(s)
        if data.get("error") and not codes:
            err_text = str(data.get("errorText") or data.get("error") or "WB 拒绝")
            return {"success": False, "data": [], "error": err_text[:300]}
        return {"success": True, "data": codes, "error": ""}
    except urllib.error.HTTPError as e:
        try:
            err = e.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            err = ""
        return {"success": False, "data": [], "error": f"HTTP {e.code}: {err}"}
    except Exception as e:
        return {"success": False, "data": [], "error": str(e)}


def get_seller_info(token: str):
    """
    获取卖家信息。GET /api/v1/seller-info，任意类别 Token 均可。
    文档: https://dev.wildberries.ru/en/docs/openapi/api-information#tag/Seller-Information
    返回: { "success": bool, "data": { "name", "sid", "tradeMark", ... }, "error": str }
    """
    if not token:
        return {"success": False, "data": {}, "error": "未配置 API Token"}
    headers = {"Content-Type": "application/json"}
    if token.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {token}"
    else:
        headers["Authorization"] = f"ApiKey {token}"
    req = urllib.request.Request(SELLER_INFO_URL, headers=headers, method="GET")
    try:
        with _wb_urlopen_gated(req, timeout=15, token=token) as resp:
            raw = resp.read().decode("utf-8")
            data = json.loads(raw) if raw.strip() else {}
            if not isinstance(data, dict):
                data = {}
            return {"success": True, "data": data, "error": ""}
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")[:300]
        return {"success": False, "data": {}, "error": f"HTTP {e.code}: {err}"}
    except Exception as e:
        return {"success": False, "data": {}, "error": str(e)}


def get_seller_users(token: str, limit: int = 100, offset: int = 0, is_invite_only: bool = False):
    """
    获取卖家用户列表（联系人、手机号等）。GET /api/v1/users，需 Users 类别 Personal token。
    文档: https://dev.wildberries.ru/en/docs/openapi/api-information#tag/Seller-User-Management
    返回: { "success": bool, "data": { "users": [...], "total": N }, "error": str }
    每项含 phone, firstName, secondName, patronymic, position, email, role, isOwner, inviteeInfo 等。
    """
    if not token:
        return {"success": False, "data": {"users": [], "total": 0}, "error": "未配置 API Token"}
    params = [f"limit={min(100, max(1, limit))}", f"offset={max(0, offset)}"]
    if is_invite_only:
        params.append("isInviteOnly=true")
    url = SELLER_USERS_URL + "?" + "&".join(params)
    headers = {"Content-Type": "application/json"}
    if token.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {token}"
    else:
        headers["Authorization"] = f"ApiKey {token}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with _https_urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
            out = json.loads(raw) if raw.strip() else {}
            users = out.get("users") if isinstance(out, dict) else []
            if not isinstance(users, list):
                users = []
            total = out.get("total", len(users))
            return {"success": True, "data": {"users": users, "total": total}, "error": ""}
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")[:300]
        return {"success": False, "data": {"users": [], "total": 0}, "error": f"HTTP {e.code}: {err}"}
    except Exception as e:
        return {"success": False, "data": {"users": [], "total": 0}, "error": str(e)}


def download_bytes_from_url(url: str, timeout: float = 90.0) -> tuple[bytes, str]:
    """
    下载 URL 二进制；返回 (data, content_type)。
    basket 图：需完整浏览器式头，否则易 404；urllib 失败时自动尝试 curl_cffi（若已安装）。
    """
    raw = (url or "").strip()
    if not raw.startswith("http"):
        raise ValueError("URL 无效")
    # 去掉行尾多余空白/换行（库里或复制常夹带）
    u = raw.split()[0]

    header_sets = (
        {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
            "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
            "Referer": "https://www.wildberries.ru/",
            "Origin": "https://www.wildberries.ru",
            "Sec-Fetch-Dest": "image",
            "Sec-Fetch-Mode": "no-cors",
            "Sec-Fetch-Site": "cross-site",
        },
        {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "*/*",
            "Referer": "https://www.wildberries.ru/catalog/",
        },
    )

    last_err: str | None = None
    for hdr in header_sets:
        try:
            req = urllib.request.Request(u, headers=hdr, method="GET")
            with _https_urlopen(req, timeout=timeout) as resp:
                data = resp.read()
                ctype = resp.headers.get("Content-Type", "") or ""
                ctype = ctype.split(";")[0].strip() or "application/octet-stream"
            return data, ctype
        except urllib.error.HTTPError as e:
            last_err = f"HTTP Error {e.code}: {e.reason}"
            if e.code != 404:
                raise
        except Exception as e:
            last_err = str(e)

    # 404 / 仍失败：curl_cffi 模拟 Chrome TLS（国内线路、防盗链时常需要）
    try:
        from curl_cffi import requests as curl_requests  # type: ignore

        for imp in ("chrome120", "chrome116"):
            try:
                r = curl_requests.get(
                    u,
                    headers=header_sets[0],
                    impersonate=imp,
                    timeout=timeout,
                    allow_redirects=True,
                )
                if r.status_code == 200 and r.content:
                    ctype = (r.headers.get("Content-Type") or "application/octet-stream").split(";")[0].strip()
                    return r.content, ctype
                last_err = f"curl_cffi http={r.status_code}"
            except Exception as e:
                last_err = str(e)
                continue
    except ImportError:
        pass

    raise OSError(last_err or f"无法下载图片: {u}（可安装 curl_cffi: pip install curl_cffi）")


def _collect_http_urls_from_json(obj, out: list | None = None) -> list:
    """递归收集 JSON 里所有 http(s) 字符串（去重保序）。"""
    if out is None:
        out = []
    if isinstance(obj, dict):
        for v in obj.values():
            _collect_http_urls_from_json(v, out)
    elif isinstance(obj, list):
        for x in obj:
            _collect_http_urls_from_json(x, out)
    elif isinstance(obj, str) and obj.startswith("http"):
        if obj not in out:
            out.append(obj)
    return out


def content_media_save_for_nm(token: str, nm_id: int, urls: list[str]) -> dict:
    """
    官方 POST /content/v3/media/save：按链接为**已有**商品卡挂媒体。
    请求体固定为 {\"nmId\": int, \"data\": [\"https://...\", ...]}（见 WB OpenAPI Work with products – Media）。
    """
    if not token:
        return {"success": False, "data": None, "error": "未配置 API Token", "raw": "", "http_status": None}
    try:
        nid = int(nm_id)
    except (TypeError, ValueError):
        return {"success": False, "data": None, "error": "nmId 无效", "raw": "", "http_status": None}
    if not urls:
        return {"success": False, "data": None, "error": "无 URL", "raw": "", "http_status": None}
    ulist = [
        u.strip().split()[0]
        for u in urls
        if u and str(u).strip().startswith("http")
    ][:30]
    if not ulist:
        return {"success": False, "data": None, "error": "无有效 URL", "raw": "", "http_status": None}
    body_obj = {"nmId": nid, "data": ulist}
    data_bytes = json.dumps(body_obj, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        MEDIA_SAVE_URL,
        data=data_bytes,
        headers=_content_api_auth_headers(token),
        method="POST",
    )
    try:
        with _https_urlopen(req, timeout=120) as resp:
            raw = resp.read().decode("utf-8")
            http_st = getattr(resp, "status", None) or resp.getcode()
        parsed = json.loads(raw) if raw.strip() else {}
        if isinstance(parsed, dict) and parsed.get("error") is True:
            return {
                "success": False,
                "data": parsed,
                "error": str(parsed.get("errorText") or parsed)[:2000],
                "raw": raw,
                "http_status": http_st,
            }
        return {"success": True, "data": parsed, "error": "", "raw": raw, "http_status": http_st}
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")
        parsed = None
        if err.strip():
            try:
                parsed = json.loads(err)
            except json.JSONDecodeError:
                pass
        return {
            "success": False,
            "data": parsed,
            "error": f"HTTP {e.code}: {err[:2000]}",
            "raw": err,
            "http_status": e.code,
        }
    except Exception as e:
        return {"success": False, "data": None, "error": str(e), "raw": "", "http_status": None}


def content_media_save_urls(token: str, urls: list[str]) -> dict:
    """已废弃：media/save 必须带 nmId，请使用 content_media_save_for_nm。"""
    return {
        "success": False,
        "data": None,
        "error": "media/save 需要卖家 nmID，请调用 content_media_save_for_nm(token, nm_id, urls)",
        "raw": "",
        "http_status": None,
    }


def content_media_upload_file(
    token: str,
    file_bytes: bytes,
    filename: str,
    content_type: str = "application/octet-stream",
    *,
    nm_id: int,
    photo_number: int,
    field_name: str = "uploadfile",
) -> dict:
    """
    POST /content/v3/media/file（multipart）。
    必填头：X-Nm-Id（WB 商品 nmID）、X-Photo-Number（从 1 起的序号）。
    表单字段名：uploadfile（官方）。

    对 ssl.SSLError、连接重置/超时/EPIPE（含 URLError 包裹的同类 reason）等：每次外层尝试内最多追加 1 次立即重试
    （间隔 WB_PUBLISH_MEDIA_FILE_TRANSIENT_RETRY_SLEEP_SEC，默认 0.5s）。
    HTTP 429（卖家维度限流）时自动重试：指数退避；默认最多 3 次（WB_PUBLISH_MEDIA_FILE_429_MAX_ATTEMPTS），
    另见 WB_PUBLISH_MEDIA_FILE_429_SLEEP_SEC、WB_PUBLISH_MEDIA_FILE_429_MAX_SLEEP_SEC。
    """
    if not token or not file_bytes:
        return {"success": False, "data": None, "error": "无 token 或空文件", "raw": ""}
    try:
        nid = int(nm_id)
        pnum = int(photo_number)
    except (TypeError, ValueError):
        return {"success": False, "data": None, "error": "nm_id / photo_number 无效", "raw": ""}
    if pnum < 1:
        return {"success": False, "data": None, "error": "photo_number 须 >= 1", "raw": ""}
    safe_fn = re.sub(r'[<>"\':\\/|?*]', "_", filename or "image.bin")[:180]
    if not safe_fn:
        safe_fn = "image.bin"
    boundary = uuid.uuid4().hex
    disp = (
        f'Content-Disposition: form-data; name="{field_name}"; filename="{safe_fn}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    )
    body = (
        f"--{boundary}\r\n".encode("utf-8")
        + disp.encode("utf-8")
        + file_bytes
        + f"\r\n--{boundary}--\r\n".encode("utf-8")
    )
    headers = dict(_content_api_auth_headers(token))
    headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    headers["X-Nm-Id"] = str(nid)
    headers["X-Photo-Number"] = str(pnum)

    def _one_attempt() -> dict:
        req = urllib.request.Request(MEDIA_FILE_URL, data=body, headers=headers, method="POST")
        try:
            with _https_urlopen(req, timeout=180) as resp:
                raw = resp.read().decode("utf-8")
                status = getattr(resp, "status", None) or resp.getcode()
            parsed = json.loads(raw) if raw.strip() else {}
            if isinstance(parsed, dict) and parsed.get("error") is True:
                return {
                    "success": False,
                    "data": parsed,
                    "error": str(parsed.get("errorText") or parsed)[:2000],
                    "raw": raw,
                    "http_status": status,
                }
            return {"success": True, "data": parsed, "error": "", "raw": raw, "http_status": status}
        except urllib.error.HTTPError as e:
            err = e.read().decode("utf-8", errors="replace")
            return {
                "success": False,
                "data": None,
                "error": f"HTTP {e.code}: {err[:2000]}",
                "raw": err,
                "http_status": e.code,
            }
        except ssl.SSLError as e:
            return {
                "success": False,
                "data": None,
                "error": str(e),
                "raw": "",
                "http_status": None,
                "_wb_transient_network": True,
            }
        except urllib.error.URLError as e:
            reason = getattr(e, "reason", None)
            if isinstance(reason, ssl.SSLError):
                return {
                    "success": False,
                    "data": None,
                    "error": str(e),
                    "raw": "",
                    "http_status": None,
                    "_wb_transient_network": True,
                }
            if isinstance(reason, (ConnectionResetError, BrokenPipeError, TimeoutError)):
                return {
                    "success": False,
                    "data": None,
                    "error": str(e),
                    "raw": "",
                    "http_status": None,
                    "_wb_transient_network": True,
                }
            if isinstance(reason, OSError):
                ren = getattr(reason, "errno", None)
                transient_ose: set[int] = {10054}
                for _name in ("ECONNRESET", "ETIMEDOUT", "EPIPE"):
                    _ev = getattr(errno, _name, None)
                    if _ev is not None:
                        transient_ose.add(int(_ev))
                if ren in transient_ose:
                    return {
                        "success": False,
                        "data": None,
                        "error": str(e),
                        "raw": "",
                        "http_status": None,
                        "_wb_transient_network": True,
                    }
            return {"success": False, "data": None, "error": str(e), "raw": "", "http_status": None}
        except (ConnectionResetError, BrokenPipeError, TimeoutError) as e:
            return {
                "success": False,
                "data": None,
                "error": str(e),
                "raw": "",
                "http_status": None,
                "_wb_transient_network": True,
            }
        except OSError as e:
            ren = getattr(e, "errno", None)
            transient_ose: set[int] = {10054}
            for _name in ("ECONNRESET", "ETIMEDOUT", "EPIPE"):
                _ev = getattr(errno, _name, None)
                if _ev is not None:
                    transient_ose.add(int(_ev))
            if ren in transient_ose:
                return {
                    "success": False,
                    "data": None,
                    "error": str(e),
                    "raw": "",
                    "http_status": None,
                    "_wb_transient_network": True,
                }
            return {"success": False, "data": None, "error": str(e), "raw": "", "http_status": None}
        except Exception as e:
            return {"success": False, "data": None, "error": str(e), "raw": "", "http_status": None}

    def _attempt_with_transient_retry() -> dict:
        r = _one_attempt()
        if r.get("success") or not r.pop("_wb_transient_network", None):
            return r
        try:
            tr_sleep = float((os.environ.get("WB_PUBLISH_MEDIA_FILE_TRANSIENT_RETRY_SLEEP_SEC") or "0.5").strip())
        except ValueError:
            tr_sleep = 0.5
        tr_sleep = max(0.1, min(tr_sleep, 10.0))
        time.sleep(tr_sleep)
        r2 = _one_attempt()
        r2.pop("_wb_transient_network", None)
        return r2

    try:
        max_att = int((os.environ.get("WB_PUBLISH_MEDIA_FILE_429_MAX_ATTEMPTS") or "3").strip())
    except ValueError:
        max_att = 3
    max_att = max(1, min(max_att, 20))
    try:
        base_sleep = float((os.environ.get("WB_PUBLISH_MEDIA_FILE_429_SLEEP_SEC") or "2").strip())
    except ValueError:
        base_sleep = 2.0
    base_sleep = max(0.5, min(base_sleep, 120.0))
    try:
        cap_sleep = float((os.environ.get("WB_PUBLISH_MEDIA_FILE_429_MAX_SLEEP_SEC") or "45").strip())
    except ValueError:
        cap_sleep = 45.0
    cap_sleep = max(base_sleep, min(cap_sleep, 300.0))

    last: dict = {"success": False, "data": None, "error": "未发起请求", "raw": ""}
    for attempt in range(max_att):
        last = _attempt_with_transient_retry()
        last.pop("_wb_transient_network", None)
        if last.get("success"):
            return last
        if last.get("http_status") != 429:
            return last
        if attempt + 1 >= max_att:
            return last
        sleep_s = min(cap_sleep, base_sleep * (2**attempt))
        print(
            f"[wb_api] media/file HTTP 429 nm={nid} photo={pnum} "
            f"第 {attempt + 1}/{max_att} 次失败，{sleep_s:.1f}s 后重试",
            flush=True,
        )
        time.sleep(sleep_s)
    return last


def wb_media_urls_from_api_response(parsed: dict | list | None) -> list[str]:
    """从 media/file 或 media/save 返回 JSON 中尽量抽出可写进 cards.upload 媒体字段的 URL。"""
    if parsed is None:
        return []
    urls = _collect_http_urls_from_json(parsed)
    # 有些返回只有相对路径或无 http，再扫常见键
    if isinstance(parsed, dict):
        data = parsed.get("data")
        if isinstance(data, dict):
            for k in ("url", "fileName", "filename", "path", "mediaPath", "name"):
                v = data.get(k)
                if isinstance(v, str) and v.startswith("http"):
                    if v not in urls:
                        urls.append(v)
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    for k in ("url", "fullPath", "fileName", "big", "c246x328", "c516x688"):
                        v = item.get(k)
                        if isinstance(v, str) and v.startswith("http"):
                            if v not in urls:
                                urls.append(v)
    # 去重保序
    seen: set[str] = set()
    out: list[str] = []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _url_needs_local_upload(u: str) -> bool:
    """WB 官方 media/save 由服务端拉链；basket/wbcontent 等常无法代拉，须本机下载再走 media/file。"""
    x = (u or "").lower()
    return "wbbasket.ru" in x or "wbcontent" in x or "wbbasket" in x


def _upload_images_via_media_file(
    token: str,
    nm_id: int,
    urls: list[str],
) -> tuple[bool, str]:
    """按顺序 POST /content/v3/media/file（multipart + X-Nm-Id / X-Photo-Number）。"""
    log_parts: list[str] = []
    ok_count = 0
    photo_num = 1
    fields = ("uploadfile", "file")
    for i, src in enumerate(urls):
        src_clean = (src or "").strip().split()[0]
        try:
            blob, ctype = download_bytes_from_url(src)
        except Exception as e:
            log_parts.append(
                f"第{i + 1}/{len(urls)} 张下载失败\n  URL: {src_clean}\n  原因: {e}"
            )
            continue
        fn = src_clean.rsplit("/", 1)[-1].split("?")[0] or f"img_{i + 1}.webp"
        if not fn.lower().endswith((".webp", ".jpg", ".jpeg", ".png", ".gif")):
            fn = fn + ".webp"
        uploaded = False
        last_err = ""
        for fld in fields:
            up = content_media_upload_file(
                token, blob, fn, ctype, nm_id=nm_id, photo_number=photo_num, field_name=fld
            )
            if not up.get("success"):
                last_err = up.get("error") or last_err
                continue
            uploaded = True
            ok_count += 1
            log_parts.append(f"media/file 序号{photo_num}（源第{i + 1}/{len(urls)}张）成功 ({fld})")
            photo_num += 1
            break
        if not uploaded:
            log_parts.append(
                f"media/file 源第{i + 1}张失败\n  URL: {src_clean}\n  原因: {(last_err or '未知')[:800]}"
            )
    ok = ok_count > 0
    return ok, "\n".join(log_parts) if log_parts else ""


def attach_media_urls_to_card(
    token: str,
    nm_id: int,
    source_urls: list[str],
    *,
    max_files: int = 15,
) -> tuple[bool, str]:
    """
    给卖家侧已有 nmID 的商品挂图：
    - 若存在 basket/wbcontent 等链接：跳过 media/save（WB 服务端无法拉取），本机下载后走 media/file；
    - 若全部为公网直链：先 media/save，失败再整批改走 media/file。
    """
    urls = [
        u.strip()
        for u in source_urls
        if isinstance(u, str) and u.startswith("http")
    ][: max(1, max_files)]
    if not urls:
        return False, "无有效图片 URL"

    any_basket = any(_url_needs_local_upload(u) for u in urls)
    if any_basket:
        msg_pre = (
            "检测到 basket/wbcontent 图链：WB 无法用 media/save 代下载，已改本机拉取后走 media/file。"
            "若本机仍 404，请安装: pip install curl_cffi"
        )
        ok, sub = _upload_images_via_media_file(token, nm_id, urls)
        return ok, f"{msg_pre}\n{sub}"

    sr = content_media_save_for_nm(token, nm_id, urls)
    if sr.get("success"):
        return (
            True,
            f"media/save HTTP {sr.get('http_status')}：已提交公网链接由 WB 拉取。",
        )

    err_txt = (sr.get("error") or "")[:2000]
    ok, sub = _upload_images_via_media_file(token, nm_id, urls)
    if ok:
        return True, f"media/save 未成功，已改 media/file：{err_txt[:400]}\n{sub}"
    return False, f"media/save 失败: {err_txt}\nmedia/file 亦失败:\n{sub}"


def _content_api_auth_headers(token: str) -> dict:
    h = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
    }
    if token.startswith("eyJ"):
        h["Authorization"] = f"Bearer {token}"
    else:
        h["Authorization"] = f"ApiKey {token}"
    return h


def _ssl_or_eof_transient(err: Exception) -> bool:
    """国内/部分网络对 urllib TLS 易握手被掐断，可改走 curl_cffi。"""
    s = str(err).upper()
    keys = (
        "SSL",
        "TLS",
        "EOF",
        "UNEXPECTED_EOF",
        "WRONG_VERSION",
        "CONNECTION_RESET",
        "BROKEN PIPE",
        "10054",
        "10053",
        "CERTIFICATE",
    )
    return any(k in s for k in keys)


def _content_api_get_bytes(url: str, token: str, timeout: float) -> bytes:
    """
    Content API GET 正文。先 urllib；遇 SSL/EOF 等再试 curl_cffi 模拟 Chrome（与 basket 图下载逻辑一致）。
    环境变量 WB_CONTENT_USE_CURL=1 时跳过 urllib，直接用 curl_cffi。
    """
    headers = _content_api_auth_headers(token)
    force_curl = os.environ.get("WB_CONTENT_USE_CURL", "").strip().lower() in ("1", "true", "yes")

    def _via_curl() -> bytes:
        from curl_cffi import requests as curl_requests  # type: ignore

        r = curl_requests.get(
            url,
            headers=headers,
            timeout=timeout,
            impersonate="chrome120",
        )
        data = r.content if isinstance(r.content, (bytes, bytearray)) else bytes(r.content or b"")
        if r.status_code >= 400:
            fp = io.BytesIO(data)
            hdrs = dict(r.headers) if hasattr(r.headers, "items") else {}
            raise urllib.error.HTTPError(
                url,
                r.status_code,
                r.reason or str(r.status_code),
                hdrs,
                fp,
            )
        return data

    if force_curl:
        return _via_curl()

    req = urllib.request.Request(url, headers=headers, method="GET")
    max_att, sleep_s = _wb_transient_retry_conf("WB_HTTP_TRANSIENT")
    last_exc: Exception | None = None
    for attempt in range(max_att):
        try:
            with _https_urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError:
            raise
        except Exception as e:
            last_exc = e
            if not _wb_is_transient_network_exc(e):
                raise
            if attempt + 1 < max_att and sleep_s > 0:
                time.sleep(sleep_s)
                continue
            break
    # transient 仍失败：按旧逻辑尝试 curl_cffi
    try:
        return _via_curl()
    except ImportError:
        if last_exc is not None:
            raise last_exc
        raise


def _content_cards_post_curl(token: str, data_bytes: bytes, url: str) -> dict[str, Any]:
    """POST content 卡 JSON（与 urllib 路径同形返回）；遇国内 TLS 掐断时用 curl_cffi 模拟 Chrome。"""
    from curl_cffi import requests as curl_requests  # type: ignore

    headers = dict(_content_api_auth_headers(token))
    r = curl_requests.post(
        url,
        data=data_bytes,
        headers=headers,
        timeout=120,
        impersonate="chrome120",
    )
    raw = r.text if isinstance(getattr(r, "text", None), str) else (r.content or b"").decode("utf-8", errors="replace")
    status = int(r.status_code)
    if status >= 400:
        try:
            parsed = json.loads(raw) if raw.strip() else None
        except json.JSONDecodeError:
            parsed = None
        return {
            "success": False,
            "data": parsed,
            "error": f"HTTP {status}: {raw[:4000]}",
            "raw": raw,
            "http_status": status,
        }
    out = json.loads(raw) if raw.strip() else {}
    return {"success": True, "data": out, "error": "", "raw": raw, "http_status": status}


def _content_cards_post(token: str, cards: list, url: str) -> dict[str, Any]:
    """POST JSON 数组到 content 卡接口（upload / update 等共用）。"""
    if not token:
        return {"success": False, "data": None, "error": "未配置 API Token", "raw": "", "http_status": None}
    if not isinstance(cards, list) or not cards:
        return {"success": False, "data": None, "error": "cards 必须为非空 list", "raw": "", "http_status": None}
    data_bytes = json.dumps(cards, ensure_ascii=False, default=str).encode("utf-8")
    force_curl = os.environ.get("WB_CONTENT_USE_CURL", "").strip().lower() in ("1", "true", "yes")
    if force_curl:
        try:
            return _content_cards_post_curl(token, data_bytes, url)
        except ImportError:
            return {
                "success": False,
                "data": None,
                "error": "WB_CONTENT_USE_CURL=1 但未安装 curl_cffi（pip install curl_cffi）",
                "raw": "",
                "http_status": None,
            }
        except Exception as e:
            return {"success": False, "data": None, "error": str(e), "raw": "", "http_status": None}

    req = urllib.request.Request(
        url,
        data=data_bytes,
        headers=_content_api_auth_headers(token),
        method="POST",
    )
    try:
        with _https_urlopen(req, timeout=120) as resp:
            raw = resp.read().decode("utf-8")
            status = getattr(resp, "status", None) or resp.getcode()
        out = json.loads(raw) if raw.strip() else {}
        return {"success": True, "data": out, "error": "", "raw": raw, "http_status": status}
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(err) if err.strip() else None
        except json.JSONDecodeError:
            parsed = None
        return {
            "success": False,
            "data": parsed,
            "error": f"HTTP {e.code}: {err[:4000]}",
            "raw": err,
            "http_status": e.code,
        }
    except Exception as e:
        if _ssl_or_eof_transient(e):
            try:
                return _content_cards_post_curl(token, data_bytes, url)
            except ImportError:
                return {"success": False, "data": None, "error": str(e), "raw": "", "http_status": None}
        return {"success": False, "data": None, "error": str(e), "raw": "", "http_status": None}


def content_cards_upload(token: str, cards: list):
    """
    创建/更新商品卡片。WB Content API: POST /content/v2/cards/upload
    cards: 文档中的「请求体数组」，每项含 subjectID、variants 等。
    返回: {
      "success": bool,
      "data": 解析后的 JSON 或 None,
      "error": str,
      "raw": 原始响应字符串（成功时）,
      "http_status": int|None,
    }
    """
    return _content_cards_post(token, cards, CARDS_UPLOAD_URL)


def content_cards_move_nm_merge_by_imt(token: str, target_imt: int, nm_ids: list[int]) -> dict[str, Any]:
    """
    WB Content API: POST /content/v2/cards/moveNm — **合并**（OpenAPI requestMoveNmsImtConn）。

    请求体：{"targetIMT": int, "nmIDs": int[]}，单次 1–30 个 nmID（本函数要求至少 2 个）。
    文档：https://dev.wildberries.ru/en/docs/openapi/work-with-products#tag/Product-Cards/paths/~1content~1v2~1cards~1moveNm/post
    """
    if not token:
        return {"success": False, "data": None, "error": "未配置 API Token", "raw": "", "http_status": None}
    try:
        timt = int(target_imt)
    except (TypeError, ValueError):
        return {"success": False, "data": None, "error": "target_imt 无效", "raw": "", "http_status": None}
    if timt < 1:
        return {"success": False, "data": None, "error": "target_imt 须为正整数", "raw": "", "http_status": None}
    nml: list[int] = []
    seen: set[int] = set()
    for x in nm_ids or []:
        try:
            v = int(x)
        except (TypeError, ValueError):
            continue
        if v > 0 and v not in seen:
            seen.add(v)
            nml.append(v)
    if len(nml) < 2:
        return {"success": False, "data": None, "error": "合并须至少 2 个不同 nmID", "raw": "", "http_status": None}
    if len(nml) > 30:
        return {"success": False, "data": None, "error": "单次最多 30 个 nmID", "raw": "", "http_status": None}
    body = {"targetIMT": timt, "nmIDs": nml}
    return content_cards_move_nm(token, body)


def content_cards_move_nm(token: str, body: Any):
    """
    WB Content API: POST /content/v2/cards/moveNm（合并/拆分卖家卡）。

    - **合并（当前官方）**：dict `{"targetIMT": int, "nmIDs": [int, ...]}`（见 content_cards_move_nm_merge_by_imt）。
    - **历史/其它形态**：部分环境曾用 JSON 数组 [{"nmID","targetNmID"},...]；以 WB 返回为准。
    """
    if not token:
        return {"success": False, "data": None, "error": "未配置 API Token", "raw": "", "http_status": None}
    if body is None:
        return {"success": False, "data": None, "error": "body 不能为空", "raw": "", "http_status": None}
    if isinstance(body, list) and len(body) == 0:
        return {"success": False, "data": None, "error": "body 不能为空", "raw": "", "http_status": None}
    if isinstance(body, dict) and len(body) == 0:
        return {"success": False, "data": None, "error": "body 不能为空", "raw": "", "http_status": None}
    data_bytes = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
    req = urllib.request.Request(
        CARDS_MOVE_NM_URL,
        data=data_bytes,
        headers=_content_api_auth_headers(token),
        method="POST",
    )
    try:
        with _https_urlopen(req, timeout=120) as resp:
            raw = resp.read().decode("utf-8")
            status = getattr(resp, "status", None) or resp.getcode()
        out = json.loads(raw) if raw.strip() else {}
        return {"success": True, "data": out, "error": "", "raw": raw, "http_status": status}
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(err) if err.strip() else None
        except json.JSONDecodeError:
            parsed = None
        return {
            "success": False,
            "data": parsed,
            "error": f"HTTP {e.code}: {err[:4000]}",
            "raw": err,
            "http_status": e.code,
        }
    except Exception as e:
        return {"success": False, "data": None, "error": str(e), "raw": "", "http_status": None}


def _wb_prices_upload_task_body_is_already_set(parsed: Any) -> bool:
    """WB 常见响应：价折与本次提交一致时已存在，HTTP 400 + errorText（或 200 包 error:true）。"""
    if not isinstance(parsed, dict):
        return False
    et = str(parsed.get("errorText") or "").strip().lower()
    # 复合文案（如「货号不对」与「已设置」并列）不得整体当成功，否则明细里价折 OK 与日志矛盾
    if "incorrect" in et and "item" in et:
        return False
    if "specified incorrectly" in et:
        return False
    if "specified prices and discounts are already set" in et:
        return True
    # 兼容标点/空格差异或官方微调文案
    return "already set" in et and "price" in et and "discount" in et


def _wb_prices_upload_task_business_errors(parsed: Any) -> str:
    """
    WB 价折 POST /api/v2/upload/task：HTTP 200 时仍可能在根或 data 内带 additionalErrors，
    与 content cards/upload 类似；此前未解析会导致「接口已拒绝但本库判 success=True」。
    """
    if not isinstance(parsed, dict):
        return ""
    lines: list[str] = []

    def _ae(ae: Any, prefix: str) -> None:
        if ae is None or ae == {} or ae == []:
            return
        try:
            lines.append(f"{prefix}: {json.dumps(ae, ensure_ascii=False)[:1800]}")
        except TypeError:
            lines.append(f"{prefix}: {str(ae)[:1800]}")

    _ae(parsed.get("additionalErrors"), "additionalErrors")

    data = parsed.get("data")
    if isinstance(data, dict):
        if data.get("error") is True:
            dt = data.get("errorText") or data.get("message")
            if isinstance(dt, str) and dt.strip():
                lines.append("data.errorText: " + dt.strip()[:800])
            elif not lines:
                lines.append("data.error: true")
        _ae(data.get("additionalErrors"), "data.additionalErrors")

    if not lines:
        return ""
    return "; ".join(lines)[:2000]


def discounts_prices_upload_task(token: str, goods: list) -> dict:
    """
    WB Prices API: POST /api/v2/upload/task
    为每个 nmID 设置 price（折扣前整数价；本采集台由 wb_publish_service 从 publish_*_cny 元×100 后按旧戈比÷100 口径生成）与 discount（0–99，百分比）。
    goods: [{"nmID": int, "price": int, "discount": int}, ...]，最多 1000 条。
    文档: https://dev.wildberries.ru/en/docs/openapi/work-with-products#tag/Prices-and-Discounts
    返回: success / data / error / raw / http_status（与 content_cards_upload 形态一致）

    若服务端返回「Specified prices and discounts are already set」，视为已成功（与当前价折一致），success=True。
    """
    if not token:
        return {"success": False, "data": None, "error": "未配置 API Token", "raw": "", "http_status": None}
    if not isinstance(goods, list) or not goods:
        return {"success": False, "data": None, "error": "goods 必须为非空 list", "raw": "", "http_status": None}
    body = {"data": goods}
    data_bytes = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
    req = urllib.request.Request(
        PRICES_UPLOAD_TASK_URL,
        data=data_bytes,
        headers=_content_api_auth_headers(token),
        method="POST",
    )
    try:
        with _https_urlopen(req, timeout=90) as resp:
            raw = resp.read().decode("utf-8")
            status = getattr(resp, "status", None) or resp.getcode()
        out = json.loads(raw) if raw.strip() else {}
        if isinstance(out, dict) and out.get("error") is True:
            if _wb_prices_upload_task_body_is_already_set(out):
                return {"success": True, "data": out, "error": "", "raw": raw, "http_status": status}
            return {
                "success": False,
                "data": out,
                "error": str(out.get("errorText") or out)[:2000],
                "raw": raw,
                "http_status": status,
            }
        biz = _wb_prices_upload_task_business_errors(out)
        if biz:
            return {
                "success": False,
                "data": out if isinstance(out, dict) else None,
                "error": biz,
                "raw": raw,
                "http_status": status,
            }
        return {"success": True, "data": out, "error": "", "raw": raw, "http_status": status}
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(err) if err.strip() else None
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict) and _wb_prices_upload_task_body_is_already_set(parsed):
            return {"success": True, "data": parsed, "error": "", "raw": err, "http_status": e.code}
        if isinstance(parsed, dict):
            biz = _wb_prices_upload_task_business_errors(parsed)
            if biz:
                return {
                    "success": False,
                    "data": parsed,
                    "error": biz,
                    "raw": err,
                    "http_status": e.code,
                }
        return {
            "success": False,
            "data": parsed,
            "error": f"HTTP {e.code}: {err[:4000]}",
            "raw": err,
            "http_status": e.code,
        }
    except Exception as e:
        return {"success": False, "data": None, "error": str(e), "raw": "", "http_status": None}


def _prices_list_goods_filter_extract_list(parsed: Any) -> list:
    """解析 GET/POST list/goods/filter 响应中的 data.listGoods。"""
    if not isinstance(parsed, dict):
        return []
    data = parsed.get("data")
    if not isinstance(data, dict):
        return []
    goods = data.get("listGoods") or data.get("list_goods") or []
    return goods if isinstance(goods, list) else []


def _discounts_prices_post_json(
    token: str, url: str, body_obj: dict[str, Any], timeout: float = 90.0
) -> dict[str, Any]:
    """向 discounts-prices-api 发送 JSON 对象（与 upload/task 同类 host，复用 SSL/curl 回退）。"""
    if not token:
        return {"success": False, "data": None, "error": "未配置 API Token", "raw": "", "http_status": None}
    if not isinstance(body_obj, dict):
        return {"success": False, "data": None, "error": "body 须为 dict", "raw": "", "http_status": None}
    data_bytes = json.dumps(body_obj, ensure_ascii=False, default=str).encode("utf-8")
    force_curl = os.environ.get("WB_CONTENT_USE_CURL", "").strip().lower() in ("1", "true", "yes")
    if force_curl:
        try:
            return _content_cards_post_curl(token, data_bytes, url)
        except ImportError:
            return {
                "success": False,
                "data": None,
                "error": "WB_CONTENT_USE_CURL=1 但未安装 curl_cffi（pip install curl_cffi）",
                "raw": "",
                "http_status": None,
            }
        except Exception as e:
            return {"success": False, "data": None, "error": str(e), "raw": "", "http_status": None}
    req = urllib.request.Request(
        url,
        data=data_bytes,
        headers=_content_api_auth_headers(token),
        method="POST",
    )
    max_att, sleep_s = _wb_transient_retry_conf("WB_DISCOUNTS_TRANSIENT")
    last_exc: Exception | None = None
    for attempt in range(max_att):
        try:
            with _https_urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                status = getattr(resp, "status", None) or resp.getcode()
            out = json.loads(raw) if raw.strip() else {}
            return {"success": True, "data": out, "error": "", "raw": raw, "http_status": status}
        except urllib.error.HTTPError as e:
            err = e.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(err) if err.strip() else None
            except json.JSONDecodeError:
                parsed = None
            return {
                "success": False,
                "data": parsed,
                "error": f"HTTP {e.code}: {err[:4000]}",
                "raw": err,
                "http_status": e.code,
            }
        except Exception as e:
            last_exc = e
            if not _wb_is_transient_network_exc(e):
                return {"success": False, "data": None, "error": str(e), "raw": "", "http_status": None}
            if attempt + 1 < max_att and sleep_s > 0:
                time.sleep(sleep_s)
                continue
            break
    # transient 仍失败：尝试 curl_cffi（与旧逻辑一致）
    if last_exc is not None and _ssl_or_eof_transient(last_exc):
        try:
            return _content_cards_post_curl(token, data_bytes, url)
        except ImportError:
            return {"success": False, "data": None, "error": str(last_exc), "raw": "", "http_status": None}
        except Exception as e:
            return {"success": False, "data": None, "error": str(e), "raw": "", "http_status": None}
    return {"success": False, "data": None, "error": str(last_exc) if last_exc is not None else "请求失败", "raw": "", "http_status": None}


def prices_list_goods_filter_page(
    token: str, limit: int = 1000, offset: int = 0
) -> dict[str, Any]:
    """
    WB Prices API: GET /api/v2/list/goods/filter — 不传 filterNmID，按 limit/offset 分页拉取全店有价商品。
    文档: limit<=1000，直至 listGoods 为空。
    返回: success, list_goods（list[dict] 原始条目）, error, http_status, raw
    """
    out_empty: dict[str, Any] = {
        "success": False,
        "list_goods": [],
        "error": "",
        "http_status": None,
        "raw": "",
    }
    if not token:
        out_empty["error"] = "未配置 API Token"
        return out_empty
    try:
        lim = int(limit)
        off = int(offset)
    except (TypeError, ValueError):
        out_empty["error"] = "limit/offset 无效"
        return out_empty
    if lim < 1:
        lim = 1000
    if lim > 1000:
        lim = 1000
    if off < 0:
        off = 0
    q = urllib.parse.urlencode({"limit": lim, "offset": off})
    url = f"{PRICES_LIST_GOODS_FILTER_URL}?{q}"
    try:
        raw_bytes = _content_api_get_bytes(url, token, timeout=90.0)
        raw = raw_bytes.decode("utf-8", errors="replace")
        parsed = json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as e:
        try:
            err = e.read().decode("utf-8", errors="replace")
        except Exception:
            err = str(e)
        out_empty["error"] = f"HTTP {e.code}: {err[:2000]}"
        out_empty["http_status"] = e.code
        out_empty["raw"] = err
        return out_empty
    except Exception as e:
        out_empty["error"] = str(e)
        return out_empty
    if isinstance(parsed, dict) and parsed.get("error") is True:
        return {
            "success": False,
            "list_goods": [],
            "error": str(parsed.get("errorText") or parsed)[:2000],
            "http_status": 200,
            "raw": raw,
        }
    goods = _prices_list_goods_filter_extract_list(parsed)
    clean: list = []
    for g in goods:
        if isinstance(g, dict):
            clean.append(g)
    return {"success": True, "list_goods": clean, "error": "", "http_status": 200, "raw": raw}


def prices_list_goods_filter_by_nm_list(token: str, nm_ids: list[int]) -> dict[str, Any]:
    """
    WB Prices API: POST /api/v2/list/goods/filter，请求体 {"nmList": [...]}，最多 1000 个 nm。
    返回: success, list_goods, error, http_status, raw
    """
    out_empty: dict[str, Any] = {
        "success": False,
        "list_goods": [],
        "error": "",
        "http_status": None,
        "raw": "",
    }
    if not token:
        out_empty["error"] = "未配置 API Token"
        return out_empty
    if not isinstance(nm_ids, list) or not nm_ids:
        out_empty["error"] = "nm_ids 须为非空 list"
        return out_empty
    nml: list[int] = []
    seen: set[int] = set()
    for x in nm_ids:
        try:
            v = int(x)
        except (TypeError, ValueError):
            continue
        if v < 1 or v in seen:
            continue
        seen.add(v)
        nml.append(v)
        if len(nml) >= 1000:
            break
    if not nml:
        out_empty["error"] = "无有效 nm_id"
        return out_empty
    pr = _discounts_prices_post_json(token, PRICES_LIST_GOODS_FILTER_URL, {"nmList": nml}, timeout=90.0)
    raw = str(pr.get("raw") or "")
    if not pr.get("success"):
        out_empty["error"] = str(pr.get("error") or "")[:2000]
        out_empty["http_status"] = pr.get("http_status")
        out_empty["raw"] = raw
        return out_empty
    out_data = pr.get("data")
    if isinstance(out_data, dict) and out_data.get("error") is True:
        return {
            "success": False,
            "list_goods": [],
            "error": str(out_data.get("errorText") or out_data)[:2000],
            "http_status": pr.get("http_status"),
            "raw": raw,
        }
    goods = _prices_list_goods_filter_extract_list(out_data)
    clean = [g for g in goods if isinstance(g, dict)]
    return {
        "success": True,
        "list_goods": clean,
        "error": "",
        "http_status": pr.get("http_status"),
        "raw": raw,
    }


def prices_list_goods_filter_by_nm(token: str, nm_id: int) -> dict[str, Any]:
    """
    WB Prices API: GET /api/v2/list/goods/filter?filterNmID=&limit=&offset=
    返回指定 nmID 对应条目里 sizes[]（含 sizeID、price、discountedPrice、techSizeName 等），
    用于已发布编辑页回填卢布价与推导 CNY（content 卡 sizes 常不带价）。
    """
    out_empty: dict[str, Any] = {
        "success": False,
        "sizes": [],
        "error": "",
        "http_status": None,
        "raw": "",
    }
    if not token:
        out_empty["error"] = "未配置 API Token"
        return out_empty
    try:
        target = int(nm_id)
    except (TypeError, ValueError):
        out_empty["error"] = "nm_id 无效"
        return out_empty
    if target <= 0:
        out_empty["error"] = "nm_id 无效"
        return out_empty
    q = urllib.parse.urlencode({"filterNmID": target, "limit": 1000, "offset": 0})
    url = f"{PRICES_LIST_GOODS_FILTER_URL}?{q}"
    try:
        raw_bytes = _content_api_get_bytes(url, token, timeout=60.0)
        raw = raw_bytes.decode("utf-8", errors="replace")
        parsed = json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as e:
        try:
            err = e.read().decode("utf-8", errors="replace")
        except Exception:
            err = str(e)
        out_empty["error"] = f"HTTP {e.code}: {err[:2000]}"
        out_empty["http_status"] = e.code
        out_empty["raw"] = err
        return out_empty
    except Exception as e:
        out_empty["error"] = str(e)
        return out_empty
    if isinstance(parsed, dict) and parsed.get("error") is True:
        return {
            "success": False,
            "sizes": [],
            "error": str(parsed.get("errorText") or parsed)[:2000],
            "http_status": 200,
            "raw": raw,
        }
    data = parsed.get("data") if isinstance(parsed, dict) else None
    goods: list = []
    if isinstance(data, dict):
        goods = data.get("listGoods") or data.get("list_goods") or []
    if not isinstance(goods, list):
        goods = []
    for g in goods:
        if not isinstance(g, dict):
            continue
        gnm = g.get("nmID") if g.get("nmID") is not None else g.get("nmId")
        try:
            if int(gnm) != target:
                continue
        except (TypeError, ValueError):
            continue
        sz = g.get("sizes")
        if isinstance(sz, list):
            return {
                "success": True,
                "sizes": sz,
                "error": "",
                "http_status": 200,
                "raw": raw,
            }
    return {"success": True, "sizes": [], "error": "", "http_status": 200, "raw": raw}


def _extract_subject_id_from_card(card: dict):
    if not isinstance(card, dict):
        return None
    for k in ("subjectID", "subjectId", "objectID", "objectId"):
        v = card.get(k)
        if v is not None:
            try:
                return int(v)
            except Exception:
                pass
    return None


def _extract_variants_from_card(card: dict) -> list:
    if not isinstance(card, dict):
        return []
    for k in ("variants", "nomenclatures"):
        v = card.get(k)
        if isinstance(v, list):
            return [x for x in v if isinstance(x, dict)]
    # 兼容：有些返回把字段平铺在卡片层
    nm = card.get("nmID") or card.get("nmId")
    if nm is None:
        return []
    one = {}
    for k in (
        "nmID",
        "nmId",
        "vendorCode",
        "title",
        "brand",
        "description",
        "dimensions",
        "sizes",
        "characteristics",
    ):
        if k in card:
            one[k] = card.get(k)
    if "nmID" not in one:
        one["nmID"] = nm
    return [one]


def _json_obj_contains_nm_id(obj: Any, target: int) -> bool:
    """列表卡片可能在顶层或 sizes/nomenclatures 嵌套中带 nmID。"""
    if isinstance(obj, dict):
        for k in ("nmID", "nmId"):
            if k not in obj:
                continue
            try:
                if int(obj[k]) == target:
                    return True
            except (TypeError, ValueError):
                continue
        for v in obj.values():
            if _json_obj_contains_nm_id(v, target):
                return True
    elif isinstance(obj, list):
        for x in obj:
            if _json_obj_contains_nm_id(x, target):
                return True
    return False


def _photo_count_from_card_layer(layer: dict) -> int:
    """从卡片/变体/尺码单层 dict 解析图片数量（get/cards/list 常见 photos 或 media.photoCount）。"""
    if not isinstance(layer, dict):
        return 0
    ph = layer.get("photos")
    if ph is None:
        ph = layer.get("Photos")
    if isinstance(ph, list):
        return len([x for x in ph if x is not None and x != ""])
    media = layer.get("media")
    if isinstance(media, dict):
        for k in ("photoCount", "photo_count", "count"):
            v = media.get(k)
            if v is not None:
                try:
                    return max(int(v), 0)
                except (TypeError, ValueError):
                    pass
    return 0


def _nm_id_from_card_dict(d: dict) -> int | None:
    for k in ("nmID", "nmId"):
        if k not in d:
            continue
        try:
            return int(d[k])
        except (TypeError, ValueError):
            continue
    return None


def _positive_nm_from_dict(d: dict) -> int | None:
    n = _nm_id_from_card_dict(d)
    if n is None or n <= 0:
        return None
    return n


def _strip_zero_nm_ids_recursive(obj: Any) -> None:
    """
    WB content/v2/cards/update：任意嵌套处出现 nmID/nmId 且值 <=0 均会触发 400。
    卖家列表返回的整卡镜像里，0 可能出现在 sizes 深层、nomenclatures、嵌套 dict 等，需整树清理。
    """
    if isinstance(obj, dict):
        for kk in ("nmID", "nmId"):
            if kk not in obj:
                continue
            try:
                if int(obj[kk]) <= 0:
                    del obj[kk]
            except (TypeError, ValueError):
                del obj[kk]
        for k, val in list(obj.items()):
            if k in ("nmID", "nmId"):
                continue
            _strip_zero_nm_ids_recursive(val)
    elif isinstance(obj, list):
        for x in obj:
            _strip_zero_nm_ids_recursive(x)


def _sanitize_nm_ids_for_cards_update(
    variants: list[Any], target_v: dict, snm: int
) -> None:
    """提交 content/v2/cards/update 前规范化 nmID：当前编辑 variant 强制为卖家 nm，去掉 0 与重复 nmId。"""
    snm_i = int(snm)
    for v in variants:
        if not isinstance(v, dict):
            continue
        if v is target_v:
            v["nmID"] = snm_i
            v.pop("nmId", None)
        else:
            pid = _positive_nm_from_dict(v)
            if pid is not None:
                v["nmID"] = pid
                v.pop("nmId", None)
            else:
                for kk in ("nmID", "nmId"):
                    if kk not in v:
                        continue
                    try:
                        if int(v[kk]) <= 0:
                            del v[kk]
                    except (TypeError, ValueError):
                        del v[kk]
        _strip_zero_nm_ids_recursive(v)


def _clean_sizes_for_cards_update(sizes: Any) -> list[dict[str, Any]]:
    """
    content/v2/cards/update 的 sizes[]：官方禁止通过该接口改 photos/video/tags；
    列表接口常在尺码上带 nmID=0 占位，需剔除以免 400。
    """
    if not isinstance(sizes, list):
        return []
    skip = frozenset({"photos", "video", "tags", "nmID", "nmId", "nm_id", "mediaFiles"})
    out: list[dict[str, Any]] = []
    for s in sizes:
        if not isinstance(s, dict):
            continue
        out.append({k: v for k, v in s.items() if k not in skip})
    return out


def _imt_id_from_seller_card(card: dict | None) -> int | None:
    if not isinstance(card, dict):
        return None
    for k in ("imtID", "imtId", "imt_id"):
        raw = card.get(k)
        if raw is None or str(raw).strip() == "":
            continue
        try:
            imt = int(raw)
            return imt if imt > 0 else None
        except (TypeError, ValueError):
            continue
    return None


def _body_for_content_cards_v2_update(target_v: dict, snm: int, vc: str) -> dict[str, Any]:
    """
    官方 POST /content/v2/cards/update：请求体为数组，元素为单张卡的扁平字段（nmID、vendorCode、sizes…），
    与 POST /content/v2/cards/upload 的 { subjectID, variants[] } 不同。
    文档：dev.wildberries.ru OpenAPI «Редактирование карточек товаров» /content/v2/cards/update
    """
    import copy

    snm_i = int(snm)
    body: dict[str, Any] = {
        "nmID": snm_i,
        "vendorCode": str(vc or "").strip()[:255],
        "brand": str(target_v.get("brand") or "").strip()[:200],
        "title": str(target_v.get("title") or "").strip()[:600],
        "description": str(target_v.get("description") or "").strip()[:15000],
    }
    dims = target_v.get("dimensions")
    if isinstance(dims, dict) and dims:
        body["dimensions"] = copy.deepcopy(dims)
    ch = target_v.get("characteristics")
    if isinstance(ch, list) and ch:
        body["characteristics"] = copy.deepcopy(ch)
    wholesale = target_v.get("wholesale")
    if isinstance(wholesale, dict) and wholesale:
        body["wholesale"] = copy.deepcopy(wholesale)
    body["sizes"] = _clean_sizes_for_cards_update(copy.deepcopy(target_v.get("sizes")))
    _strip_zero_nm_ids_recursive(body)
    body["nmID"] = snm_i
    return body


def count_photos_on_seller_card_for_nm(card: dict, nm_id: int) -> int:
    """
    从 POST /content/v2/get/cards/list 返回的单卡 JSON 上，统计与指定卖家 nmID 对应的图片张数。
    多变体卡可能在 variants/sizes 子层带 nmID 与 photos；尽力取匹配子层与顶层中的较大值。
    """
    try:
        target = int(nm_id)
    except (TypeError, ValueError):
        return 0
    if not isinstance(card, dict):
        return 0

    best = 0
    top_nm = _nm_id_from_card_dict(card)
    if top_nm == target:
        best = max(best, _photo_count_from_card_layer(card))

    for arr_key in ("variants", "nomenclatures"):
        arr = card.get(arr_key)
        if not isinstance(arr, list):
            continue
        for v in arr:
            if not isinstance(v, dict):
                continue
            if _nm_id_from_card_dict(v) == target:
                best = max(best, _photo_count_from_card_layer(v))
            sizes = v.get("sizes")
            if isinstance(sizes, list):
                for s in sizes:
                    if isinstance(s, dict) and _nm_id_from_card_dict(s) == target:
                        best = max(best, _photo_count_from_card_layer(s))

    for arr_key in ("sizes", "nomenclatures"):
        arr = card.get(arr_key)
        if not isinstance(arr, list):
            continue
        for s in arr:
            if isinstance(s, dict) and _nm_id_from_card_dict(s) == target:
                best = max(best, _photo_count_from_card_layer(s))

    if best == 0 and _json_obj_contains_nm_id(card, target):
        best = max(best, _photo_count_from_card_layer(card))

    return best


def _find_seller_card_by_nm(token: str, nm_id: int, max_pages: int = 20):
    """
    在卖家商品列表中定位含指定 nmID 的卡片。
    WB filter.withPhoto 默认行为会导致「已挂图」卡不出现在未指定 withPhoto 的列表中；
    因此先 textSearch nmID，再分别用 withPhoto=1 / 0 分页扫描。
    """
    try:
        target = int(nm_id)
    except (TypeError, ValueError):
        return None, "nmID 无效"

    def _pick_card(rows: list) -> dict | None:
        for card in rows:
            if isinstance(card, dict) and _json_obj_contains_nm_id(card, target):
                return card
        return None

    def _paginate_find(with_photo: int) -> tuple[dict | None, str]:
        cursor_next = None
        last_err = ""
        for _ in range(max(1, int(max_pages))):
            result = get_product_list(
                token,
                limit=100,
                cursor_next=cursor_next,
                with_photo=with_photo,
                verbose=False,
            )
            if not result.get("success"):
                try:
                    from . import wb_publish_service as _wps

                    _wps._publish_log_wb_failure_if_official(
                        f"get/cards/list 分页 withPhoto={with_photo}（定位卖家 nmID={target}）",
                        result,
                    )
                except Exception:
                    pass
                last_err = result.get("error") or "获取商品列表失败"
                return None, last_err
            rows = result.get("data") or []
            hit = _pick_card(rows)
            if hit is not None:
                return hit, ""
            if not rows:
                break
            cur = result.get("cursor") or {}
            if not isinstance(cur, dict):
                break
            nm_c = cur.get("nmID") if cur else None
            if nm_c is None:
                nm_c = cur.get("nmId")
            ua = cur.get("updatedAt")
            if nm_c is None and ua is None:
                break
            cursor_next = {"limit": 100, "nmID": nm_c, "updatedAt": ua}
        return None, ""

    r_ts = get_product_list(
        token,
        limit=100,
        cursor_next=None,
        text_search=str(target),
        with_photo=-1,
        verbose=False,
    )
    if not r_ts.get("success"):
        try:
            from . import wb_publish_service as _wps

            _wps._publish_log_wb_failure_if_official(
                f"get/cards/list textSearch nmID={target}（按卖家 nm 定位卡片）", r_ts
            )
        except Exception:
            pass
    if r_ts.get("success"):
        hit = _pick_card(r_ts.get("data") or [])
        if hit is not None:
            return hit, ""

    for wp in (1, 0):
        card, err = _paginate_find(wp)
        if card is not None:
            return card, ""
        if err:
            return None, err

    return None, (
        f"未在卖家商品列表中找到 nmID={target}（已尝试 textSearch 与 withPhoto=1/0 分页，"
        f"每类最多 {max_pages} 页）"
    )


def content_cards_edit_title(token: str, nm_id: int, new_title: str, max_pages: int = 20):
    """
    通过 cards/upload 更新已存在商品标题（编辑逻辑）。
    流程：先按 nmID 在卖家商品列表定位卡片，再提交更新 payload。
    """
    if not token:
        return {"success": False, "data": None, "error": "未配置 API Token"}
    title = (new_title or "").strip()
    if not title:
        return {"success": False, "data": None, "error": "标题不能为空"}
    card, err = _find_seller_card_by_nm(token, nm_id, max_pages=max_pages)
    if not card:
        return {"success": False, "data": None, "error": err or "未找到卡片"}
    sid = _extract_subject_id_from_card(card)
    if sid is None:
        return {"success": False, "data": None, "error": "卡片缺少 subjectID，无法编辑"}
    variants = _extract_variants_from_card(card)
    if not variants:
        return {"success": False, "data": None, "error": "卡片缺少 variants，无法编辑"}

    target = int(nm_id)
    touched = False
    for v in variants:
        if not isinstance(v, dict):
            continue
        nid = v.get("nmID") or v.get("nmId")
        try:
            hit = int(nid) == target
        except Exception:
            hit = False
        if hit:
            v["title"] = title
            if "nmID" not in v:
                v["nmID"] = target
            touched = True
    if not touched and isinstance(variants[0], dict):
        variants[0]["title"] = title
        variants[0]["nmID"] = target

    payload = [{"subjectID": sid, "variants": variants}]
    return content_cards_upload(token, payload)


def _match_collect_size_for_wb_size(
    wb_size: dict,
    sizes_list: list,
    row: dict,
    vendor_code: str,
    dimless: bool,
    wps: Any,
) -> dict | None:
    """将 WB 列表卡片中的单条 size 与采集行 sizes_json 中一行对齐（用于更新价）。"""
    if not isinstance(wb_size, dict) or not isinstance(sizes_list, list):
        return None
    if dimless:
        for s in sizes_list:
            if not isinstance(s, dict):
                continue
            pk, _ = wps._resolve_size_row_price_kopecks(s)
            if pk is not None and pk > 0:
                return s
        return None

    w_ch = wb_size.get("chrtID") or wb_size.get("chrtId") or wb_size.get("chrt_id")
    for s in sizes_list:
        if not isinstance(s, dict):
            continue
        c_ch = s.get("chrt_id") or s.get("chrtId") or s.get("chrtID")
        if w_ch is not None and c_ch is not None:
            try:
                if int(w_ch) == int(c_ch):
                    return s
            except (TypeError, ValueError):
                pass

    w_tech = str(wb_size.get("techSize") or wb_size.get("wbSize") or "").strip()
    if w_tech:
        for s in sizes_list:
            if not isinstance(s, dict):
                continue
            tech = wps._size_row_tech_for_upload(s, row, vendor_code)
            if tech and str(tech).strip()[:100] == w_tech[:100]:
                return s

    w_skus = wb_size.get("skus")
    if isinstance(w_skus, list) and w_skus:
        wset = {str(x).strip() for x in w_skus if x is not None and str(x).strip()}
        if wset:
            for s in sizes_list:
                if not isinstance(s, dict):
                    continue
                skus = s.get("skus")
                if isinstance(skus, list):
                    for x in skus:
                        if str(x).strip() in wset:
                            return s
                for key in ("sku", "barcode", "wbBarcode"):
                    v = s.get(key)
                    if v and str(v).strip() in wset:
                        return s
    return None


def content_cards_update_from_collected_row(
    token: str,
    seller_nm_id: int,
    row: dict,
    vendor_code: str,
    *,
    max_pages: int = 20,
    apply_prices_discount_task: bool = True,
) -> dict[str, Any]:
    """
    已上架商品：按采集行内容更新卖家 nm 对应商品卡。
    仅 POST content/v2/cards/update；请求体须为官方扁平数组 [{ nmID, vendorCode, sizes, ... }]，
    勿使用 cards/upload 的 { subjectID, variants[] } 形态（会导致 nmID 校验异常）。
    """
    import copy

    import wb_publish_service as wps

    if not token:
        return {"success": False, "error": "未配置 API Token", "cards_upload": None}
    try:
        snm = int(seller_nm_id)
    except (TypeError, ValueError):
        return {"success": False, "error": "seller_nm_id 无效", "cards_upload": None}
    if snm <= 0:
        return {"success": False, "error": "seller_nm_id 须为正整数", "cards_upload": None}

    vc_param = (vendor_code or "").strip()

    card, err = _find_seller_card_by_nm(token, snm, max_pages=max_pages)
    if not card:
        return {"success": False, "error": err or "未找到卖家商品卡", "cards_upload": None}

    sid = _extract_subject_id_from_card(card)
    if sid is None:
        return {"success": False, "error": "卡片缺少 subjectID", "cards_upload": None}

    variants = copy.deepcopy(_extract_variants_from_card(card))
    if not variants:
        return {"success": False, "error": "卡片缺少 variants", "cards_upload": None}

    target_v: dict | None = None
    for v in variants:
        if not isinstance(v, dict):
            continue
        nid = v.get("nmID") or v.get("nmId")
        try:
            if int(nid) == snm:
                target_v = v
                break
        except (TypeError, ValueError):
            continue
    if target_v is None and isinstance(variants[0], dict):
        target_v = variants[0]

    if not isinstance(target_v, dict):
        return {"success": False, "error": "无法定位要更新的 variant", "cards_upload": None}

    wb_vc = str(target_v.get("vendorCode") or "").strip()
    vc = vc_param if vc_param else wb_vc
    if not vc:
        return {"success": False, "error": "缺少卖家货号 vendor_code", "cards_upload": None}

    title = (row.get("title") or "").strip()
    if title:
        target_v["title"] = title[:600]
    desc = (row.get("description") or "").strip()
    if desc:
        target_v["description"] = desc[:15000]
    # 品牌与本地一致：含空字符串（批量清空品牌时需同步到 WB）
    bs = str(row.get("brand") or "").strip()
    target_v["brand"] = bs[:200]
    target_v["vendorCode"] = vc[:255]  # 本地有值用本地（用户修改）；否则保持 WB 卡上原 vendorCode

    char_entries, missing_charc = wps.build_characteristics_for_upload(row)
    if missing_charc:
        preview = "、".join(missing_charc[:12])
        if len(missing_charc) > 12:
            preview += "…"
        return {
            "success": False,
            "error": f"类目必填特征未填齐：{preview}",
            "cards_upload": None,
        }
    if char_entries:
        target_v["characteristics"] = char_entries

    dims = wps._dimensions_for_wb_upload(row)
    if dims:
        target_v["dimensions"] = dims

    try:
        sid_int = int(sid)
    except (TypeError, ValueError):
        sid_int = 0
    dimless = wps._row_is_dimensionless_publish(row, sid_int) if sid_int > 0 else False
    wb_sizes = target_v.get("sizes")
    if isinstance(wb_sizes, list) and wb_sizes:
        sizes_list = row.get("sizes_json") if isinstance(row.get("sizes_json"), list) else []
        for ws in wb_sizes:
            if not isinstance(ws, dict):
                continue
            cs = _match_collect_size_for_wb_size(ws, sizes_list, row, vc, dimless, wps)
            if not cs:
                continue
            price, _ = wps._resolve_size_row_price_kopecks_for_cards_upload(cs)
            if price is not None and price > 0:
                ws["price"] = int(price)

    _sanitize_nm_ids_for_cards_update(variants, target_v, snm)

    update_body = _body_for_content_cards_v2_update(target_v, snm, vc)
    payload = [update_body]
    imt_for_log = _imt_id_from_seller_card(card)

    up = _content_cards_post(token, payload, CARDS_UPDATE_URL)
    cards_endpoint = "content/v2/cards/update"

    out: dict[str, Any] = {
        "success": bool(up.get("success")),
        "cards_upload": up,
        "error": None,
        "prices_discount_ok": None,
        "prices_discount_log": None,
    }
    if not up.get("success"):
        out["success"] = False
        out["error"] = up.get("error") or "content/v2/cards/update 请求失败"
        return out

    body = up.get("data")
    bad, msg = wps._cards_upload_body_has_error(body)
    if bad:
        out["success"] = False
        out["error"] = msg or "content/v2/cards/update 返回错误"
        return out

    notices, notices_blocking = wps._cards_upload_business_notices(body)
    if notices_blocking:
        joined = " | ".join(notices)[:2000]
        out["success"] = False
        out["error"] = f"content/v2/cards/update 业务校验: {joined}"
        return out

    body_snip = ""
    try:
        body_snip = json.dumps(body, ensure_ascii=False, default=str)[:2500]
    except Exception:
        body_snip = str(body)[:2500]
    title_applied = str(target_v.get("title") or "")
    dims_line = ""
    if dims:
        try:
            dims_line = json.dumps(dims, ensure_ascii=False, default=str)[:500]
        except Exception:
            dims_line = str(dims)[:500]
    detail: dict[str, Any] = {
        "seller_nm_id": snm,
        "collect_nm_id": row.get("nm_id"),
        "subject_id": int(sid),
        "imt_id_from_card": imt_for_log,
        "cards_endpoint": cards_endpoint,
        "title_submitted_preview": title_applied[:200],
        "title_submitted_len": len(title_applied),
        "vendor_code_used_preview": str(vc)[:80],
        "dimensions_submitted": dims_line or None,
        "update_cards_in_payload": len(payload),
        "cards_upload_http_status": up.get("http_status"),
        "wb_response_snippet": body_snip,
    }
    if notices:
        detail["wb_notices"] = notices
        detail["wb_notices_blocking"] = notices_blocking
    out["detail"] = detail
    try:
        print(
            "[wbweb][content-cards-update] "
            + json.dumps(
                {
                    "seller_nm_id": snm,
                    "collect_nm_id": row.get("nm_id"),
                    "cards_endpoint": cards_endpoint,
                    "imtID": imt_for_log,
                    "dimensions": dims_line[:200] if dims_line else None,
                    "title_preview": title_applied[:120],
                    "title_len": len(title_applied),
                    "http_status": up.get("http_status"),
                    "wb_top_error": isinstance(body, dict) and body.get("error") is True,
                    "notices": notices,
                    "wb_body_snippet": body_snip[:1200],
                },
                ensure_ascii=False,
                default=str,
            ),
            flush=True,
        )
    except Exception as e:
        print(f"[wbweb][content-cards-update] log_failed: {e}", flush=True)

    if apply_prices_discount_task:
        pd_ok, pd_log = wps._publish_prices_discount_task(token, row, snm, vc)
        out["prices_discount_ok"] = pd_ok
        out["prices_discount_log"] = pd_log
    return out


def content_cards_update_seller_brand_only(
    token: str, seller_nm_id: int, brand: str, *, max_pages: int = 20
) -> dict[str, Any]:
    """
    已上架卖家卡：仅修改 content/v2/cards/update 请求体中的 brand（可传空串清空）。
    从卖家列表定位卡片后拷贝 variant，不改特征/尺寸/媒体。
    """
    import copy

    import wb_publish_service as wps

    if not token:
        return {"success": False, "error": "未配置 API Token"}
    try:
        snm = int(seller_nm_id)
    except (TypeError, ValueError):
        return {"success": False, "error": "seller_nm_id 无效"}
    if snm <= 0:
        return {"success": False, "error": "seller_nm_id 须为正整数"}

    bs = str(brand or "").strip()[:200]

    card, err = _find_seller_card_by_nm(token, snm, max_pages=max_pages)
    if not card:
        return {"success": False, "error": err or "未找到卖家商品卡"}

    sid = _extract_subject_id_from_card(card)
    if sid is None:
        return {"success": False, "error": "卡片缺少 subjectID"}

    variants = copy.deepcopy(_extract_variants_from_card(card))
    if not variants:
        return {"success": False, "error": "卡片缺少 variants"}

    target_v: dict | None = None
    for v in variants:
        if not isinstance(v, dict):
            continue
        nid = v.get("nmID") or v.get("nmId")
        try:
            if int(nid) == snm:
                target_v = v
                break
        except (TypeError, ValueError):
            continue
    if target_v is None and isinstance(variants[0], dict):
        target_v = variants[0]

    if not isinstance(target_v, dict):
        return {"success": False, "error": "无法定位要更新的 variant"}

    wb_vc = str(target_v.get("vendorCode") or "").strip()
    if not wb_vc:
        return {"success": False, "error": "卡片缺少 vendorCode"}

    target_v["brand"] = bs
    _sanitize_nm_ids_for_cards_update(variants, target_v, snm)
    update_body = _body_for_content_cards_v2_update(target_v, snm, wb_vc)
    payload = [update_body]
    up = _content_cards_post(token, payload, CARDS_UPDATE_URL)

    out: dict[str, Any] = {"success": bool(up.get("success")), "error": None}
    if not up.get("success"):
        out["success"] = False
        out["error"] = up.get("error") or "content/v2/cards/update 请求失败"
        return out

    body = up.get("data")
    bad, msg = wps._cards_upload_body_has_error(body)
    if bad:
        out["success"] = False
        out["error"] = msg or "content/v2/cards/update 返回错误"
        return out

    notices, notices_blocking = wps._cards_upload_business_notices(body)
    if notices_blocking:
        joined = " | ".join(notices)[:2000]
        out["success"] = False
        out["error"] = f"content/v2/cards/update 业务校验: {joined}"
        return out

    return out


def _normalize_object_all_body(out) -> list:
    """将 object/all 响应统一为 list[dict]。"""
    if isinstance(out, list):
        return [x for x in out if isinstance(x, dict)]
    if isinstance(out, dict):
        for k in ("data", "result", "items"):
            v = out.get(k)
            if isinstance(v, list):
                return [x for x in v if isinstance(x, dict)]
    return []


def content_object_all(
    token: str,
    parent_id: int | None = None,
    limit: int = 1000,
    offset: int = 0,
):
    """
    WB Content API: GET /content/v2/object/all
    parent_id 为 None 时不传 parentID（根级）；否则传 parentID 拉子类目。
    返回: { "success": bool, "data": list[dict], "error": str }
    """
    if not token:
        return {"success": False, "data": [], "error": "未配置 API Token"}
    try:
        lim = max(1, min(1000, int(limit)))
        off = max(0, int(offset))
    except (TypeError, ValueError):
        lim, off = 1000, 0
    q = [f"limit={lim}", f"offset={off}"]
    if parent_id is not None:
        try:
            q.append(f"parentID={int(parent_id)}")
        except (TypeError, ValueError):
            pass
    loc = get_content_api_locale()
    if loc:
        q.append(f"locale={urllib.parse.quote(loc, safe='')}")
    url = OBJECT_ALL_URL + "?" + "&".join(q)
    try:
        raw = _content_api_get_bytes(url, token, 45).decode("utf-8")
        out = json.loads(raw) if raw.strip() else {}
        items = _normalize_object_all_body(out)
        return {"success": True, "data": items, "error": ""}
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")[:500]
        return {"success": False, "data": [], "error": f"HTTP {e.code}: {err}"}
    except Exception as e:
        return {"success": False, "data": [], "error": str(e)}


def _object_item_subject_id(item: dict):
    for k in ("subjectID", "subjectId", "id"):
        v = item.get(k)
        if v is not None:
            try:
                return int(v)
            except (TypeError, ValueError):
                continue
    return None


def _object_item_subject_name(item: dict) -> str:
    for k in ("subjectName", "name", "title"):
        v = item.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _object_item_parent_id(item: dict):
    """
    尝试从 object/all 单条响应中解析父类目 id（字段名以官方/历史版本为准，多键兼容）。
    若无或 0 则返回 None。
    """
    if not isinstance(item, dict):
        return None
    for k in (
        "subjectParentId",
        "subjectParentID",
        "SubjectParentId",
        "parentID",
        "parentId",
        "ParentID",
        "objectParentID",
        "objectParentId",
        "parentSubjectID",
        "parentSubjectId",
        "subjectParent",
    ):
        v = item.get(k)
        if v is None or v is False:
            continue
        if isinstance(v, dict):
            for kk in ("subjectID", "subjectId", "id"):
                vv = v.get(kk)
                if vv is not None:
                    v = vv
                    break
            else:
                continue
        try:
            n = int(v)
        except (TypeError, ValueError):
            continue
        if n > 0:
            return n
    return None


def _object_item_parent_name(item: dict) -> str:
    """object/all 单条中的父类目展示名（多为俄语 parentName）。"""
    if not isinstance(item, dict):
        return ""
    for k in (
        "parentName",
        "parentSubjectName",
        "ParentName",
        "parentTitle",
        "parent_name",
    ):
        v = item.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
        if isinstance(v, dict):
            for kk in ("subjectName", "name", "title"):
                vv = v.get(kk)
                if isinstance(vv, str) and vv.strip():
                    return vv.strip()
    return ""


def find_subject_name_in_object_list(items: list, subject_id: int) -> str | None:
    try:
        sid = int(subject_id)
    except (TypeError, ValueError):
        return None
    for it in items:
        if not isinstance(it, dict):
            continue
        if _object_item_subject_id(it) == sid:
            n = _object_item_subject_name(it)
            return n or None
    return None


def resolve_subject_api_name(token: str, subject_id: int | None, parent_id: int | None) -> str | None:
    """
    用 object/all 解析 subjectId 对应的官方类目名称（多为俄语）。
    先查 parentID=subject_parent_id 下列表，再查根级列表。
    """
    if not token or subject_id is None:
        return None
    try:
        sid = int(subject_id)
    except (TypeError, ValueError):
        return None
    if parent_id is not None:
        try:
            pid = int(parent_id)
        except (TypeError, ValueError):
            pid = None
        if pid is not None:
            r = content_object_all(token, parent_id=pid)
            if r.get("success"):
                name = find_subject_name_in_object_list(r.get("data") or [], sid)
                if name:
                    return name
    r0 = content_object_all(token, parent_id=None)
    if r0.get("success"):
        name = find_subject_name_in_object_list(r0.get("data") or [], sid)
        if name:
            return name
    return None


def get_subject_charcs(token: str, subject_id: int, locale: str | None = None):
    """
    获取某 subjectId 下创建/更新卡片时需填的特征定义（含必填标记）。
    WB Content API: GET /content/v2/object/charcs/{subjectId}
    locale: 为 None 时使用 get_content_api_locale()（默认 zh）；与 WB 文档一致时可得到中文属性名/字典项展示。
    返回: { "success": bool, "data": list|dict|None, "error": str }
    data 一般为特征列表，每项含 charcID、name、required 等（以实际响应为准）。
    """
    if not token:
        return {"success": False, "data": None, "error": "未配置 API Token"}
    try:
        sid = int(subject_id)
    except (TypeError, ValueError):
        return {"success": False, "data": None, "error": "subjectId 无效"}
    loc = locale if locale is not None else get_content_api_locale()
    url = _url_with_locale(f"{OBJECT_CHARCS_URL}/{sid}", loc)
    try:
        raw = _content_api_get_bytes(url, token, 30).decode("utf-8")
        out = json.loads(raw) if raw.strip() else {}
        if isinstance(out, list):
            return {"success": True, "data": out, "error": ""}
        if isinstance(out, dict):
            data = out.get("data")
            if data is None and "characteristics" in out:
                data = out.get("characteristics")
            if data is None:
                data = out
            return {"success": True, "data": data, "error": ""}
        return {"success": True, "data": out, "error": ""}
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")[:500]
        return {"success": False, "data": None, "error": f"HTTP {e.code}: {err}"}
    except Exception as e:
        msg = str(e)
        if "SSL" in msg or "CERTIFICATE" in msg.upper() or "TLS" in msg.upper():
            msg += "（可尝试: pip install certifi；或临时 WB_INSECURE_SSL=1）"
        return {"success": False, "data": None, "error": msg}


def content_api_brands_list(
    token: str,
    subject_id: int,
    *,
    next_cursor: int | None = None,
    timeout: float = 60,
) -> dict[str, Any]:
    """
    按类目拉取 WB 可选品牌列表。
    WB Content API: GET /api/content/v1/brands?subjectId=&next=
    文档: https://dev.wildberries.ru/en/docs/openapi/work-with-products
    返回: { success, brands: [{id, name}], next, total, error }
    """
    if not token:
        return {"success": False, "brands": [], "next": None, "total": None, "error": "未配置 API Token"}
    try:
        sid = int(subject_id)
    except (TypeError, ValueError):
        return {"success": False, "brands": [], "next": None, "total": None, "error": "subjectId 无效"}
    if sid <= 0:
        return {"success": False, "brands": [], "next": None, "total": None, "error": "subjectId 须为正整数"}
    q: list[tuple[str, str]] = [("subjectId", str(sid))]
    if next_cursor is not None:
        try:
            nxt = int(next_cursor)
            if nxt > 0:
                q.append(("next", str(nxt)))
        except (TypeError, ValueError):
            pass
    url = f"{CONTENT_API_BASE}/api/content/v1/brands?{urllib.parse.urlencode(q)}"
    try:
        raw = _content_api_get_bytes(url, token, timeout).decode("utf-8")
        out = json.loads(raw) if raw.strip() else {}
        if not isinstance(out, dict):
            return {"success": False, "brands": [], "next": None, "total": None, "error": "响应格式异常"}
        brands_raw = out.get("brands")
        if not isinstance(brands_raw, list):
            brands_raw = []
        brands_out: list[dict[str, Any]] = []
        for b in brands_raw:
            if not isinstance(b, dict):
                continue
            name = b.get("name")
            ns = str(name).strip() if name is not None else ""
            if not ns:
                continue
            bid = b.get("id")
            brands_out.append({"id": bid, "name": ns[:500]})
        err_txt = ""
        if out.get("error") is True or str(out.get("errorText") or "").strip():
            err_txt = str(out.get("errorText") or "WB 返回 error").strip()
        nxt_out = out.get("next")
        tot_out = out.get("total")
        if err_txt and not brands_out:
            return {"success": False, "brands": [], "next": None, "total": tot_out, "error": err_txt}
        return {
            "success": True,
            "brands": brands_out,
            "next": nxt_out,
            "total": tot_out,
            "error": err_txt or "",
        }
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")[:800]
        return {"success": False, "brands": [], "next": None, "total": None, "error": f"HTTP {e.code}: {err}"}
    except Exception as e:
        msg = str(e)
        if "SSL" in msg or "CERTIFICATE" in msg.upper() or "TLS" in msg.upper():
            msg += "（可尝试: pip install certifi；或临时 WB_INSECURE_SSL=1）"
        return {"success": False, "brands": [], "next": None, "total": None, "error": msg}


def _normalize_content_directory_items(raw) -> list[dict]:
    """将 directory 接口响应统一为 [{ \"value\": str, \"label\": str }, ...]。"""
    if raw is None:
        return []
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, dict):
        items = raw.get("data")
        if not isinstance(items, list):
            for k in ("colors", "countries", "kinds", "seasons", "vat", "items", "result"):
                v = raw.get(k)
                if isinstance(v, list):
                    items = v
                    break
            else:
                items = []
    else:
        return []
    out: list[dict] = []
    for x in items:
        if isinstance(x, str):
            s = x.strip()
            if s:
                out.append({"value": s, "label": s})
            continue
        if not isinstance(x, dict):
            continue
        val = x.get("id")
        if val is None:
            val = x.get("charcValue") or x.get("value")
        lab = x.get("name") or x.get("title") or x.get("value")
        if val is None and lab is not None:
            val = lab
        if val is None:
            continue
        vs = str(val).strip()
        ls = str(lab).strip() if lab is not None else vs
        if not vs:
            continue
        if not ls:
            ls = vs
        entry: dict = {"value": vs, "label": ls}
        alt: list[str] = []
        for ak in (
            "nameRu",
            "name_ru",
            "nameRU",
            "nameEn",
            "name_en",
            "fullName",
            "full_name",
            "metaName",
            "shortName",
        ):
            tv = x.get(ak)
            if isinstance(tv, str) and (tvs := tv.strip()) and tvs != ls and tvs != vs:
                if tvs not in alt:
                    alt.append(tvs)
        if alt:
            entry["altNames"] = alt[:24]
        out.append(entry)
    return out


def get_content_directory(token: str, kind: str, locale: str | None = None):
    """
    WB Content API: GET /content/v2/directory/{kind}
    kind: colors, countries, kinds, seasons, vat, collections, video（以官方为准）。
    返回: { \"success\": bool, \"items\": [ {value, label}, ... ], \"error\": str }
    """
    if not token:
        return {"success": False, "items": [], "error": "未配置 API Token"}
    k = (kind or "").strip().lower().replace("-", "")
    if k not in _ALLOWED_DIRECTORY_KINDS:
        return {"success": False, "items": [], "error": f"不支持的 directory 类型: {kind!r}"}
    loc = locale if locale is not None else get_content_api_locale()
    url = _url_with_locale(f"{CONTENT_DIRECTORY_BASE}/{k}", loc)
    try:
        raw = _content_api_get_bytes(url, token, 45).decode("utf-8")
        out = json.loads(raw) if raw.strip() else {}
        items = _normalize_content_directory_items(out)
        return {"success": True, "items": items, "error": ""}
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")[:500]
        return {"success": False, "items": [], "error": f"HTTP {e.code}: {err}"}
    except Exception as e:
        msg = str(e)
        if "SSL" in msg or "CERTIFICATE" in msg.upper() or "TLS" in msg.upper():
            msg += "（可尝试: pip install certifi；或临时环境变量 WB_INSECURE_SSL=1 仅本机调试）"
        return {"success": False, "items": [], "error": msg}


def _cards_from_wb_get_cards_list_body(out: Any) -> list:
    """
    解析 POST /content/v2/get/cards/list 的 JSON 正文。
    官方/网关可能返回 cards、data.cards、data 为数组、或按 subject 分组的 {cards:[]} 列表等，需与回收站解析逻辑对齐。
    """
    if not isinstance(out, dict):
        return []
    top = out.get("cards")
    if isinstance(top, list):
        return top
    data = out.get("data")
    if isinstance(data, list):
        if not data:
            return []
        # 列表元素为分组（每项含嵌套 cards[]）时先展开；否则把整个列表当作卡片数组
        acc: list = []
        for x in data:
            if not isinstance(x, dict):
                continue
            inner = x.get("cards")
            if isinstance(inner, list) and inner:
                acc.extend(inner)
        if acc:
            return acc
        return data
    if isinstance(data, dict):
        for key in ("cards", "products", "items", "nomenclatures"):
            arr = data.get(key)
            if isinstance(arr, list):
                return arr
    return []


def _cursor_from_wb_get_cards_list_body(out: Any) -> dict:
    if not isinstance(out, dict):
        return {}
    c = out.get("cursor")
    if isinstance(c, dict):
        return c
    data = out.get("data")
    if isinstance(data, dict):
        c2 = data.get("cursor")
        if isinstance(c2, dict):
            return c2
    return {}


def content_cards_error_list(
    token: str,
    limit: int = 100,
    cursor_next: dict | None = None,
    *,
    ascending: bool = True,
    locale: str | None = None,
):
    """
    WB Content API: POST /content/v2/cards/error/list
    官方：创建/编辑若队列处理失败，批次与错误在此；与 cards/upload 返回 data=null 配合排查。
    文档: https://dev.wildberries.ru/en/docs/openapi/work-with-products
    返回: { success, items: list[dict], cursor: dict|None, error, raw }
    """
    if not token:
        return {"success": False, "items": [], "cursor": None, "error": "未配置 API Token", "raw": ""}
    loc = locale if locale is not None else get_content_api_locale()
    url = _url_with_locale(CARDS_ERROR_LIST_URL, loc)
    body_obj: dict = {
        "cursor": cursor_next if cursor_next else {"limit": min(100, max(1, limit))},
        "order": {"ascending": ascending},
    }
    data_bytes = json.dumps(body_obj, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {token}"
    else:
        headers["Authorization"] = f"ApiKey {token}"
    req = urllib.request.Request(url, data=data_bytes, headers=headers, method="POST")
    try:
        with _https_urlopen(req, timeout=45) as resp:
            raw = resp.read().decode("utf-8")
            out = json.loads(raw) if raw.strip() else {}
        items: list = []
        cursor_out: dict | None = None
        if isinstance(out, dict):
            data = out.get("data")
            if isinstance(data, dict):
                arr = data.get("items")
                if isinstance(arr, list):
                    items = [x for x in arr if isinstance(x, dict)]
                c = data.get("cursor")
                if isinstance(c, dict):
                    cursor_out = c
        return {"success": True, "items": items, "cursor": cursor_out, "error": "", "raw": raw}
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode("utf-8", errors="replace")
        except Exception:
            err_body = ""
        return {
            "success": False,
            "items": [],
            "cursor": None,
            "error": f"HTTP {e.code}: {err_body[:800] or str(e)}",
            "raw": err_body,
        }
    except Exception as e:
        return {"success": False, "items": [], "cursor": None, "error": str(e), "raw": ""}


def get_product_list(
    token: str,
    limit: int = 50,
    cursor_next: dict = None,
    *,
    text_search: str | None = None,
    with_photo: int | None = -1,
    sort_ascending: bool = False,
    verbose: bool = True,
):
    """
    获取商品卡片列表。WB Content API v2。
    token: JWT 或 ApiKey
    limit: 每页条数
    cursor_next: 上一页返回的 cursor，用于翻页；首次传 None。
    text_search: 可选，对应 filter.textSearch（多用于条码、数字类 nm/文章等；一般**不能**按 seller vendorCode 搜索）。
    sort_ascending: 对应 settings.sort.ascending；导出增量时可 true（见官方文档）。
    verbose: 为 False 时不打印逐页调试日志（供脚本批量翻页）。
    返回: {
      "success": bool,
      "data": [ { nmID, vendorCode, title, brand, updatedAt, ... }, ... ],
      "cursor": {},
      "error": str,
      "raw": str,  # 官方 JSON 原文（成功/失败均有，供发布排查）
      "http_status": int | None,
    }

    官方注明：POST /content/v2/get/cards/list 可能需要 **Promotion** 类别密钥；仅 Content 时常见 403 或无权限。
    """
    if not token:
        return {
            "success": False,
            "data": [],
            "cursor": {},
            "error": "未配置 API Token",
            "raw": "",
            "http_status": None,
        }
    flt: dict = {}
    if with_photo is not None:
        flt["withPhoto"] = with_photo
    if text_search is not None and str(text_search).strip():
        flt["textSearch"] = str(text_search).strip()
    body = {
        "settings": {
            "cursor": cursor_next if cursor_next else {"limit": limit},
            "filter": flt,
            "sort": {"ascending": bool(sort_ascending)},
        }
    }
    data_bytes = json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {token}"
    else:
        headers["Authorization"] = f"ApiKey {token}"
    req = urllib.request.Request(CARDS_LIST_URL, data=data_bytes, headers=headers, method="POST")
    try:
        if verbose:
            print(f"[WB API] 请求商品列表 cursor_next={cursor_next}", flush=True)
        with _https_urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            status = getattr(resp, "status", None) or resp.getcode()
            out = json.loads(raw)
            cards = _cards_from_wb_get_cards_list_body(out)
            cursor = _cursor_from_wb_get_cards_list_body(out)
            if verbose:
                print(f"[WB API] 本页返回 cards 数量={len(cards)}, cursor={cursor}", flush=True)
            elif not cards and isinstance(out, dict) and os.environ.get("WB_DEBUG_CARDS_LIST", "").strip() in (
                "1",
                "true",
                "yes",
            ):
                dk = list(out.keys())[:20]
                d = out.get("data")
                dt = type(d).__name__
                print(
                    f"[WB API] cards/list 解析后 0 条，响应顶层 keys={dk} data 类型={dt}",
                    flush=True,
                )
            return {
                "success": True,
                "data": cards,
                "cursor": cursor,
                "error": "",
                "raw": raw,
                "http_status": status,
            }
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode("utf-8")
        except Exception:
            err_body = ""
        print(f"[WB API] HTTP 错误 {e.code}: {err_body[:200] if err_body else str(e)}", flush=True)
        hint = ""
        if e.code in (401, 403):
            hint = (
                " 提示：官方文档称 get/cards/list 可能需要 **Promotion** 类别 API 密钥；"
                "若当前 Token 仅有 Content，会 403/拒绝，导致无法从列表解析 nmID。"
            )
        return {
            "success": False,
            "data": [],
            "cursor": {},
            "error": f"HTTP {e.code}: {err_body or str(e)}{hint}",
            "raw": err_body,
            "http_status": e.code,
        }
    except urllib.error.URLError as e:
        return {
            "success": False,
            "data": [],
            "cursor": {},
            "error": f"网络错误: {e.reason}",
            "raw": "",
            "http_status": None,
        }
    except Exception as e:
        return {
            "success": False,
            "data": [],
            "cursor": {},
            "error": str(e),
            "raw": "",
            "http_status": None,
        }


def _content_api_headers(token: str) -> dict:
    h = {"Content-Type": "application/json"}
    if token.startswith("eyJ"):
        h["Authorization"] = f"Bearer {token}"
    else:
        h["Authorization"] = f"ApiKey {token}"
    return h


def content_api_tags_list(token: str) -> dict:
    """
    GET /content/v2/tags — 卖家标签列表。
    返回 { success, tags: [ {id,name,color}, ... ], error, raw, http_status }
    """
    if not token:
        return {"success": False, "tags": [], "error": "未配置 API Token", "raw": "", "http_status": None}
    req = urllib.request.Request(TAGS_LIST_URL, headers=_content_api_headers(token), method="GET")
    try:
        with _https_urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            status = getattr(resp, "status", None) or resp.getcode()
            try:
                out = json.loads(raw)
            except json.JSONDecodeError:
                return {
                    "success": False,
                    "tags": [],
                    "error": "WB 响应非 JSON",
                    "raw": raw[:800],
                    "http_status": status,
                }
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode("utf-8")
        except Exception:
            err_body = ""
        return {
            "success": False,
            "tags": [],
            "error": f"HTTP {e.code}: {err_body[:600] or str(e)}",
            "raw": err_body,
            "http_status": e.code,
        }
    except Exception as e:
        return {"success": False, "tags": [], "error": str(e), "raw": "", "http_status": None}

    tags: list[dict] = []
    data = out.get("data") if isinstance(out, dict) else None
    if isinstance(data, list):
        for t in data:
            if not isinstance(t, dict):
                continue
            tid = t.get("id")
            try:
                tid_i = int(tid)
            except (TypeError, ValueError):
                continue
            if tid_i < 1:
                continue
            tags.append(
                {
                    "id": tid_i,
                    "name": str(t.get("name") or "").strip()[:128],
                    "color": str(t.get("color") or "").strip()[:32],
                }
            )
    err = bool(out.get("error")) if isinstance(out, dict) else False
    if err and not tags:
        return {
            "success": False,
            "tags": [],
            "error": str(out.get("errorText") or out.get("error") or "WB 返回错误"),
            "raw": raw,
            "http_status": status,
        }
    return {"success": True, "tags": tags, "error": "", "raw": raw, "http_status": status}


def content_api_tag_create(token: str, name: str, color: str | None = None) -> dict:
    """
    POST /content/v2/tag — 创建标签（单店最多 15 个；名称最长 15 字符，以官方为准）。
    返回 { success, error, raw, http_status, tag_id? }
    """
    if not token:
        return {"success": False, "error": "未配置 API Token", "raw": "", "http_status": None, "tag_id": None}
    nm = (name or "").strip()
    if not nm:
        return {"success": False, "error": "标签名称不能为空", "raw": "", "http_status": None, "tag_id": None}
    col = (color or "").strip() or "D1CFD7"
    # 官方：标签名最多 15 字符
    body_d = {"name": nm[:15], "color": col[:32]}
    data_bytes = json.dumps(body_d).encode("utf-8")
    req = urllib.request.Request(TAG_CREATE_URL, data=data_bytes, headers=_content_api_headers(token), method="POST")
    try:
        with _https_urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            status = getattr(resp, "status", None) or resp.getcode()
            try:
                out = json.loads(raw)
            except json.JSONDecodeError:
                return {
                    "success": False,
                    "error": "WB 响应非 JSON",
                    "raw": raw[:800],
                    "http_status": status,
                    "tag_id": None,
                }
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode("utf-8")
        except Exception:
            err_body = ""
        return {
            "success": False,
            "error": f"HTTP {e.code}: {err_body[:600] or str(e)}",
            "raw": err_body,
            "http_status": e.code,
            "tag_id": None,
        }
    except Exception as e:
        return {"success": False, "error": str(e), "raw": "", "http_status": None, "tag_id": None}

    tag_id = None
    if isinstance(out, dict):
        if out.get("error"):
            return {
                "success": False,
                "error": str(out.get("errorText") or out.get("error") or "创建失败"),
                "raw": raw,
                "http_status": status,
                "tag_id": None,
            }
        data = out.get("data")
        if isinstance(data, dict):
            tid = data.get("id")
            try:
                tag_id = int(tid) if tid is not None else None
            except (TypeError, ValueError):
                tag_id = None
        elif isinstance(data, int):
            tag_id = data
    if tag_id is None:
        again = content_api_tags_list(token)
        if again.get("success"):
            want = nm.strip()
            for t in again.get("tags") or []:
                if str(t.get("name") or "").strip() == want:
                    try:
                        tag_id = int(t.get("id"))
                    except (TypeError, ValueError):
                        tag_id = None
                    break
    return {"success": True, "error": "", "raw": raw, "http_status": status, "tag_id": tag_id}


def content_api_tag_update(token: str, tag_id: int, name: str, color: str) -> dict:
    """
    PATCH /content/v2/tag/{id} — 重命名/改色（与创建字段一致，以官方文档为准）。
    返回 { success, error, raw, http_status }
    """
    if not token:
        return {"success": False, "error": "未配置 API Token", "raw": "", "http_status": None}
    try:
        tid = int(tag_id)
    except (TypeError, ValueError):
        return {"success": False, "error": "tag_id 无效", "raw": "", "http_status": None}
    if tid < 1:
        return {"success": False, "error": "tag_id 无效", "raw": "", "http_status": None}
    nm = (name or "").strip()
    if not nm:
        return {"success": False, "error": "标签名称不能为空", "raw": "", "http_status": None}
    col = (color or "").strip() or "D1CFD7"
    body_d = {"name": nm[:15], "color": col[:32]}
    data_bytes = json.dumps(body_d).encode("utf-8")
    url = f"{CONTENT_API_BASE}/content/v2/tag/{tid}"
    req = urllib.request.Request(url, data=data_bytes, headers=_content_api_headers(token), method="PATCH")
    try:
        with _https_urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            status = getattr(resp, "status", None) or resp.getcode()
            try:
                out = json.loads(raw) if raw.strip() else {}
            except json.JSONDecodeError:
                return {
                    "success": False,
                    "error": "WB 响应非 JSON",
                    "raw": raw[:800],
                    "http_status": status,
                }
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode("utf-8")
        except Exception:
            err_body = ""
        return {
            "success": False,
            "error": f"HTTP {e.code}: {err_body[:600] or str(e)}",
            "raw": err_body,
            "http_status": e.code,
        }
    except Exception as e:
        return {"success": False, "error": str(e), "raw": "", "http_status": None}

    if isinstance(out, dict) and out.get("error"):
        return {
            "success": False,
            "error": str(out.get("errorText") or out.get("error") or "更新失败"),
            "raw": raw,
            "http_status": status,
        }
    return {"success": True, "error": "", "raw": raw, "http_status": status}


def content_api_tag_delete(token: str, tag_id: int) -> dict:
    """
    DELETE /content/v2/tag/{id} — 删除卖家标签（WB 侧会从商品上解除该标签）。
    返回 { success, error, raw, http_status }
    """
    if not token:
        return {"success": False, "error": "未配置 API Token", "raw": "", "http_status": None}
    try:
        tid = int(tag_id)
    except (TypeError, ValueError):
        return {"success": False, "error": "tag_id 无效", "raw": "", "http_status": None}
    if tid < 1:
        return {"success": False, "error": "tag_id 无效", "raw": "", "http_status": None}
    url = f"{CONTENT_API_BASE}/content/v2/tag/{tid}"
    del_headers = dict(_content_api_headers(token))
    del_headers.pop("Content-Type", None)
    req = urllib.request.Request(url, headers=del_headers, method="DELETE")
    try:
        with _https_urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            status = getattr(resp, "status", None) or resp.getcode()
            try:
                out = json.loads(raw) if raw.strip() else {}
            except json.JSONDecodeError:
                return {
                    "success": False,
                    "error": "WB 响应非 JSON",
                    "raw": raw[:800],
                    "http_status": status,
                }
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode("utf-8")
        except Exception:
            err_body = ""
        return {
            "success": False,
            "error": f"HTTP {e.code}: {err_body[:600] or str(e)}",
            "raw": err_body,
            "http_status": e.code,
        }
    except Exception as e:
        return {"success": False, "error": str(e), "raw": "", "http_status": None}

    if isinstance(out, dict) and out.get("error"):
        return {
            "success": False,
            "error": str(out.get("errorText") or out.get("error") or "删除失败"),
            "raw": raw,
            "http_status": status,
        }
    return {"success": True, "error": "", "raw": raw, "http_status": status}


def content_api_tag_nomenclature_link(token: str, nm_id: int, tags_ids: list[int]) -> dict:
    """
    POST /content/v2/tag/nomenclature/link
    请求体字段名：nmID、tagsIDs（官方示例）。
    tags_ids 须为「该商品应保留的全部标签 id」（含原有 + 新增）。
    """
    if not token:
        return {"success": False, "error": "未配置 API Token", "raw": "", "http_status": None}
    try:
        nmid = int(nm_id)
    except (TypeError, ValueError):
        return {"success": False, "error": "nm_id 无效", "raw": "", "http_status": None}
    if nmid < 1:
        return {"success": False, "error": "nm_id 无效", "raw": "", "http_status": None}
    clean: list[int] = []
    seen: set[int] = set()
    for x in tags_ids or []:
        try:
            xi = int(x)
        except (TypeError, ValueError):
            continue
        if xi > 0 and xi not in seen:
            seen.add(xi)
            clean.append(xi)
    body_d = {"nmID": nmid, "tagsIDs": clean}
    data_bytes = json.dumps(body_d).encode("utf-8")
    req = urllib.request.Request(
        TAG_NOMENCLATURE_LINK_URL, data=data_bytes, headers=_content_api_headers(token), method="POST"
    )
    try:
        with _https_urlopen(req, timeout=45) as resp:
            raw = resp.read().decode("utf-8")
            status = getattr(resp, "status", None) or resp.getcode()
            try:
                out = json.loads(raw)
            except json.JSONDecodeError:
                return {
                    "success": False,
                    "error": "WB 响应非 JSON",
                    "raw": raw[:800],
                    "http_status": status,
                }
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode("utf-8")
        except Exception:
            err_body = ""
        return {
            "success": False,
            "error": f"HTTP {e.code}: {err_body[:600] or str(e)}",
            "raw": err_body,
            "http_status": e.code,
        }
    except Exception as e:
        return {"success": False, "error": str(e), "raw": "", "http_status": None}

    if isinstance(out, dict) and out.get("error"):
        return {
            "success": False,
            "error": str(out.get("errorText") or out.get("error") or "关联失败"),
            "raw": raw,
            "http_status": status,
        }
    return {"success": True, "error": "", "raw": raw, "http_status": status}


def get_cards_trash(token: str, limit: int = 50, cursor_next: dict = None):
    """
    获取回收站商品卡片列表。WB Content API: POST /content/v2/get/cards/trash。
    接口限制：limit 不能过大（100 会报 Limit parameter is too large），默认 50。
    返回: { "success": bool, "data": [ { nmID, vendorCode, title, brand, ... }, ... ], "cursor": {}, "error": str }
    """
    if not token:
        return {"success": False, "data": [], "cursor": {}, "error": "未配置 API Token"}
    body = {
        "settings": {
            "cursor": cursor_next if cursor_next else {"limit": limit},
            "filter": {},
            "sort": {"ascending": False},
        }
    }
    data_bytes = json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {token}"
    else:
        headers["Authorization"] = f"ApiKey {token}"
    req = urllib.request.Request(CARDS_TRASH_URL, data=data_bytes, headers=headers, method="POST")
    try:
        print(f"[WB API] 请求回收站列表 cursor_next={cursor_next}", flush=True)
        with _https_urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            out = json.loads(raw)
            cards = out.get("cards")
            if not isinstance(cards, list) and isinstance(out.get("data"), dict):
                cards = out.get("data", {}).get("cards")
            if not isinstance(cards, list) and isinstance(out.get("data"), list):
                cards = out.get("data")
            cards = cards if isinstance(cards, list) else []
            if cards and isinstance(cards[0], dict):
                print(f"[WB API] 回收站首条卡片 keys: {list(cards[0].keys())}", flush=True)
            cursor = out.get("cursor")
            if not isinstance(cursor, dict) and isinstance(out.get("data"), dict):
                cursor = out.get("data", {}).get("cursor")
            cursor = cursor if isinstance(cursor, dict) else {}
            print(f"[WB API] 回收站本页返回 {len(cards)} 条", flush=True)
            return {"success": True, "data": cards, "cursor": cursor, "error": ""}
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode("utf-8", errors="replace")
        except Exception:
            err_body = ""
        print(f"[WB API] 回收站 HTTP 错误 {e.code}: {err_body[:200]}", flush=True)
        return {"success": False, "data": [], "cursor": {}, "error": f"HTTP {e.code}: {err_body or str(e)}"}
    except urllib.error.URLError as e:
        return {"success": False, "data": [], "cursor": {}, "error": f"网络错误: {e.reason}"}
    except Exception as e:
        return {"success": False, "data": [], "cursor": {}, "error": str(e)}


def get_product_list_all(token: str, limit: int = 50, max_pages: int = 100):
    """
    分页拉取全部商品。WB 文档：当 cursor.total >= limit 时可能还有下一页。
    下一页请求需传 cursor：limit + nmID + updatedAt（取自响应或本页最后一条）。
    返回: { "success": bool, "data": [ 所有卡片 ], "error": str }
    """
    if not token:
        return {"success": False, "data": [], "error": "未配置 API Token"}
    all_cards = []
    cursor_next = None
    page = 0
    print(f"[WB API] get_product_list_all 开始 limit={limit} max_pages={max_pages}", flush=True)
    while page < max_pages:
        result = get_product_list(token, limit=limit, cursor_next=cursor_next)
        if not result.get("success"):
            print(f"[WB API] 请求失败: {result.get('error')}", flush=True)
            return {"success": False, "data": all_cards, "error": result.get("error", "未知错误")}
        chunk = result.get("data") or []
        all_cards.extend(chunk)
        resp_cursor = result.get("cursor") or {}
        print(f"[WB API] 第 {page + 1} 页: 本页 {len(chunk)} 条, 累计 {len(all_cards)} 条, resp_cursor={resp_cursor}", flush=True)
        if not chunk:
            print(f"[WB API] 结束: 本页 0 条，无更多数据", flush=True)
            break
        if not isinstance(resp_cursor, dict):
            print(f"[WB API] 结束: resp_cursor 不是 dict", flush=True)
            break
        nm_id = resp_cursor.get("nmID") or resp_cursor.get("nmId")
        updated_at = resp_cursor.get("updatedAt")
        if nm_id is None and updated_at is None and chunk:
            last = chunk[-1] if isinstance(chunk[-1], dict) else {}
            nm_id = last.get("nmID") or last.get("nmId")
            updated_at = last.get("updatedAt")
            print(f"[WB API] cursor 无 nmID/updatedAt，用本页最后一条: nmID={nm_id} updatedAt={updated_at}", flush=True)
        if nm_id is None and updated_at is None:
            print(f"[WB API] 结束: 无法构造下一页 cursor", flush=True)
            break
        cursor_next = {"limit": limit, "nmID": nm_id, "updatedAt": updated_at}
        page += 1
    print(f"[WB API] get_product_list_all 结束: 共 {len(all_cards)} 条, 请求了 {page + 1} 页", flush=True)
    return {"success": True, "data": all_cards, "error": ""}


def delete_cards_trash(token: str, nm_ids: list):
    """
    将商品卡片移入回收站（软删除）。WB Content API: POST /content/v2/cards/delete/trash。
    nm_ids: nmID 列表（整数或可转整数的字符串）。
    返回: { "success": bool, "deleted": int, "failed": int, "errors": [str] }
    """
    if not token:
        return {"success": False, "deleted": 0, "failed": 0, "errors": ["未配置 API Token"]}
    ids = []
    for x in nm_ids:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    if not ids:
        return {"success": True, "deleted": 0, "failed": 0, "errors": []}
    headers = {"Content-Type": "application/json"}
    if token.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {token}"
    else:
        headers["Authorization"] = f"ApiKey {token}"
    # 接口要求请求体为 nmIds（复数数组），不是 nmID
    body = json.dumps({"nmIds": ids}).encode("utf-8")
    req = urllib.request.Request(CARDS_DELETE_TRASH_URL, data=body, headers=headers, method="POST")
    try:
        with _https_urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if 200 <= resp.status < 300:
                print(f"[WB API] 删除(回收站) nmIds={ids} 成功", flush=True)
                return {"success": True, "deleted": len(ids), "failed": 0, "errors": []}
            errors = [f"HTTP {resp.status}: {raw[:200]}"]
            return {"success": False, "deleted": 0, "failed": len(ids), "errors": errors}
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode("utf-8", errors="replace")
        except Exception:
            err_body = ""
        print(f"[WB API] 删除 nmIds 失败: {e.code} {err_body[:300]}", flush=True)
        errors = []
        try:
            err_json = json.loads(err_body)
            add = err_json.get("additionalErrors")
            if isinstance(add, dict):
                for nm, msg in add.items():
                    errors.append(f"{nm}: {msg}")
            if not errors:
                errors.append(err_json.get("errorText") or err_body[:150])
        except Exception:
            errors = [f"HTTP {e.code}: {err_body[:150]}"]
        return {"success": False, "deleted": 0, "failed": len(ids), "errors": errors}
    except Exception as e:
        return {"success": False, "deleted": 0, "failed": len(ids), "errors": [str(e)]}


def get_sales_funnel_analytics(
    token: str,
    selected_start: str,
    selected_end: str,
    past_start: str = None,
    past_end: str = None,
    nm_ids: list = None,
    brand_names: list = None,
    subject_ids: list = None,
    tag_ids: list = None,
    skip_deleted_nm: bool = False,
    order_by_field: str = None,
    order_by_mode: str = "desc",
    limit: int = 100,
    offset: int = 0,
):
    """
    销售漏斗-按商品（完整版）：支持 API 全部筛选与分页，返回原始 data.products。
    用于「数据分析」页。
    selected_start/end: 必填，YYYY-MM-DD。
    past_start/end: 可选，对比区间。
    nm_ids, brand_names, subject_ids, tag_ids: 可选列表，空则不过滤。
    order_by_field: 如 openCard, openCount, cartCount, orderCount, buyoutCount 等；空则不传 orderBy。
    order_by_mode: asc / desc。
    返回: { "success": bool, "data": { "products": [...], "currency": "RUB" }, "error": str }
    """
    if not token:
        return {"success": False, "data": {}, "error": "未配置 API Token"}
    try:
        datetime.strptime(str(selected_start), "%Y-%m-%d")
        datetime.strptime(str(selected_end), "%Y-%m-%d")
    except Exception:
        return {
            "success": False,
            "data": {"products": [], "currency": "RUB"},
            "error": "selected_start / selected_end 格式必须是 YYYY-MM-DD",
        }
    if (past_start and not past_end) or (past_end and not past_start):
        return {
            "success": False,
            "data": {"products": [], "currency": "RUB"},
            "error": "past_start / past_end 需要同时提供",
        }
    if past_start and past_end:
        try:
            datetime.strptime(str(past_start), "%Y-%m-%d")
            datetime.strptime(str(past_end), "%Y-%m-%d")
        except Exception:
            return {
                "success": False,
                "data": {"products": [], "currency": "RUB"},
                "error": "past_start / past_end 格式必须是 YYYY-MM-DD",
            }
    mode = str(order_by_mode or "desc").strip().lower()
    if mode not in ("asc", "desc"):
        mode = "desc"
    body = {
        "selectedPeriod": {"start": selected_start, "end": selected_end},
        "nmIds": nm_ids or [],
        "brandNames": brand_names or [],
        "subjectIds": subject_ids or [],
        "tagIds": tag_ids or [],
        "skipDeletedNm": skip_deleted_nm,
        "limit": min(1000, max(1, limit)),
        "offset": max(0, offset),
    }
    if past_start and past_end:
        body["pastPeriod"] = {"start": past_start, "end": past_end}
    if order_by_field:
        body["orderBy"] = {"field": order_by_field, "mode": mode}
    # 统一为 API 要求的类型
    if body["nmIds"] and isinstance(body["nmIds"][0], str):
        try:
            body["nmIds"] = [int(x) for x in body["nmIds"] if str(x).strip() != ""]
        except (TypeError, ValueError):
            body["nmIds"] = []
    if body["subjectIds"] and not isinstance(body["subjectIds"][0], int):
        try:
            body["subjectIds"] = [int(x) for x in body["subjectIds"] if x is not None and str(x).strip() != ""]
        except (TypeError, ValueError):
            body["subjectIds"] = []
    if body["tagIds"] and not isinstance(body["tagIds"][0], int):
        try:
            body["tagIds"] = [int(x) for x in body["tagIds"] if x is not None and str(x).strip() != ""]
        except (TypeError, ValueError):
            body["tagIds"] = []
    data_bytes = json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {token}"
    else:
        headers["Authorization"] = f"ApiKey {token}"
    req = urllib.request.Request(SALES_FUNNEL_PRODUCTS_URL, data=data_bytes, headers=headers, method="POST")
    try:
        msg = (
            f"[WB API] 销售漏斗-数据分析 请求 selectedPeriod={selected_start}~{selected_end} "
            f"limit={body['limit']} offset={body['offset']}"
        )
        if "pastPeriod" in body:
            msg += f" pastPeriod={past_start}~{past_end}"
        print(msg, flush=True)
        with _https_urlopen(req, timeout=90) as resp:
            raw = resp.read().decode("utf-8")
            out = json.loads(raw)
            data = out.get("data") if isinstance(out.get("data"), dict) else {}
            if not data:
                data = {"products": [], "currency": "RUB"}
            products = data.get("products")
            if not isinstance(products, list):
                data["products"] = []
            currency = data.get("currency")
            if not currency:
                data["currency"] = "RUB"
            print(f"[WB API] 销售漏斗-数据分析 返回 {len(data.get('products') or [])} 条", flush=True)
            return {"success": True, "data": data, "error": ""}
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode("utf-8")
        except Exception:
            err_body = ""
        print(f"[WB API] 销售漏斗-数据分析 HTTP {e.code}: {err_body[:300]}", flush=True)
        return {"success": False, "data": {"products": [], "currency": "RUB"}, "error": f"HTTP {e.code}: {err_body or str(e)}"}
    except urllib.error.URLError as e:
        return {"success": False, "data": {"products": [], "currency": "RUB"}, "error": f"网络错误: {e.reason}"}
    except Exception as e:
        return {"success": False, "data": {"products": [], "currency": "RUB"}, "error": str(e)}


# ---------- Statistics API：订单/销售/库存（看板用） ----------

def _statistics_headers(token: str) -> dict | None:
    if not token:
        return None
    h = {"Content-Type": "application/json"}
    if token.startswith("eyJ"):
        h["Authorization"] = f"Bearer {token}"
    else:
        h["Authorization"] = f"ApiKey {token}"
    return h


def _statistics_fetch(url: str, token: str, date_from: str, flag: int = 0, timeout: float = 90.0) -> dict:
    """
    通用 Statistics-API GET：
      dateFrom：RFC3339，例如 2024-01-01T00:00:00 或 2024-01-01
      flag=0（默认）返回全量（含 lastChangeDate > dateFrom 的增量）；flag=1 仅返回 dateFrom 当天。
    返回 { success, data: list, error, http_status }
    """
    if not token:
        return {"success": False, "data": [], "error": "未配置 API Token", "http_status": None}
    df = (date_from or "").strip()
    if not df:
        return {"success": False, "data": [], "error": "dateFrom 必填", "http_status": None}
    qs = urllib.parse.urlencode({"dateFrom": df, "flag": int(flag) if flag in (0, 1) else 0})
    full = url + "?" + qs
    headers = _statistics_headers(token) or {}
    req = urllib.request.Request(full, headers=headers, method="GET")
    try:
        with _wb_urlopen_gated(req, timeout=timeout, token=token) as resp:
            raw = resp.read().decode("utf-8")
            data = json.loads(raw) if raw.strip() else []
            if not isinstance(data, list):
                data = []
            return {"success": True, "data": data, "error": "", "http_status": resp.status}
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode("utf-8")
        except Exception:
            err_body = ""
        # WB 限流 429：返回明确提示供前端降级显示
        if e.code == 429:
            return {
                "success": False,
                "data": [],
                "error": "WB Statistics-API 触发限流（每分钟 1 次），请稍后再试",
                "http_status": 429,
            }
        return {
            "success": False,
            "data": [],
            "error": f"HTTP {e.code}: {err_body[:300] or str(e)}",
            "http_status": e.code,
        }
    except urllib.error.URLError as e:
        return {"success": False, "data": [], "error": f"网络错误: {e.reason}", "http_status": None}
    except Exception as e:
        return {"success": False, "data": [], "error": str(e), "http_status": None}


def get_statistics_orders(token: str, date_from: str, flag: int = 0) -> dict:
    """
    卖家订单流水（Statistics API）。GET /api/v1/supplier/orders。
    关键字段：date, lastChangeDate, nmId, brand, subject, supplierArticle, totalPrice,
             discountPercent, finishedPrice, priceWithDisc, isCancel, warehouseName, oblastOkrugName, countryName.
    限流：1 次/分钟。
    """
    return _statistics_fetch(STATISTICS_ORDERS_URL, token, date_from, flag=flag)


def get_statistics_sales(token: str, date_from: str, flag: int = 0) -> dict:
    """
    卖家销售/回购流水（Statistics API）。GET /api/v1/supplier/sales。
    关键字段：date, lastChangeDate, saleID, nmId, brand, subject, forPay, finishedPrice, priceWithDisc, isStorno.
      saleID 前缀 S = 成交；R = 退货。
    限流：1 次/分钟。
    """
    return _statistics_fetch(STATISTICS_SALES_URL, token, date_from, flag=flag)


def get_statistics_stocks(token: str, date_from: str) -> dict:
    """
    卖家库存快照（Statistics API）。GET /api/v1/supplier/stocks。
    关键字段：nmId, brand, subject, warehouseName, quantity, inWayToClient, inWayFromClient, category, size.
    dateFrom 作为「此时此刻」触发器即可（WB 忽略早于今日的值）。
    限流：1 次/分钟。
    """
    return _statistics_fetch(STATISTICS_STOCKS_URL, token, date_from)


# ---------- FBS 订单与供应单（Marketplace API） ----------

def _marketplace_headers(token: str):
    if not token:
        return None
    h = {"Content-Type": "application/json"}
    if token.startswith("eyJ"):
        h["Authorization"] = f"Bearer {token}"
    else:
        h["Authorization"] = f"ApiKey {token}"
    return h


def _normalize_marketplace_warehouses_body(parsed: object) -> list[dict]:
    """将 GET /api/v3/warehouses 的 JSON 体规范为 [{ id, name, office_id }, ...]。"""
    data = parsed
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        items = data.get("warehouses", data.get("data", []))
        if not isinstance(items, list):
            items = []
    else:
        items = []
    norm: list[dict] = []
    for w in items:
        if not isinstance(w, dict):
            continue
        wid = w.get("id")
        if wid is None:
            continue
        try:
            wid_i = int(wid)
        except (TypeError, ValueError):
            continue
        nm = (w.get("name") or w.get("warehouseName") or "").strip() or str(wid_i)
        off = w.get("officeId") if "officeId" in w else w.get("office_id")
        off_i = None
        if off is not None:
            try:
                off_i = int(off)
            except (TypeError, ValueError):
                off_i = None
        norm.append({"id": wid_i, "name": nm, "office_id": off_i})
    return norm


def get_seller_warehouses_marketplace_verbose(token: str) -> dict:
    """
    GET 卖家仓库列表（Marketplace /api/v3/warehouses），附带 WB 原始解析体。
    返回 { success, data: 规范化列表, raw: WB JSON 或 None, error }；不写数据库。
    """
    if not token:
        return {"success": False, "data": [], "raw": None, "error": "未配置 API Token"}
    req = urllib.request.Request(WAREHOUSES_LIST_URL, headers=_marketplace_headers(token), method="GET")
    try:
        with _https_urlopen(req, timeout=45) as resp:
            raw_s = resp.read().decode("utf-8")
            parsed = json.loads(raw_s) if raw_s.strip() else []
            norm = _normalize_marketplace_warehouses_body(parsed)
            return {"success": True, "data": norm, "raw": parsed, "error": ""}
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")[:500]
        if e.code == 403:
            return {
                "success": False,
                "data": [],
                "raw": None,
                "error": (
                    "HTTP 403：当前店铺 Token 可能不含 Marketplace 权限，无法读取卖家仓库列表。"
                    f" 详情: {err}"
                ),
            }
        return {"success": False, "data": [], "raw": None, "error": f"HTTP {e.code}: {err}"}
    except Exception as e:
        return {"success": False, "data": [], "raw": None, "error": str(e)}


def get_seller_warehouses(token: str):
    """
    GET 卖家仓库列表（Marketplace API，需含 Marketplace 权限的 Token）。
    返回 { success, data: [{ id, name, office_id }], error }。
    """
    v = get_seller_warehouses_marketplace_verbose(token)
    return {"success": v["success"], "data": v["data"], "error": v["error"]}


def _marketplace_offices_body_to_items(parsed: object) -> list:
    """将 GET /api/v3/offices 的 JSON 体尽量抽成列表（结构以 WB 实际为准）。"""
    if isinstance(parsed, list):
        return parsed
    if isinstance(parsed, dict):
        for key in ("offices", "data", "result"):
            v = parsed.get(key)
            if isinstance(v, list):
                return v
    return []


def get_seller_offices_marketplace_verbose(
    token: str, query_params: dict[str, str | int] | None = None
) -> dict:
    """
    GET Marketplace /api/v3/offices：平台提供的 office/网点备选目录（与已创建的 warehouses 不同）。
    query_params 使用 WB 查询键名，例如 cargoType、deliveryType（官方文档为准）；不传则不带 query。
    返回 { success, items: 列表, raw: 原始解析体, error, request_url }。
    """
    if not token:
        return {
            "success": False,
            "items": [],
            "raw": None,
            "error": "未配置 API Token",
            "request_url": OFFICES_LIST_URL,
        }
    parts: list[tuple[str, str]] = []
    if isinstance(query_params, dict):
        for k, v in query_params.items():
            if v is None or v == "":
                continue
            ks = str(k).strip()
            if not ks:
                continue
            parts.append((ks, str(v)))
    qs = urllib.parse.urlencode(parts) if parts else ""
    url = OFFICES_LIST_URL + ("?" + qs if qs else "")
    req = urllib.request.Request(url, headers=_marketplace_headers(token), method="GET")
    try:
        with _https_urlopen(req, timeout=120) as resp:
            raw_s = resp.read().decode("utf-8")
            parsed = json.loads(raw_s) if raw_s.strip() else []
            items = _marketplace_offices_body_to_items(parsed)
            return {
                "success": True,
                "items": items,
                "raw": parsed,
                "error": "",
                "request_url": url,
            }
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")[:800]
        if e.code == 403:
            return {
                "success": False,
                "items": [],
                "raw": None,
                "error": (
                    "HTTP 403：Token 可能不含 Marketplace 权限，无法读取 office 目录。"
                    f" 详情: {err}"
                ),
                "request_url": url,
            }
        return {
            "success": False,
            "items": [],
            "raw": None,
            "error": f"HTTP {e.code}: {err}",
            "request_url": url,
        }
    except Exception as e:
        return {
            "success": False,
            "items": [],
            "raw": None,
            "error": str(e),
            "request_url": url,
        }


def size_row_chrt_id(row: dict) -> int | None:
    """
    商品卡 sizes[] 或库存接口返回行中的「尺码/变体 ID」。
    官方 get/cards/list 文档示例字段名为 **chrtID**（尾部大写 ID），不是 chrtId；
    Marketplace POST /api/v3/stocks/{warehouseId} 查询库存的请求体为 { \"chrtIds\": [这些整数] }。
    """
    if not isinstance(row, dict):
        return None
    for key in ("chrtID", "chrtId", "chrt_id"):
        if key not in row:
            continue
        v = row.get(key)
        if v is None:
            continue
        if isinstance(v, str) and not v.strip():
            continue
        try:
            return int(v)
        except (TypeError, ValueError):
            continue
    return None


def primary_sku_for_marketplace_stocks(card: dict) -> str:
    """
    从 get/cards/list 单卡取用于 Marketplace PUT /api/v3/stocks 的条码（优先 sizes[].skus[0]）。
    """
    if not isinstance(card, dict):
        return ""
    for s in card.get("sizes") or []:
        if not isinstance(s, dict):
            continue
        skus = s.get("skus")
        if isinstance(skus, list):
            for x in skus:
                c = str(x).strip() if x is not None else ""
                if c:
                    return c
        for k in ("sku", "barcode", "wbBarcode"):
            v = s.get(k)
            if v is not None and str(v).strip():
                return str(v).strip()
    return ""


def all_skus_for_marketplace_stocks(card: dict) -> list[str]:
    """
    从 get/cards/list 单卡收集所有可用于 Marketplace 库存接口的条码（去重、保序）。
    """
    if not isinstance(card, dict):
        return []
    seen: set[str] = set()
    out: list[str] = []

    def add_one(val) -> None:
        if val is None:
            return
        t = str(val).strip()
        if t and t not in seen:
            seen.add(t)
            out.append(t)

    for s in card.get("sizes") or []:
        if not isinstance(s, dict):
            continue
        skus = s.get("skus")
        if isinstance(skus, list):
            for x in skus:
                add_one(x)
        for k in ("sku", "barcode", "wbBarcode"):
            add_one(s.get(k))
    return out


def all_chrt_ids_for_marketplace_stocks(card: dict) -> list[int]:
    """
    从 get/cards/list 单卡收集 sizes[] 的 chrtID/chrtId（去重、保序）。
    须与 size_row_chrt_id 一致：WB 列表接口常用 **chrtID**。
    """
    if not isinstance(card, dict):
        return []
    seen: set[int] = set()
    out: list[int] = []

    for s in card.get("sizes") or []:
        ci = size_row_chrt_id(s) if isinstance(s, dict) else None
        if ci is None:
            continue
        if ci not in seen:
            seen.add(ci)
            out.append(ci)
    return out


def post_marketplace_stocks_query_chrt_ids(token: str, warehouse_id: int, chrt_ids: list[int]) -> dict:
    """
    Marketplace API: POST /api/v3/stocks/{warehouseId}
    官方文档请求体：{ "chrtIds": [ ... ] }（与 PUT 更新的 stocks/sku 结构不同）。
    返回 { success, rows: [{ chrt_id, amount, sku? }], error, raw }
    """
    if not token:
        return {"success": False, "rows": [], "error": "未配置 API Token", "raw": ""}
    try:
        wid = int(warehouse_id)
    except (TypeError, ValueError):
        return {"success": False, "rows": [], "error": "warehouse_id 无效", "raw": ""}
    uniq: list[int] = []
    seen: set[int] = set()
    for x in chrt_ids or []:
        try:
            ci = int(x)
        except (TypeError, ValueError):
            continue
        if ci not in seen:
            seen.add(ci)
            uniq.append(ci)
    if not uniq:
        return {"success": True, "rows": [], "error": "", "raw": ""}

    url = f"{MARKETPLACE_API_BASE}/api/v3/stocks/{wid}"
    body = json.dumps({"chrtIds": uniq}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=_marketplace_headers(token), method="POST")
    try:
        with _https_urlopen(req, timeout=90) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            code = getattr(resp, "status", None) or resp.getcode()
        if code not in (200, 201):
            return {
                "success": False,
                "rows": [],
                "error": f"HTTP {code}: {raw[:800]}",
                "raw": raw[:2000],
            }
        try:
            out = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            return {
                "success": False,
                "rows": [],
                "error": f"响应非 JSON: {raw[:200]}",
                "raw": raw[:2000],
            }
        cand: list = []
        if isinstance(out, list):
            cand = out
        elif isinstance(out, dict):
            cand = out.get("stocks")
            if not isinstance(cand, list):
                cand = out.get("data")
            if isinstance(cand, dict):
                cand = cand.get("stocks")
            if not isinstance(cand, list):
                cand = []
        rows: list[dict] = []
        for it in cand:
            if not isinstance(it, dict):
                continue
            cid = size_row_chrt_id(it)
            if cid is None:
                continue
            amt = it.get("amount")
            if amt is None:
                amt = it.get("quantity") or it.get("qty") or 0
            try:
                ai = int(amt)
            except (TypeError, ValueError):
                ai = 0
            sku_v = it.get("sku")
            sku_s = str(sku_v).strip() if sku_v is not None else ""
            rows.append({"chrt_id": cid, "amount": ai, "sku": sku_s})
        return {"success": True, "rows": rows, "error": "", "raw": raw[:2000]}
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")[:1200]
        return {"success": False, "rows": [], "error": f"HTTP {e.code}: {err}", "raw": err}
    except Exception as e:
        return {"success": False, "rows": [], "error": str(e), "raw": ""}


def post_marketplace_stocks_query(token: str, warehouse_id: int, skus: list[str]) -> dict:
    """
    Marketplace API: POST /api/v3/stocks/{warehouseId} 按条码查询库存。
    返回 { success, rows: [{ sku, amount, chrtId?, ... }], error, raw }
    """
    if not token:
        return {"success": False, "rows": [], "error": "未配置 API Token", "raw": ""}
    try:
        wid = int(warehouse_id)
    except (TypeError, ValueError):
        return {"success": False, "rows": [], "error": "warehouse_id 无效", "raw": ""}
    uniq: list[str] = []
    seen: set[str] = set()
    for s in skus or []:
        t = str(s).strip() if s is not None else ""
        if t and t not in seen:
            seen.add(t)
            uniq.append(t)
    if not uniq:
        return {"success": True, "rows": [], "error": "", "raw": ""}

    url = f"{MARKETPLACE_API_BASE}/api/v3/stocks/{wid}"
    payloads = [
        {"stocks": [{"sku": u, "amount": 0} for u in uniq]},
        {"stocks": [{"sku": u} for u in uniq]},
    ]
    last_raw = ""
    for body_obj in payloads:
        body = json.dumps(body_obj, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=_marketplace_headers(token), method="POST")
        try:
            with _https_urlopen(req, timeout=90) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                last_raw = raw
                code = getattr(resp, "status", None) or resp.getcode()
            if code in (200, 204) and (not raw.strip() or raw.strip() in ("{}", "null")):
                return {"success": True, "rows": [], "error": "", "raw": raw[:2000]}
            if code not in (200, 201):
                if code == 400 and body_obj is payloads[0]:
                    continue
                return {
                    "success": False,
                    "rows": [],
                    "error": f"HTTP {code}: {raw[:800]}",
                    "raw": raw[:2000],
                }
            try:
                out = json.loads(raw) if raw.strip() else []
            except json.JSONDecodeError:
                return {
                    "success": False,
                    "rows": [],
                    "error": f"响应非 JSON: {raw[:200]}",
                    "raw": raw[:2000],
                }
            rows: list[dict] = []
            if isinstance(out, list):
                cand = out
            elif isinstance(out, dict):
                cand = out.get("stocks")
                if not isinstance(cand, list):
                    cand = out.get("data")
                if isinstance(cand, dict):
                    cand = cand.get("stocks")
                if not isinstance(cand, list):
                    cand = []
            else:
                cand = []
            for it in cand:
                if not isinstance(it, dict):
                    continue
                sku = it.get("sku")
                sku_s = str(sku).strip() if sku is not None else ""
                cid = size_row_chrt_id(it)
                if not sku_s and cid is None:
                    continue
                amt = it.get("amount")
                if amt is None:
                    amt = it.get("quantity") or it.get("qty") or 0
                try:
                    ai = int(amt)
                except (TypeError, ValueError):
                    ai = 0
                rows.append({"sku": sku_s, "chrt_id": cid, "amount": ai})
            return {"success": True, "rows": rows, "error": "", "raw": raw[:2000]}
        except urllib.error.HTTPError as e:
            err = e.read().decode("utf-8", errors="replace")[:1200]
            last_raw = err
            if e.code == 400 and body_obj is payloads[0]:
                continue
            return {
                "success": False,
                "rows": [],
                "error": f"HTTP {e.code}: {err}",
                "raw": err,
            }
        except Exception as e:
            return {"success": False, "rows": [], "error": str(e), "raw": last_raw[:2000]}
    return {
        "success": False,
        "rows": [],
        "error": f"POST 查询库存失败: {last_raw[:500]}",
        "raw": last_raw[:2000],
    }


def put_marketplace_stocks(token: str, warehouse_id: int, stocks: list) -> dict:
    """
    Marketplace API: PUT /api/v3/stocks/{warehouseId}
    stocks: [{"sku": str, "amount": int}, ...] 或 {"chrtId": int, "amount": int}
    成功时常见 HTTP 204；返回 { success, http_status, error, raw }
    """
    if not token:
        return {"success": False, "http_status": None, "error": "未配置 API Token", "raw": ""}
    try:
        wid = int(warehouse_id)
    except (TypeError, ValueError):
        return {"success": False, "http_status": None, "error": "warehouse_id 无效", "raw": ""}
    clean: list[dict] = []
    for it in stocks or []:
        if not isinstance(it, dict):
            continue
        try:
            ai = int(it.get("amount"))
        except (TypeError, ValueError):
            continue
        if ai < 0:
            continue
        sku = it.get("sku")
        if sku is not None and str(sku).strip():
            clean.append({"sku": str(sku).strip(), "amount": ai})
            continue
        cid_put = size_row_chrt_id(it)
        if cid_put is not None:
            clean.append({"chrtId": cid_put, "amount": ai})
    if not clean:
        return {"success": False, "http_status": None, "error": "无可提交的库存行（需 sku 或 chrtId + amount）", "raw": ""}
    url = f"{MARKETPLACE_API_BASE}/api/v3/stocks/{wid}"
    body = json.dumps({"stocks": clean}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=_marketplace_headers(token), method="PUT")
    try:
        with _https_urlopen(req, timeout=90) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            code = getattr(resp, "status", None) or resp.getcode()
        if code in (200, 204):
            return {"success": True, "http_status": code, "error": "", "raw": raw[:2000]}
        return {
            "success": False,
            "http_status": code,
            "error": f"HTTP {code}: {raw[:800]}",
            "raw": raw[:2000],
        }
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")[:1200]
        return {
            "success": False,
            "http_status": e.code,
            "error": f"HTTP {e.code}: {err}",
            "raw": err,
        }
    except Exception as e:
        return {"success": False, "http_status": None, "error": str(e), "raw": ""}


def _marketplace_json_request(
    token: str,
    url: str,
    method: str,
    body_obj: dict | list | None = None,
    timeout: float = 90,
) -> dict:
    """
    Marketplace API 通用 JSON 请求。
    返回 { success, http_status, data, error, raw }；data 在 JSON 解析成功时为 dict/list。
    """
    if not token:
        return {"success": False, "http_status": None, "data": None, "error": "未配置 API Token", "raw": ""}
    headers = _marketplace_headers(token)
    if headers is None:
        return {"success": False, "http_status": None, "data": None, "error": "未配置 API Token", "raw": ""}
    data_b = None
    if body_obj is not None:
        data_b = json.dumps(body_obj, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data_b, headers=headers, method=method.upper())
    raw = ""
    max_att, sleep_s = _wb_transient_retry_conf("WB_MARKETPLACE_TRANSIENT")
    last_exc: Exception | None = None
    for attempt in range(max_att):
        try:
            # 用 gated opener：漏桶节流 + 读 Retry-After 精确等（取代瞎 sleep_s 退避）
            with _wb_urlopen_gated(req, timeout=timeout, token=token) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                code = getattr(resp, "status", None) or resp.getcode()
            last_exc = None
            break
        except urllib.error.HTTPError as e:
            # gated opener 内已处理 429 重试；此处 HTTPError 说明重试耗尽或非 429
            if e.code == 429 and attempt + 1 < max_att and sleep_s > 0:
                try:
                    _ = e.read()
                except Exception:
                    pass
                time.sleep(sleep_s)
                continue
            err = e.read().decode("utf-8", errors="replace")[:2000]
            return {
                "success": False,
                "http_status": e.code,
                "data": None,
                "error": f"HTTP {e.code}: {err}",
                "raw": err,
            }
        except Exception as e:
            last_exc = e
            if not _wb_is_transient_network_exc(e) or attempt + 1 >= max_att:
                break
            if sleep_s > 0:
                time.sleep(sleep_s)
            continue
    if last_exc is not None:
        return {"success": False, "http_status": None, "data": None, "error": str(last_exc), "raw": raw[:2000]}
        if code == 204:
            return {"success": True, "http_status": code, "data": None, "error": "", "raw": raw[:2000]}
        if code in (200, 201):
            if not raw.strip():
                return {"success": True, "http_status": code, "data": {}, "error": "", "raw": raw[:2000]}
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                return {
                    "success": False,
                    "http_status": code,
                    "data": None,
                    "error": f"响应非 JSON: {raw[:200]}",
                    "raw": raw[:2000],
                }
            return {"success": True, "http_status": code, "data": data, "error": "", "raw": raw[:2000]}
        return {
            "success": False,
            "http_status": code,
            "data": None,
            "error": f"HTTP {code}: {raw[:800]}",
            "raw": raw[:2000],
        }


def get_fbs_orders_new(token: str) -> dict:
    """GET /api/v3/orders/new → { success, orders, error, http_status, raw }"""
    url = f"{MARKETPLACE_API_BASE}/api/v3/orders/new"
    r = _marketplace_json_request(token, url, "GET", None, timeout=90)
    if not r["success"]:
        return {
            "success": False,
            "orders": [],
            "error": r["error"],
            "http_status": r.get("http_status"),
            "raw": r.get("raw") or "",
        }
    data = r.get("data") or {}
    orders = data.get("orders") if isinstance(data, dict) else []
    if not isinstance(orders, list):
        orders = []
    return {"success": True, "orders": orders, "error": "", "http_status": r.get("http_status"), "raw": r.get("raw") or ""}


def get_fbs_orders(
    token: str,
    limit: int,
    next_cursor: int,
    date_from: int | None = None,
    date_to: int | None = None,
) -> dict:
    """
    GET /api/v3/orders
    → { success, orders, next, error, http_status, raw }
    """
    try:
        lim = int(limit)
        nxt = int(next_cursor)
    except (TypeError, ValueError):
        return {"success": False, "orders": [], "next": 0, "error": "limit/next 无效", "http_status": None, "raw": ""}
    q: dict[str, str] = {"limit": str(lim), "next": str(nxt)}
    if date_from is not None:
        q["dateFrom"] = str(int(date_from))
    if date_to is not None:
        q["dateTo"] = str(int(date_to))
    url = f"{MARKETPLACE_API_BASE}/api/v3/orders?{urllib.parse.urlencode(q)}"
    r = _marketplace_json_request(token, url, "GET", None, timeout=90)
    if not r["success"]:
        return {
            "success": False,
            "orders": [],
            "next": 0,
            "error": r["error"],
            "http_status": r.get("http_status"),
            "raw": r.get("raw") or "",
        }
    data = r.get("data") or {}
    orders = data.get("orders") if isinstance(data, dict) else []
    if not isinstance(orders, list):
        orders = []
    nxt_out = data.get("next") if isinstance(data, dict) else 0
    try:
        nxt_out = int(nxt_out) if nxt_out is not None else 0
    except (TypeError, ValueError):
        nxt_out = 0
    return {
        "success": True,
        "orders": orders,
        "next": nxt_out,
        "error": "",
        "http_status": r.get("http_status"),
        "raw": r.get("raw") or "",
    }


def post_fbs_orders_status(token: str, order_ids: list[int]) -> dict:
    """POST /api/v3/orders/status body { orders: [...] }"""
    clean: list[int] = []
    seen: set[int] = set()
    for x in order_ids or []:
        try:
            oid = int(x)
        except (TypeError, ValueError):
            continue
        if oid not in seen:
            seen.add(oid)
            clean.append(oid)
            if len(clean) >= 1000:
                break
    if not clean:
        return {"success": False, "orders": [], "error": "订单 ID 列表为空", "http_status": None, "raw": ""}
    url = f"{MARKETPLACE_API_BASE}/api/v3/orders/status"
    r = _marketplace_json_request(token, url, "POST", {"orders": clean}, timeout=90)
    if not r["success"]:
        return {
            "success": False,
            "orders": [],
            "error": r["error"],
            "http_status": r.get("http_status"),
            "raw": r.get("raw") or "",
        }
    data = r.get("data") or {}
    rows = data.get("orders") if isinstance(data, dict) else []
    if not isinstance(rows, list):
        rows = []
    return {"success": True, "orders": rows, "error": "", "http_status": r.get("http_status"), "raw": r.get("raw") or ""}


def patch_fbs_order_cancel(token: str, order_id: int) -> dict:
    """PATCH /api/v3/orders/{orderId}/cancel → 成功常见 204"""
    try:
        oid = int(order_id)
    except (TypeError, ValueError):
        return {"success": False, "http_status": None, "error": "order_id 无效", "raw": ""}
    url = f"{MARKETPLACE_API_BASE}/api/v3/orders/{oid}/cancel"
    r = _marketplace_json_request(token, url, "PATCH", None, timeout=60)
    if r["success"]:
        return {"success": True, "http_status": r.get("http_status"), "error": "", "raw": r.get("raw") or ""}
    return {
        "success": False,
        "http_status": r.get("http_status"),
        "error": r["error"],
        "raw": r.get("raw") or "",
    }


def post_fbs_orders_stickers(
    token: str,
    order_ids: list[int],
    sticker_type: str,
    width: int,
    height: int,
) -> dict:
    """POST /api/v3/orders/stickers?type&width&height"""
    clean: list[int] = []
    seen: set[int] = set()
    for x in order_ids or []:
        try:
            oid = int(x)
        except (TypeError, ValueError):
            continue
        if oid not in seen:
            seen.add(oid)
            clean.append(oid)
            if len(clean) >= 100:
                break
    if not clean:
        return {"success": False, "stickers": [], "error": "订单 ID 列表为空", "http_status": None, "raw": ""}
    q = urllib.parse.urlencode(
        {"type": str(sticker_type), "width": str(int(width)), "height": str(int(height))}
    )
    url = f"{MARKETPLACE_API_BASE}/api/v3/orders/stickers?{q}"
    r = _marketplace_json_request(token, url, "POST", {"orders": clean}, timeout=120)
    if not r["success"]:
        return {
            "success": False,
            "stickers": [],
            "error": r["error"],
            "http_status": r.get("http_status"),
            "raw": r.get("raw") or "",
        }
    data = r.get("data") or {}
    stickers = data.get("stickers") if isinstance(data, dict) else []
    if not isinstance(stickers, list):
        stickers = []
    return {"success": True, "stickers": stickers, "error": "", "http_status": r.get("http_status"), "raw": r.get("raw") or ""}


def post_fbs_orders_stickers_cross_border(token: str, order_ids: list[int]) -> dict:
    """POST /api/v3/orders/stickers/cross-border"""
    clean: list[int] = []
    seen: set[int] = set()
    for x in order_ids or []:
        try:
            oid = int(x)
        except (TypeError, ValueError):
            continue
        if oid not in seen:
            seen.add(oid)
            clean.append(oid)
            if len(clean) >= 100:
                break
    if not clean:
        return {"success": False, "stickers": [], "error": "订单 ID 列表为空", "http_status": None, "raw": ""}
    url = f"{MARKETPLACE_API_BASE}/api/v3/orders/stickers/cross-border"
    r = _marketplace_json_request(token, url, "POST", {"orders": clean}, timeout=120)
    if not r["success"]:
        return {
            "success": False,
            "stickers": [],
            "error": r["error"],
            "http_status": r.get("http_status"),
            "raw": r.get("raw") or "",
        }
    data = r.get("data") or {}
    stickers = data.get("stickers") if isinstance(data, dict) else []
    if not isinstance(stickers, list):
        stickers = []
    return {"success": True, "stickers": stickers, "error": "", "http_status": r.get("http_status"), "raw": r.get("raw") or ""}


def get_fbs_reshipment_orders(token: str) -> dict:
    """GET /api/v3/supplies/orders/reshipment"""
    url = f"{MARKETPLACE_API_BASE}/api/v3/supplies/orders/reshipment"
    r = _marketplace_json_request(token, url, "GET", None, timeout=90)
    if not r["success"]:
        return {
            "success": False,
            "orders": [],
            "error": r["error"],
            "http_status": r.get("http_status"),
            "raw": r.get("raw") or "",
        }
    data = r.get("data") or {}
    orders = data.get("orders") if isinstance(data, dict) else []
    if not isinstance(orders, list):
        orders = []
    return {"success": True, "orders": orders, "error": "", "http_status": r.get("http_status"), "raw": r.get("raw") or ""}


def post_fbs_supplies_create(token: str, name: str) -> dict:
    """POST /api/v3/supplies → { success, supply_id, error, ... }"""
    nm = (name or "").strip()
    if not nm:
        return {"success": False, "supply_id": "", "error": "supply 名称不能为空", "http_status": None, "raw": ""}
    url = f"{MARKETPLACE_API_BASE}/api/v3/supplies"
    r = _marketplace_json_request(token, url, "POST", {"name": nm}, timeout=60)
    if not r["success"]:
        return {
            "success": False,
            "supply_id": "",
            "error": r["error"],
            "http_status": r.get("http_status"),
            "raw": r.get("raw") or "",
        }
    data = r.get("data")
    sid = ""
    if isinstance(data, dict):
        sid = str(data.get("id") or data.get("supplyId") or "").strip()
    return {"success": True, "supply_id": sid, "error": "", "http_status": r.get("http_status"), "raw": r.get("raw") or "", "data": data}


def get_fbs_supplies(token: str, limit: int, next_cursor: int) -> dict:
    """GET /api/v3/supplies"""
    try:
        lim = int(limit)
        nxt = int(next_cursor)
    except (TypeError, ValueError):
        return {"success": False, "supplies": [], "next": 0, "error": "limit/next 无效", "http_status": None, "raw": ""}
    q = urllib.parse.urlencode({"limit": str(lim), "next": str(nxt)})
    url = f"{MARKETPLACE_API_BASE}/api/v3/supplies?{q}"
    r = _marketplace_json_request(token, url, "GET", None, timeout=90)
    if not r["success"]:
        return {
            "success": False,
            "supplies": [],
            "next": 0,
            "error": r["error"],
            "http_status": r.get("http_status"),
            "raw": r.get("raw") or "",
        }
    data = r.get("data") or {}
    supplies = data.get("supplies") if isinstance(data, dict) else []
    if not isinstance(supplies, list):
        supplies = []
    nxt_out = data.get("next") if isinstance(data, dict) else 0
    try:
        nxt_out = int(nxt_out) if nxt_out is not None else 0
    except (TypeError, ValueError):
        nxt_out = 0
    return {
        "success": True,
        "supplies": supplies,
        "next": nxt_out,
        "error": "",
        "http_status": r.get("http_status"),
        "raw": r.get("raw") or "",
    }


def get_fbs_supply_detail(token: str, supply_id: str) -> dict:
    """GET /api/v3/supplies/{supplyId}"""
    sid = (supply_id or "").strip()
    if not sid:
        return {"success": False, "detail": None, "error": "supply_id 无效", "http_status": None, "raw": ""}
    enc = urllib.parse.quote(sid, safe="")
    url = f"{MARKETPLACE_API_BASE}/api/v3/supplies/{enc}"
    r = _marketplace_json_request(token, url, "GET", None, timeout=60)
    if not r["success"]:
        return {
            "success": False,
            "detail": None,
            "error": r["error"],
            "http_status": r.get("http_status"),
            "raw": r.get("raw") or "",
        }
    return {"success": True, "detail": r.get("data"), "error": "", "http_status": r.get("http_status"), "raw": r.get("raw") or ""}


def patch_fbs_supply_add_orders(token: str, supply_id: str, order_ids: list[int]) -> dict:
    """PATCH /api/marketplace/v3/supplies/{supplyId}/orders"""
    sid = (supply_id or "").strip()
    if not sid:
        return {"success": False, "error": "supply_id 无效", "http_status": None, "raw": ""}
    clean: list[int] = []
    seen: set[int] = set()
    for x in order_ids or []:
        try:
            oid = int(x)
        except (TypeError, ValueError):
            continue
        if oid not in seen:
            seen.add(oid)
            clean.append(oid)
            if len(clean) >= 100:
                break
    if not clean:
        return {"success": False, "error": "订单 ID 列表为空", "http_status": None, "raw": ""}
    enc = urllib.parse.quote(sid, safe="")
    url = f"{MARKETPLACE_API_BASE}/api/marketplace/v3/supplies/{enc}/orders"
    r = _marketplace_json_request(token, url, "PATCH", {"orders": clean}, timeout=90)
    if r["success"]:
        return {"success": True, "error": "", "http_status": r.get("http_status"), "raw": r.get("raw") or ""}
    return {
        "success": False,
        "error": r["error"],
        "http_status": r.get("http_status"),
        "raw": r.get("raw") or "",
    }


def get_fbs_supply_order_ids(token: str, supply_id: str) -> dict:
    """GET /api/marketplace/v3/supplies/{supplyId}/order-ids"""
    sid = (supply_id or "").strip()
    if not sid:
        return {"success": False, "order_ids": [], "error": "supply_id 无效", "http_status": None, "raw": ""}
    enc = urllib.parse.quote(sid, safe="")
    url = f"{MARKETPLACE_API_BASE}/api/marketplace/v3/supplies/{enc}/order-ids"
    r = _marketplace_json_request(token, url, "GET", None, timeout=60)
    if not r["success"]:
        return {
            "success": False,
            "order_ids": [],
            "error": r["error"],
            "http_status": r.get("http_status"),
            "raw": r.get("raw") or "",
        }
    data = r.get("data") or {}
    ids = data.get("orderIds") if isinstance(data, dict) else []
    if not isinstance(ids, list):
        ids = []
    out: list[int] = []
    for x in ids:
        try:
            out.append(int(x))
        except (TypeError, ValueError):
            continue
    return {"success": True, "order_ids": out, "error": "", "http_status": r.get("http_status"), "raw": r.get("raw") or ""}


def patch_fbs_supply_deliver(token: str, supply_id: str) -> dict:
    """PATCH /api/v3/supplies/{supplyId}/deliver"""
    sid = (supply_id or "").strip()
    if not sid:
        return {"success": False, "error": "supply_id 无效", "http_status": None, "raw": ""}
    enc = urllib.parse.quote(sid, safe="")
    url = f"{MARKETPLACE_API_BASE}/api/v3/supplies/{enc}/deliver"
    r = _marketplace_json_request(token, url, "PATCH", None, timeout=90)
    if r["success"]:
        return {"success": True, "error": "", "http_status": r.get("http_status"), "raw": r.get("raw") or ""}
    return {
        "success": False,
        "error": r["error"],
        "http_status": r.get("http_status"),
        "raw": r.get("raw") or "",
    }


def get_fbs_supply_barcode(token: str, supply_id: str, barcode_type: str) -> dict:
    """GET /api/v3/supplies/{supplyId}/barcode?type=svg|zplv|zplh|png"""
    sid = (supply_id or "").strip()
    if not sid:
        return {"success": False, "barcode": "", "file": "", "error": "supply_id 无效", "http_status": None, "raw": ""}
    bt = (barcode_type or "png").strip()
    enc = urllib.parse.quote(sid, safe="")
    q = urllib.parse.urlencode({"type": bt})
    url = f"{MARKETPLACE_API_BASE}/api/v3/supplies/{enc}/barcode?{q}"
    r = _marketplace_json_request(token, url, "GET", None, timeout=60)
    if not r["success"]:
        return {
            "success": False,
            "barcode": "",
            "file": "",
            "error": r["error"],
            "http_status": r.get("http_status"),
            "raw": r.get("raw") or "",
        }
    data = r.get("data")
    bc = ""
    f = ""
    if isinstance(data, dict):
        bc = str(data.get("barcode") or "")
        fv = data.get("file")
        f = str(fv) if fv is not None else ""
    return {
        "success": True,
        "barcode": bc,
        "file": f,
        "error": "",
        "http_status": r.get("http_status"),
        "raw": r.get("raw") or "",
    }


def get_fbs_supply_trbx_list(token: str, supply_id: str) -> dict:
    """GET /api/v3/supplies/{supplyId}/trbx"""
    sid = (supply_id or "").strip()
    if not sid:
        return {"success": False, "trbxes": [], "error": "supply_id 无效", "http_status": None, "raw": ""}
    enc = urllib.parse.quote(sid, safe="")
    url = f"{MARKETPLACE_API_BASE}/api/v3/supplies/{enc}/trbx"
    r = _marketplace_json_request(token, url, "GET", None, timeout=60)
    if not r["success"]:
        return {
            "success": False,
            "trbxes": [],
            "error": r["error"],
            "http_status": r.get("http_status"),
            "raw": r.get("raw") or "",
        }
    data = r.get("data") or {}
    trb = data.get("trbxes") if isinstance(data, dict) else []
    if not isinstance(trb, list):
        trb = []
    return {"success": True, "trbxes": trb, "error": "", "http_status": r.get("http_status"), "raw": r.get("raw") or ""}


def post_fbs_supply_trbx_add(token: str, supply_id: str, amount: int) -> dict:
    """POST /api/v3/supplies/{supplyId}/trbx body { amount }"""
    sid = (supply_id or "").strip()
    if not sid:
        return {"success": False, "trbx_ids": [], "error": "supply_id 无效", "http_status": None, "raw": ""}
    try:
        am = int(amount)
    except (TypeError, ValueError):
        return {"success": False, "trbx_ids": [], "error": "amount 无效", "http_status": None, "raw": ""}
    if am < 1:
        return {"success": False, "trbx_ids": [], "error": "amount 须 >= 1", "http_status": None, "raw": ""}
    enc = urllib.parse.quote(sid, safe="")
    url = f"{MARKETPLACE_API_BASE}/api/v3/supplies/{enc}/trbx"
    r = _marketplace_json_request(token, url, "POST", {"amount": am}, timeout=60)
    if not r["success"]:
        return {
            "success": False,
            "trbx_ids": [],
            "error": r["error"],
            "http_status": r.get("http_status"),
            "raw": r.get("raw") or "",
        }
    data = r.get("data") or {}
    ids = data.get("trbxIds") if isinstance(data, dict) else []
    if not isinstance(ids, list):
        ids = []
    ids_s = [str(x).strip() for x in ids if x is not None and str(x).strip()]
    return {"success": True, "trbx_ids": ids_s, "error": "", "http_status": r.get("http_status"), "raw": r.get("raw") or ""}


def delete_fbs_supply_trbx(token: str, supply_id: str, trbx_ids: list[str]) -> dict:
    """DELETE /api/v3/supplies/{supplyId}/trbx body { trbxIds }"""
    sid = (supply_id or "").strip()
    if not sid:
        return {"success": False, "error": "supply_id 无效", "http_status": None, "raw": ""}
    clean = [str(x).strip() for x in (trbx_ids or []) if x is not None and str(x).strip()]
    if not clean:
        return {"success": False, "error": "trbxIds 为空", "http_status": None, "raw": ""}
    enc = urllib.parse.quote(sid, safe="")
    url = f"{MARKETPLACE_API_BASE}/api/v3/supplies/{enc}/trbx"
    r = _marketplace_json_request(token, url, "DELETE", {"trbxIds": clean}, timeout=60)
    if r["success"]:
        return {"success": True, "error": "", "http_status": r.get("http_status"), "raw": r.get("raw") or ""}
    return {
        "success": False,
        "error": r["error"],
        "http_status": r.get("http_status"),
        "raw": r.get("raw") or "",
    }


def post_fbs_supply_trbx_stickers(token: str, supply_id: str, trbx_ids: list[str], sticker_type: str) -> dict:
    """POST /api/v3/supplies/{supplyId}/trbx/stickers?type=..."""
    sid = (supply_id or "").strip()
    if not sid:
        return {"success": False, "stickers": [], "error": "supply_id 无效", "http_status": None, "raw": ""}
    clean = [str(x).strip() for x in (trbx_ids or []) if x is not None and str(x).strip()]
    if not clean:
        return {"success": False, "stickers": [], "error": "trbxIds 为空", "http_status": None, "raw": ""}
    bt = (sticker_type or "png").strip()
    enc = urllib.parse.quote(sid, safe="")
    q = urllib.parse.urlencode({"type": bt})
    url = f"{MARKETPLACE_API_BASE}/api/v3/supplies/{enc}/trbx/stickers?{q}"
    r = _marketplace_json_request(token, url, "POST", {"trbxIds": clean}, timeout=120)
    if not r["success"]:
        return {
            "success": False,
            "stickers": [],
            "error": r["error"],
            "http_status": r.get("http_status"),
            "raw": r.get("raw") or "",
        }
    data = r.get("data") or {}
    stickers = data.get("stickers") if isinstance(data, dict) else []
    if not isinstance(stickers, list):
        stickers = []
    return {"success": True, "stickers": stickers, "error": "", "http_status": r.get("http_status"), "raw": r.get("raw") or ""}


def post_fbs_orders_meta(token: str, order_ids: list[int]) -> dict:
    """POST /api/marketplace/v3/orders/meta"""
    clean: list[int] = []
    seen: set[int] = set()
    for x in order_ids or []:
        try:
            oid = int(x)
        except (TypeError, ValueError):
            continue
        if oid not in seen:
            seen.add(oid)
            clean.append(oid)
            if len(clean) >= 100:
                break
    if not clean:
        return {"success": False, "orders": [], "error": "订单 ID 列表为空", "http_status": None, "raw": ""}
    url = f"{MARKETPLACE_API_BASE}/api/marketplace/v3/orders/meta"
    r = _marketplace_json_request(token, url, "POST", {"orders": clean}, timeout=90)
    if not r["success"]:
        return {
            "success": False,
            "orders": [],
            "error": r["error"],
            "http_status": r.get("http_status"),
            "raw": r.get("raw") or "",
        }
    data = r.get("data") or {}
    orders = data.get("orders") if isinstance(data, dict) else []
    if not isinstance(orders, list):
        orders = []
    return {"success": True, "orders": orders, "error": "", "http_status": r.get("http_status"), "raw": r.get("raw") or ""}
