# -*- coding: utf-8 -*-
"""WB 俄罗斯 配置：API Token 等。Token 优先从环境变量 WB_API_TOKEN 读取，其次从 wb_config.json。"""
import os
import json
import sys
import threading
from typing import Optional

# 内嵌浏览器「同步 Cookie」后写入，优先级高于环境变量与 wb_config（仅当前进程）
_runtime_wb_cookie: Optional[str] = None

# 线程级 Cookie 覆盖：Web 端按用户采集时，由 worker 在自己的线程上设置该用户 Cookie，
# 优先级最高（高于 _runtime_wb_cookie），仅本线程可见，不污染桌面/其他用户请求。
_thread_local_wb = threading.local()


class WbCookieScope:
    """with WbCookieScope(cookie): ... 在当前线程内覆盖 wb_cookie。"""

    def __init__(self, cookie: str):
        self._cookie = (cookie or "").strip()
        self._prev = None
        self._had_prev = False

    def __enter__(self):
        self._prev = getattr(_thread_local_wb, "cookie", None)
        self._had_prev = hasattr(_thread_local_wb, "cookie")
        _thread_local_wb.cookie = self._cookie
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._had_prev:
            _thread_local_wb.cookie = self._prev
        else:
            try:
                delattr(_thread_local_wb, "cookie")
            except AttributeError:
                pass

def _resolve_wb_config_path() -> str:
    """
    解析 wb_config.json 路径（兼容源码运行、PyInstaller onedir/别名导入 config）。
    优先返回已存在文件；若都不存在，返回最可能可写的位置。
    """
    mod_dir = os.path.dirname(os.path.abspath(__file__))
    exe_dir = os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, "executable", "") else ""
    meipass = getattr(sys, "_MEIPASS", "") or ""
    candidates = [
        # 源码/包内：wb/config.py 相邻
        os.path.join(mod_dir, "wb_config.json"),
        # 打包别名导入 config（_internal/config.pyc）时，真实配置在 _internal/wb/
        os.path.join(mod_dir, "wb", "wb_config.json"),
        # onedir: exe 同目录下 _internal/wb/
        os.path.join(exe_dir, "_internal", "wb", "wb_config.json") if exe_dir else "",
        # 兜底：exe 同目录
        os.path.join(exe_dir, "wb_config.json") if exe_dir else "",
        # onefile 临时解包目录
        os.path.join(meipass, "wb", "wb_config.json") if meipass else "",
        # 当前工作目录常见位置
        os.path.join(os.getcwd(), "wb", "wb_config.json"),
        os.path.join(os.getcwd(), "wb_config.json"),
    ]
    for p in candidates:
        if p and os.path.isfile(p):
            return p
    for p in candidates:
        if p:
            try:
                os.makedirs(os.path.dirname(p), exist_ok=True)
            except Exception:
                pass
            return p
    return os.path.join(mod_dir, "wb_config.json")


_WB_CONFIG_PATH = _resolve_wb_config_path()

# 默认 API Token（JWT），可从 wb_config.json 的 "api_token" 或环境变量 WB_API_TOKEN 覆盖
DEFAULT_WB_API_TOKEN = os.environ.get("WB_API_TOKEN", "")


