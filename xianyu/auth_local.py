#!/usr/bin/env python3
"""
当前用户登录态：优先读写在库（user_sessions 表），无则回退到本地 .browser_data/current_user.json 并回写库。
"""

import os
import sys
import json
from typing import Optional, Dict, Any

_data_dir = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
_CURRENT_USER_FILE = os.path.join(_data_dir, ".browser_data", "current_user.json")

# 内存缓存：登录后 uid、visible_unbs 常驻内存，非触发不查库
_cached_user: Optional[Dict[str, Any]] = None
_cached_visible_unbs: Optional[set] = None
_cached_visible_unbs_user_id: Optional[int] = None


def _get_from_file() -> Optional[Dict[str, Any]]:
    path = _CURRENT_USER_FILE
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return None
        user_id = data.get("user_id")
        username = (data.get("username") or "").strip()
        if user_id is not None and username:
            out = {"user_id": int(user_id), "username": username}
            if "role" in data:
                out["role"] = data["role"]
            if "parent_user_id" in data:
                out["parent_user_id"] = data["parent_user_id"]
            return out
        return None
    except Exception:
        return None


def _load_and_cache_visible_unbs(u: Dict[str, Any]) -> None:
    """登录/切换用户时加载可见店铺到内存，供 _update_im_tab_visibility 使用，不轮询查库。"""
    global _cached_visible_unbs, _cached_visible_unbs_user_id
    if not u or u.get("user_id") is None:
        _cached_visible_unbs = set()
        _cached_visible_unbs_user_id = None
        return
    try:
        from db import db_manager
        uid = u["user_id"]
        role = (str((u.get("role") or "")).strip().lower() or "user")
        parent = u.get("parent_user_id")
        shops = db_manager.get_visible_shops_with_nickname(uid, role, parent) or []
        unbs = {(s.get("unb") or "").strip() for s in shops if (s.get("unb") or "").strip()}
        _cached_visible_unbs = unbs
        _cached_visible_unbs_user_id = uid
    except Exception:
        _cached_visible_unbs = set()
        _cached_visible_unbs_user_id = u.get("user_id")


def get_visible_unbs() -> set:
    """返回当前用户可见店铺 unb 集合，仅读内存，不查库。"""
    global _cached_visible_unbs, _cached_visible_unbs_user_id
    u = get_current_user()
    if not u or u.get("user_id") != _cached_visible_unbs_user_id:
        return set()
    return _cached_visible_unbs or set()


def set_visible_unbs_from_shops(shops: list, user_id: Optional[int] = None) -> None:
    """用已查到的店铺列表更新可见 unb 缓存，避免重复查库。"""
    global _cached_visible_unbs, _cached_visible_unbs_user_id
    if user_id is None and shops:
        uids = list(dict.fromkeys(s.get("user_id") for s in shops if s.get("user_id") is not None))
        user_id = uids[0] if len(uids) == 1 else None
    if user_id is not None:
        unbs = {(s.get("unb") or "").strip() for s in (shops or []) if (s.get("unb") or "").strip()}
        _cached_visible_unbs = unbs
        _cached_visible_unbs_user_id = user_id
    else:
        _cached_visible_unbs = set()
        _cached_visible_unbs_user_id = None


def refresh_visible_unbs() -> None:
    """显式刷新可见店铺（如用户添加新店铺后调用），触发一次查库。"""
    u = get_current_user()
    if u:
        _load_and_cache_visible_unbs(u)


def _refresh_role_from_db(u: Dict[str, Any]) -> Dict[str, Any]:
    """从数据库刷新 role、parent_user_id，确保升级为超管后立即生效（桌面端店铺列表等）。"""
    try:
        from db import db_manager
        fresh = db_manager.get_user_by_id(u.get("user_id"))
        if fresh:
            u = dict(u)
            u["role"] = (fresh.get("role") or "").strip() or "user"
            u["parent_user_id"] = fresh.get("parent_user_id")
    except Exception:
        pass
    return u


def get_current_user() -> Optional[Dict[str, Any]]:
    """读取当前登录用户，无则返回 None。优先内存缓存（不查库），缓存未命中时从库/文件加载并写入缓存。"""
    global _cached_user
    if _cached_user is not None:
        return _cached_user
    try:
        from db import db_manager
        did = db_manager.get_device_identifier()
        u = db_manager.get_current_user_from_db(did)
        if u:
            u = _refresh_role_from_db(u)
            _cached_user = u
            _load_and_cache_visible_unbs(u)
            return u
        u = _get_from_file()
        if u:
            db_manager.set_current_user_in_db(
                did, u["user_id"], u["username"],
                u.get("role"), u.get("parent_user_id")
            )
            u = _refresh_role_from_db(u)
            _cached_user = u
            _load_and_cache_visible_unbs(u)
            return u
        return None
    except Exception:
        u = _get_from_file()
        if u:
            u = _refresh_role_from_db(u)
            _cached_user = u
            _load_and_cache_visible_unbs(u)
        return u


def get_current_username() -> str:
    """当前软件登录用户名（启动软件时登录的账号），未登录返回空字符串。用于采集人/采集账号。"""
    u = get_current_user()
    return (str(u.get("username") or "").strip())[:128] if u else ""


def set_current_user(user_id: int, username: str, role: Optional[str] = None, parent_user_id: Optional[int] = None) -> None:
    """保存当前登录用户。写库为主，并写本地文件兜底，同时更新内存缓存。登录时一次性加载 visible_unbs，非触发不查库。"""
    global _cached_user
    _cached_user = {"user_id": user_id, "username": username}
    if role is not None:
        _cached_user["role"] = role
    if parent_user_id is not None:
        _cached_user["parent_user_id"] = parent_user_id
    _load_and_cache_visible_unbs(_cached_user)
    try:
        from db import db_manager
        did = db_manager.get_device_identifier()
        db_manager.set_current_user_in_db(did, user_id, username, role, parent_user_id)
    except Exception:
        pass
    path = _CURRENT_USER_FILE
    if path:
        try:
            os.makedirs(os.path.dirname(path), mode=0o755, exist_ok=True)
            data = {"user_id": user_id, "username": username}
            if role is not None:
                data["role"] = role
            if parent_user_id is not None:
                data["parent_user_id"] = parent_user_id
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=0)
        except Exception:
            pass


def clear_current_user() -> None:
    """清除当前用户（退出登录时调用）。清库并删本地文件，同时清空内存缓存。"""
    global _cached_user, _cached_visible_unbs, _cached_visible_unbs_user_id
    _cached_user = None
    _cached_visible_unbs = None
    _cached_visible_unbs_user_id = None
    try:
        from db import db_manager
        did = db_manager.get_device_identifier()
        db_manager.clear_current_user_in_db(did)
    except Exception:
        pass
    if _CURRENT_USER_FILE and os.path.isfile(_CURRENT_USER_FILE):
        try:
            os.remove(_CURRENT_USER_FILE)
        except Exception:
            pass
