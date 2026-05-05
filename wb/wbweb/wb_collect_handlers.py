# -*- coding: utf-8 -*-
"""
网页「采集wb」HTTP 处理器：列队、运行时控制、日志增量。

这些 handler 跟 wbweb/api_server.py 里的「方法」风格一致，但都接受 (handler) 参数，
由 api_server.py 路由表里的 lambda 转发，方便日后剥离/替换实现。
"""

from __future__ import annotations

import re
import urllib.parse


_CJK_RE = re.compile(r"[㐀-鿿豈-﫿]")


def _import_runtime():
    try:
        from services import wb_collect_runtime as rt
    except ImportError:
        import wb_collect_runtime as rt  # type: ignore
    return rt


def _build_wb_search_url(keyword_ru: str) -> str:
    kw = (keyword_ru or "").strip()
    return "https://www.wildberries.ru/catalog/0/search.aspx?" + urllib.parse.urlencode(
        [("search", kw)], encoding="utf-8", quote_via=urllib.parse.quote
    )


def _translate_zh_to_ru(text: str) -> tuple[str, str]:
    """中文 → 俄文（DeepSeek）；返回 (russian, err)。无中文或翻译失败时俄文返回空串。"""
    s = (text or "").strip()
    if not s:
        return "", "空文本"
    if not _CJK_RE.search(s):
        return s, ""  # 已经是俄文/英文，直接用
    try:
        try:
            from wb_charc_translate import translate_search_query_zh_to_ru_via_deepseek
        except ImportError:
            from wb.wb_charc_translate import translate_search_query_zh_to_ru_via_deepseek
    except Exception as e:
        return "", f"翻译模块不可用：{e}"
    try:
        ru = translate_search_query_zh_to_ru_via_deepseek(s)
    except Exception as e:
        return "", f"翻译异常：{e}"
    ru = (ru or "").strip()
    if not ru:
        return "", "DeepSeek 返回空（请检查 wb_config.json 的 deepseek_api_key 或 WB_SKIP_CHARC_DEEPSEEK）"
    if _CJK_RE.search(ru):
        return "", "DeepSeek 输出仍含中文，已弃用"
    return ru, ""


def handle_wb_collect_enqueue(handler) -> None:
    """POST /api/wb-collect/enqueue
    body: { kind?: "search"|"seller"|"nm_list", page_url?, max_pages?, nm_ids?, keyword? }
    自动启动 worker。
    """
    self = handler
    if not self._ensure_login():
        return
    u = self._get_auth_user()
    if not u:
        self._unauthorized()
        return
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._bad_request("请求体须为 JSON 对象")
        return
    try:
        import wb_db
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return

    kind = str(p.get("kind") or "search").strip().lower()
    page_url = str(p.get("page_url") or "").strip()
    keyword_in = str(p.get("keyword") or "").strip()
    try:
        max_pages = int(p.get("max_pages") or 2)
    except (TypeError, ValueError):
        max_pages = 2
    nm_ids = p.get("nm_ids") if isinstance(p.get("nm_ids"), list) else []

    # 智能识别：page_url 空但 keyword 非空时
    #   1) 看起来像 URL → 当 page_url 用
    #   2) 否则当中文/俄文搜索词，必要时 DeepSeek 翻译
    keyword_display = keyword_in
    translated_ru = ""
    if not page_url and keyword_in:
        low = keyword_in.lower()
        if low.startswith("http://") or low.startswith("https://") or low.startswith("//") or "wildberries.ru" in low:
            page_url = keyword_in if keyword_in.startswith("http") else ("https:" + keyword_in if keyword_in.startswith("//") else "https://" + keyword_in)
            keyword_display = keyword_in[:60]
        else:
            ru, err = _translate_zh_to_ru(keyword_in)
            if not ru:
                self._send_json({"ok": False, "error": err or "翻译失败"}, 400)
                return
            translated_ru = ru
            page_url = _build_wb_search_url(ru)
            keyword_display = (keyword_in + " → " + ru) if keyword_in != ru else ru

    # 兜底：仅给了 URL 没指定 kind，根据 URL 规则判定
    if kind == "search" and page_url and "/seller/" in page_url.lower():
        kind = "seller"

    if kind == "nm_list" and not nm_ids:
        self._bad_request("kind=nm_list 时须提供 nm_ids 数组")
        return
    if kind != "nm_list" and not page_url:
        self._bad_request("缺少 page_url 或 keyword")
        return

    if not keyword_display:
        if kind == "nm_list":
            keyword_display = f"nm_list ({len(nm_ids)})"
        else:
            keyword_display = page_url[:60]

    tid, err = wb_db.wb_collect_task_insert(
        int(u["id"]),
        kind=kind,
        keyword=keyword_display,
        page_url=page_url,
        max_pages=max_pages,
        nm_ids=nm_ids if kind == "nm_list" else None,
    )
    if tid is None:
        self._send_json({"ok": False, "error": err or "写入失败"}, 400)
        return
    rt = _import_runtime()
    rt.start_worker_if_needed(int(u["id"]))
    self._send_json({
        "ok": True,
        "task_id": tid,
        "keyword_ru": translated_ru,
        "page_url": page_url,
    })