def load_config():
    """读取 wb_config.json，返回 dict。若不存在或解析失败则返回 {}。"""
    if not os.path.isfile(_WB_CONFIG_PATH):
        return {}
    try:
        with open(_WB_CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def get_deepseek_api_key() -> str:
    """DeepSeek API Key：环境变量 DEEPSEEK_API_KEY > wb_config.json deepseek_api_key。"""
    k = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if k:
        return k
    cfg = load_config()
    return (cfg.get("deepseek_api_key") or "").strip()


def get_api_token():
    """获取 WB API Token：环境变量 > wb_config.json["api_token"] > DEFAULT_WB_API_TOKEN。"""
    token = os.environ.get("WB_API_TOKEN", "").strip()
    if token:
        return token
    cfg = load_config()
    token = (cfg.get("api_token") or "").strip()
    if token:
        return token
    return DEFAULT_WB_API_TOKEN.strip()


def save_api_token(token: str):
    """将 api_token 写入 wb_config.json（其他键保留）。"""
    cfg = load_config()
    cfg["api_token"] = (token or "").strip()
    try:
        with open(_WB_CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def get_db_config():
    """读取数据库配置：wb_config.json 的 db。若不存在或未配置则返回 None。"""
    cfg = load_config()
    db = cfg.get("db") or {}
    if not db.get("host") or not db.get("database"):
        return None
    return {
        "host": db.get("host", "127.0.0.1"),
        "port": int(db.get("port", 3306)),
        "database": db.get("database", "wb"),
        "user": db.get("user", "root"),
        "password": db.get("password", ""),
        "charset": db.get("charset", "utf8mb4"),
    }


def save_wb_cookie(cookie: str) -> bool:
    """
    将 wb_cookie 写入 wb_config.json（其他键保留）。
    传空字符串则移除 wb_cookie 键（不清除 v4_cookie，以免误删用户旧配置）。
    """
    cfg = load_config()
    s = (cookie or "").strip()
    if s:
        cfg["wb_cookie"] = s
    else:
        cfg.pop("wb_cookie", None)
    try:
        with open(_WB_CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def resolve_wb_barcode_cache_path() -> str:
    """
    条码缓存文件路径（与 wb_config.json 同目录）。

    用途：自动生成 EAN-13 内码时做持久缓存，降低重复发布/重试时的准备耗时。
    """
    try:
        base_dir = os.path.dirname(_WB_CONFIG_PATH) if _WB_CONFIG_PATH else ""
    except Exception:
        base_dir = ""
    if not base_dir:
        base_dir = os.path.dirname(os.path.abspath(__file__))
    try:
        os.makedirs(base_dir, exist_ok=True)
    except Exception:
        pass
    return os.path.join(base_dir, "wb_barcode_cache.json")


def set_wb_cookie_runtime(cookie: str) -> None:
    """由内嵌浏览器同步写入；传空字符串则清除。"""
    global _runtime_wb_cookie
    s = (cookie or "").strip()
    _runtime_wb_cookie = s if s else None


def clear_wb_cookie_runtime() -> None:
    global _runtime_wb_cookie
    _runtime_wb_cookie = None


def get_wb_cookie_for_www() -> str:
    """
    用于请求 www.wildberries.ru（如 v4/detail）时的 Cookie 请求头内容（不含「Cookie: 」前缀）。

    优先级：线程作用域（WbCookieScope，Web 多用户采集）> 运行时同步（内嵌浏览器）
            > 环境变量 WB_COOKIE / WB_V4_COOKIE > wb_config.json 的 wb_cookie / v4_cookie。
    """
    tl = getattr(_thread_local_wb, "cookie", None)
    if tl:
        return tl
    global _runtime_wb_cookie
    if _runtime_wb_cookie:
        return _runtime_wb_cookie
    c = (os.environ.get("WB_COOKIE") or os.environ.get("WB_V4_COOKIE") or "").strip()
    if c:
        return c
    cfg = load_config()
    c = (cfg.get("wb_cookie") or cfg.get("v4_cookie") or "").strip()
    return c


def get_cny_rub_rate() -> float:
    """
    人民币 → 卢布：1 CNY 折合多少 RUB（用于编辑页「发布价格」换算为 WB 戈比）。
    优先环境变量 WB_CNY_RUB_RATE，其次 wb_config.json 的 cny_rub_rate，默认 11.5。
    """
    raw = (os.environ.get("WB_CNY_RUB_RATE") or "").strip()
    if raw:
        try:
            v = float(raw.replace(",", "."))
            if v > 0 and v < 1_000_000:
                return v
        except ValueError:
            pass
    cfg = load_config()
    try:
        v = float(str(cfg.get("cny_rub_rate") or "").replace(",", "."))
        if v > 0 and v < 1_000_000:
            return v
    except (TypeError, ValueError):
        pass
    return 11.5


def _config_bool_from_value(v, *, default: bool = True) -> bool:
    """将 wb_config 中的布尔配置项解析为 bool。"""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(int(v))
    s = str(v).strip().lower()
    if s in ("0", "false", "no", "off"):
        return False
    if s in ("1", "true", "yes", "on"):
        return True
    return default


def get_zh_to_ru_search_enabled() -> bool:
    """
    桌面端「汉转俄搜索」：search.aspx 含中文时译成俄文再导航。
    未配置 zh_to_ru_search_enabled 时，缺省为 False。
    """
    cfg = load_config()
    if "zh_to_ru_search_enabled" not in cfg:
        return False
    return _config_bool_from_value(cfg.get("zh_to_ru_search_enabled"), default=False)


def set_zh_to_ru_search_enabled(enabled: bool) -> bool:
    cfg = load_config()
    cfg["zh_to_ru_search_enabled"] = bool(enabled)
    try:
        with open(_WB_CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def get_exchange_rate_convert_enabled() -> bool:
    """内嵌浏览器：卢布价旁显示人民币参考（开启时优先用 API 当日缓存汇率，失败则用 cny_rub_rate）。"""
    cfg = load_config()
    if "exchange_rate_convert_enabled" not in cfg:
        return False
    return _config_bool_from_value(cfg.get("exchange_rate_convert_enabled"), default=False)


def set_exchange_rate_convert_enabled(enabled: bool) -> bool:
    cfg = load_config()
    cfg["exchange_rate_convert_enabled"] = bool(enabled)
    try:
        with open(_WB_CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False
