# -*- coding: utf-8 -*-
"""
从内嵌 QWebEngineProfile 导出 wildberries.ru / wb.ru 域下的 Cookie，拼成 HTTP「Cookie:」头内容（不含前缀）。
策略（与社区实践一致，缓解 Qt6 loadAllCookies / cookieAdded 不完整）：
1) 同步窗口内 cookieAdded + 多次 loadAllCookies
2) 合并启动以来在 cookieStore 上监听到的会话缓存（见 wb_browser_ui 连接 cookieAdded）
3) 从 persistentStoragePath 下 Chromium Cookies SQLite 只读拷贝读取（避开文件锁）
4) 当前页 document.cookie 补缺（非 HttpOnly）
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
from typing import Callable


def _parse_cookie_pairs(header: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in (header or "").split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        k, _, v = part.partition("=")
        k = k.strip()
        if k:
            out[k] = v.strip()
    return out


def merge_document_cookie_with_store_header(store_header: str, document_cookie: str) -> str:
    """
    以 CookieStore 聚合结果为主，再并入 document.cookie 中尚未出现的键（非 HttpOnly 等）。
    """
    d = _parse_cookie_pairs(store_header)
    for k, v in _parse_cookie_pairs(document_cookie).items():
        if k not in d:
            d[k] = v
    if not d:
        return ""
    return "; ".join(f"{k}={v}" for k, v in sorted(d.items()))


def cookie_domain_matches_wb(domain: str) -> bool:
    """与 v4/__internal 请求相关的 Cookie 常落在 wildberries.ru 或 wb.ru（短域）。"""
    d = (domain or "").strip().lower().lstrip(".")
    if not d:
        return False
    if "wildberries" in d:
        return True
    if d == "wb.ru" or d.endswith(".wb.ru"):
        return True
    return False


def _cookie_domain_is_wb(domain: str) -> bool:
    return cookie_domain_matches_wb(domain)


def host_key_matches_wb(host_key: str) -> bool:
    """Chromium cookies.host_key 形如 .wildberries.ru / www.wildberries.ru / basket-01.wb.ru"""
    h = (host_key or "").strip().lower().lstrip(".")
    if not h:
        return False
    if "wildberries" in h:
        return True
    if h == "wb.ru" or h.endswith(".wb.ru"):
        return True
    return False


def try_read_wb_cookies_from_profile_sqlite(profile) -> dict[str, str]:
    """
    从 QWebEngineProfile 持久化目录下的 Chromium Network/Cookies 数据库读取 WB 相关行。
    先复制再打开，降低与 QtWebEngine 进程锁库冲突概率。
    若值为 Chromium 加密字段且无法解密，则跳过该行。
    """
    out: dict[str, str] = {}
    if profile is None:
        return out
    try:
        root = profile.persistentStoragePath()
    except Exception:
        return out
    if not root or not os.path.isdir(root):
        return out
    candidates = [
        os.path.join(root, "Default", "Network", "Cookies"),
        os.path.join(root, "Network", "Cookies"),
        os.path.join(root, "Cookies"),
    ]
    db_path = next((p for p in candidates if os.path.isfile(p)), "")
    if not db_path:
        return out
    tmp = ""
    try:
        fd, tmp = tempfile.mkstemp(suffix="_wb_cookies.sqlite")
        os.close(fd)
        shutil.copy2(db_path, tmp)
        conn = sqlite3.connect(tmp)
        try:
            cols = {
                row[1]
                for row in conn.execute("PRAGMA table_info(cookies)").fetchall()
                if row and len(row) > 1
            }
            if not cols:
                return out
            has_enc = "encrypted_value" in cols
            has_val = "value" in cols
            q = "SELECT host_key, name, value" + (", encrypted_value" if has_enc else "") + " FROM cookies"
            for row in conn.execute(q).fetchall():
                if not row or len(row) < 3:
                    continue
                host_key, name, value = row[0], row[1], row[2]
                if not host_key_matches_wb(str(host_key)):
                    continue
                enc = row[3] if has_enc and len(row) > 3 else None
                if isinstance(value, (bytes, bytearray)):
                    val_s = bytes(value).decode("utf-8", errors="replace")
                else:
                    val_s = "" if value is None else str(value)
                if (not val_s.strip()) and enc:
                    # 加密存储且无明文，当前不尝试 OS 级解密
                    continue
                n = str(name).strip() if name is not None else ""
                if n:
                    out[n] = val_s
        finally:
            conn.close()
    except Exception:
        pass
    finally:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
    return out


def merge_wb_cookie_maps(*maps: dict[str, str]) -> dict[str, str]:
    """后传入的 map 覆盖同名 key。"""
    merged: dict[str, str] = {}
    for m in maps:
        if not m:
            continue
        for k, v in m.items():
            if k:
                merged[str(k)] = str(v) if v is not None else ""
    return merged


def schedule_collect_wb_cookie_header(
    profile,
    on_done: Callable[[str], None],
    *,
    timeout_ms: int = 6500,
    page=None,
    session_cookie_cache: dict[str, str] | None = None,
) -> bool:
    """
    启动异步收集：约 timeout_ms 毫秒后从 CookieStore 聚合，再可选合并当前页 document.cookie。
    loadAllCookies 为异步；中间多次 loadAllCookies 以缓解部分 Qt 版本漏发 cookieAdded。
    page: 内嵌 QWebEnginePage，用于 runJavaScript(document.cookie) 与 Store 结果合并。
    session_cookie_cache: 应用启动以来 cookieStore.cookieAdded 累积的 WB 域 Cookie（name->value）。
    返回 False 表示 profile 不可用。
    """
    if profile is None:
        return False
    try:
        from PyQt6.QtCore import QTimer
        from PyQt6.QtNetwork import QNetworkCookie
    except ImportError:
        return False

    store = profile.cookieStore()
    collected: dict[str, str] = {}

    def on_added(cookie: QNetworkCookie) -> None:
        try:
            domain = bytes(cookie.domain()).decode("utf-8", errors="replace").lstrip(".").lower()
        except Exception:
            return
        # domain 为空时多为当前页的 host-only Cookie，内嵌页通常已是 wildberries，一并保留以免被误滤掉
        if domain.strip():
            if not _cookie_domain_is_wb(domain):
                return
        try:
            name = bytes(cookie.name()).decode("latin-1", errors="replace")
            val = bytes(cookie.value()).decode("latin-1", errors="replace")
        except Exception:
            return
        if name:
            collected[name] = val

    def finish() -> None:
        try:
            store.cookieAdded.disconnect(on_added)
        except (TypeError, RuntimeError):
            pass
        disk_map = try_read_wb_cookies_from_profile_sqlite(profile)
        merged_map = merge_wb_cookie_maps(session_cookie_cache, disk_map, collected)
        parts = [f"{k}={v}" for k, v in sorted(merged_map.items())]
        header_store = "; ".join(parts)
        if disk_map:
            print(f"[WB Cookie] SQLite 快照命中 {len(disk_map)} 个键", flush=True)
        if session_cookie_cache:
            print(f"[WB Cookie] 会话缓存 {len(session_cookie_cache)} 个键；合并后 {len(merged_map)} 个键", flush=True)

        def emit_merged(doc_cookie: object) -> None:
            if doc_cookie is None:
                doc_s = ""
            elif isinstance(doc_cookie, str):
                doc_s = doc_cookie
            else:
                doc_s = str(doc_cookie)
            merged = merge_document_cookie_with_store_header(header_store, doc_s)
            on_done(merged)

        if page is not None and hasattr(page, "runJavaScript"):
            try:
                page.runJavaScript("document.cookie || ''", emit_merged)
                return
            except Exception:
                pass
        on_done(header_store)

    store.cookieAdded.connect(on_added)
    store.loadAllCookies()
    # 再延迟触发一次，给磁盘/异步灌库更多时间（Qt 部分版本单次 loadAllCookies 不完整）
    QTimer.singleShot(400, store.loadAllCookies)
    QTimer.singleShot(2000, store.loadAllCookies)
    QTimer.singleShot(timeout_ms, finish)
    return True