def handle_wb_collect_list(handler) -> None:
    """GET /api/wb-collect/queue?limit=200 — 当前用户全部任务（含历史）。"""
    self = handler
    if not self._ensure_login():
        return
    u = self._get_auth_user()
    if not u:
        self._unauthorized()
        return
    try:
        import wb_db
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return
    parsed = urllib.parse.urlparse(self.path)
    qs = urllib.parse.parse_qs(parsed.query or "")
    try:
        lim = int((qs.get("limit") or ["200"])[0])
    except (TypeError, ValueError):
        lim = 200
    tasks = wb_db.wb_collect_task_list(int(u["id"]), limit=lim)
    rt = _import_runtime()
    self._send_json({
        "ok": True,
        "tasks": tasks,
        "runtime": rt.get_runtime_meta(int(u["id"])),
    })


def handle_wb_collect_start(handler) -> None:
    """POST /api/wb-collect/start — 启动 worker（若未在跑），并清掉暂停旗标。"""
    self = handler
    if not self._ensure_login():
        return
    u = self._get_auth_user()
    if not u:
        self._unauthorized()
        return
    rt = _import_runtime()
    rt.set_paused(int(u["id"]), False)
    started = rt.start_worker_if_needed(int(u["id"]))
    self._send_json({"ok": True, "started": started, "runtime": rt.get_runtime_meta(int(u["id"]))})


def handle_wb_collect_pause(handler) -> None:
    """POST /api/wb-collect/pause — 设置暂停旗标，worker 在当前 nm 完成后停住。"""
    self = handler
    if not self._ensure_login():
        return
    u = self._get_auth_user()
    if not u:
        self._unauthorized()
        return
    rt = _import_runtime()
    rt.set_paused(int(u["id"]), True)
    self._send_json({"ok": True, "runtime": rt.get_runtime_meta(int(u["id"]))})


def handle_wb_collect_resume(handler) -> None:
    """POST /api/wb-collect/resume — 清暂停 + 启动 worker。"""
    self = handler
    if not self._ensure_login():
        return
    u = self._get_auth_user()
    if not u:
        self._unauthorized()
        return
    rt = _import_runtime()
    rt.set_paused(int(u["id"]), False)
    rt.start_worker_if_needed(int(u["id"]))
    self._send_json({"ok": True, "runtime": rt.get_runtime_meta(int(u["id"]))})


def handle_wb_collect_clear(handler) -> None:
    """POST /api/wb-collect/clear — 删除当前用户所有 queued 任务（不动 running/done）。"""
    self = handler
    if not self._ensure_login():
        return
    u = self._get_auth_user()
    if not u:
        self._unauthorized()
        return
    try:
        import wb_db
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return
    n = wb_db.wb_collect_task_clear_queued(int(u["id"]))
    self._send_json({"ok": True, "removed": int(n)})


def handle_wb_collect_cancel(handler) -> None:
    """POST /api/wb-collect/cancel JSON {task_id} — 取消单条 queued 任务。"""
    self = handler
    if not self._ensure_login():
        return
    u = self._get_auth_user()
    if not u:
        self._unauthorized()
        return
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._bad_request("请求体须为 JSON 对象")
        return
    try:
        tid = int(p.get("task_id") or 0)
    except (TypeError, ValueError):
        tid = 0
    if tid <= 0:
        self._bad_request("缺少 task_id")
        return
    try:
        import wb_db
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return
    ok = wb_db.wb_collect_task_cancel(int(u["id"]), tid)
    self._send_json({"ok": True, "cancelled": bool(ok)})


def handle_wb_collect_log(handler) -> None:
    """GET /api/wb-collect/log?since=N — 拉取自 seq>since 的日志。"""
    self = handler
    if not self._ensure_login():
        return
    u = self._get_auth_user()
    if not u:
        self._unauthorized()
        return
    parsed = urllib.parse.urlparse(self.path)
    qs = urllib.parse.parse_qs(parsed.query or "")
    try:
        since = int((qs.get("since") or ["0"])[0])
    except (TypeError, ValueError):
        since = 0
    rt = _import_runtime()
    lines, latest = rt.get_log_since(int(u["id"]), since, limit=500)
    self._send_json({
        "ok": True,
        "lines": lines,
        "latest_seq": int(latest),
        "runtime": rt.get_runtime_meta(int(u["id"])),
    })


