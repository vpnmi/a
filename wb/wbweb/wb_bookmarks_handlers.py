# -*- coding: utf-8 -*-
"""桌面浏览器收藏夹的 HTTP 处理器（按当前登录账号同步）。

API（沿用代码库 *POST */delete* 风格，避免另写 do_DELETE 路由）：
- GET  /api/user/bookmarks                  -> { ok, bookmarks: [...] }
- POST /api/user/bookmarks       {url,title}-> { ok, id }
- POST /api/user/bookmarks/delete{id}       -> { ok }
"""
from __future__ import annotations


def handle_bookmarks_get(handler) -> None:
    """GET /api/user/bookmarks — 列出当前用户全部收藏。"""
    self = handler
    if not self._ensure_login():
        return
    import wb_auth_db

    u = self._get_auth_user()
    uid = int(u["id"])
    arr = wb_auth_db.list_user_bookmarks(uid)
    self._json_ok(bookmarks=arr)


def handle_bookmarks_post(handler) -> None:
    """POST /api/user/bookmarks {url, title?} — 新增收藏；同 URL 去重。"""
    self = handler
    if not self._ensure_login():
        return
    import wb_auth_db

    p = self._read_json_body()
    if not isinstance(p, dict):
        p = {}
    url = str(p.get("url") or "").strip()
    title = str(p.get("title") or "").strip()
    if not url:
        self._bad_request("缺少 url")
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    ok, msg, new_id = wb_auth_db.add_user_bookmark(uid, url, title)
    if not ok:
        self._bad_request(msg or "添加收藏失败")
        return
    self._json_ok(id=int(new_id), msg=msg)


def handle_bookmarks_update(handler) -> None:
    """POST /api/user/bookmarks/update {id, title?, url?} — 更新当前用户的某条收藏。
    title / url 任一缺省就保持原值；两者都缺省则视为 no-op。"""
    self = handler
    if not self._ensure_login():
        return
    import wb_auth_db

    p = self._read_json_body()
    if not isinstance(p, dict):
        p = {}
    try:
        bid = int(p.get("id") or 0)
    except Exception:
        bid = 0
    if bid <= 0:
        self._bad_request("缺少 id")
        return
    title = p.get("title") if "title" in p else None
    url = p.get("url") if "url" in p else None
    u = self._get_auth_user()
    uid = int(u["id"])
    ok, msg = wb_auth_db.update_user_bookmark(uid, bid, title=title, url=url)
    if not ok:
        self._bad_request(msg or "更新失败")
        return
    self._json_ok()


def handle_bookmarks_delete(handler) -> None:
    """POST /api/user/bookmarks/delete {id} — 删除当前用户的指定收藏。"""
    self = handler
    if not self._ensure_login():
        return
    import wb_auth_db

    p = self._read_json_body()
    if not isinstance(p, dict):
        p = {}
    try:
        bid = int(p.get("id") or 0)
    except Exception:
        bid = 0
    if bid <= 0:
        self._bad_request("缺少 id")
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    ok, msg = wb_auth_db.delete_user_bookmark(uid, bid)
    if not ok:
        self._bad_request(msg or "删除失败")
        return
    self._json_ok()