def handle_translate_zh_ru(handler) -> None:
    """POST /api/translate/zh-ru body: { text }
    DeepSeek 中文搜索词 → 俄文。无中文直接 passthrough。
    给浏览器扩展用：扩展能直拉 v18，但不能用 DeepSeek key（key 仅在后端）。
    """
    self = handler
    if not self._ensure_login():
        return
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._bad_request("请求体须为 JSON 对象")
        return
    text = str(p.get("text") or "").strip()
    if not text:
        self._bad_request("缺少 text")
        return
    ru, err = _translate_zh_to_ru(text)
    if not ru:
        self._send_json({"ok": False, "error": err or "翻译失败"}, 400)
        return
    self._send_json({"ok": True, "ru": ru, "input": text})


def handle_wb_collect_list_only(handler) -> None:
    """POST /api/wb-collect/list-only
    body: { keyword?, page_url?, max_pages? }
    仅做列表阶段（v18/search 用当前用户 Cookie），返回 nm 列表，不入队、不写库。
    给「混合模式」前端用：拿到 nm 列表后，浏览器侧自己 fetch basket card.json。
    """
    self = handler
    if not self._ensure_login():
        return
    u = self._get_auth_user()
    if not u:
        self._unauthorized()
        return
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._bad_request("请求体须为 JSON 对象")
        return
    page_url = str(p.get("page_url") or "").strip()
    keyword_in = str(p.get("keyword") or "").strip()
    try:
        max_pages = int(p.get("max_pages") or 2)
    except (TypeError, ValueError):
        max_pages = 2
    max_pages = max(1, min(20, max_pages))
    translated_ru = ""
    if not page_url and keyword_in:
        low = keyword_in.lower()
        if low.startswith("http://") or low.startswith("https://") or low.startswith("//") or "wildberries.ru" in low:
            page_url = keyword_in if keyword_in.startswith("http") else (
                "https:" + keyword_in if keyword_in.startswith("//") else "https://" + keyword_in
            )
        else:
            ru, err = _translate_zh_to_ru(keyword_in)
            if not ru:
                self._send_json({"ok": False, "error": err or "翻译失败"}, 400)
                return
            translated_ru = ru
            page_url = _build_wb_search_url(ru)
    if not page_url:
        self._bad_request("缺少 page_url 或 keyword")
        return
    try:
        import wb_auth_db
        from config import WbCookieScope
        from wb_v4_http import collect_search_nm_ids_pages
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return
    cookie = wb_auth_db.get_user_wb_cookie(int(u["id"]))
    nm_ids: list[int] = []
    note = ""
    err_msg = ""
    try:
        with WbCookieScope(cookie):
            got, n = collect_search_nm_ids_pages(
                page_url, max_pages=max_pages, timeout_per_page=22.0
            )
            nm_ids = list(got or [])
            note = n or ""
    except Exception as e:
        err_msg = str(e)
    if not nm_ids and err_msg:
        self._send_json({"ok": False, "error": err_msg, "note": note}, 502)
        return
    self._send_json({
        "ok": True,
        "page_url": page_url,
        "keyword_ru": translated_ru,
        "nm_ids": nm_ids,
        "note": note,
    })


def handle_wb_collect_log_append(handler) -> None:
    """POST /api/wb-collect/log/append body: { msg }
    前端混合模式把客户端日志推回服务端日志缓冲，方便统一展示。"""
    self = handler
    if not self._ensure_login():
        return
    u = self._get_auth_user()
    if not u:
        self._unauthorized()
        return
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._bad_request("请求体须为 JSON 对象")
        return
    msg = str(p.get("msg") or "").strip()[:500]
    if not msg:
        self._bad_request("缺少 msg")
        return
    rt = _import_runtime()
    rt._append_log(int(u["id"]), msg)  # 直接追加（_append_log 是 runtime 私有）
    self._send_json({"ok": True})


def handle_wb_collect_log_clear(handler) -> None:
    """POST /api/wb-collect/log/clear — 清空内存日志（不影响 seq 游标）。"""
    self = handler
    if not self._ensure_login():
        return
    u = self._get_auth_user()
    if not u:
        self._unauthorized()
        return
    rt = _import_runtime()
    rt.clear_log(int(u["id"]))
    self._send_json({"ok": True})
