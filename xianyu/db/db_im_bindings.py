# IM：uid 绑定与用户缓存（原 uid_bindings.json、user_info.json 进库）
# im_tab_state 使用 user_settings 表 key='im_tab_state'
from typing import Dict, Any, Optional


def _auth_conn(db):
    conn, cursor, ex = db.get_auth_connection()
    return conn, cursor, ex


def set_all_uid_bindings(db, user_id: int, data: Dict[str, Dict[str, str]]) -> bool:
    """全量替换该用户的 uid 绑定。data 为 { uid: { "label", "custom_name" } }。"""
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "DELETE FROM im_uid_bindings WHERE user_id = ?", (user_id,))
            for uid, v in (data or {}).items():
                uid = (uid or "").strip()
                if not uid or not isinstance(v, dict):
                    continue
                label = (v.get("label") or "").strip()
                custom_name = (v.get("custom_name") or "").strip()
                ex(cursor, "INSERT INTO im_uid_bindings (user_id, uid, label, custom_name) VALUES (?, ?, ?, ?)",
                   (user_id, uid, label, custom_name))
            conn.commit()
            return True
        except Exception:
            if conn:
                conn.rollback()
            return False


def get_uid_bindings(db, user_id: int) -> Dict[str, Dict[str, str]]:
    """返回 { uid: { "label": "用户1", "custom_name": "xxx" } }。"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT uid, label, custom_name FROM im_uid_bindings WHERE user_id = ?", (user_id,))
            out = {}
            for row in (cursor.fetchall() or []):
                uid = (row[0] or "").strip()
                if not uid:
                    continue
                out[uid] = {"label": (row[1] or "").strip(), "custom_name": (row[2] or "").strip()}
            return out
        except Exception:
            return {}


def get_binding_by_uid(db, user_id: int, uid: str) -> Optional[Dict[str, str]]:
    """查单个 uid 的绑定。"""
    uid = (uid or "").strip()
    if not uid:
        return None
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT label, custom_name FROM im_uid_bindings WHERE user_id = ? AND uid = ?", (user_id, uid))
            row = cursor.fetchone()
            if not row:
                return None
            return {"label": (row[0] or "").strip(), "custom_name": (row[1] or "").strip()}
        except Exception:
            return None


def save_uid_binding(db, user_id: int, uid: str, label: str, custom_name: Optional[str] = None) -> bool:
    """保存或更新一条 uid 绑定。"""
    uid = (uid or "").strip()
    label = (label or "").strip()
    if not uid:
        return False
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, """
                INSERT INTO im_uid_bindings (user_id, uid, label, custom_name)
                VALUES (?, ?, ?, ?)
                ON DUPLICATE KEY UPDATE label = VALUES(label), custom_name = VALUES(custom_name)
            """, (user_id, uid, label, (custom_name or "").strip()))
            conn.commit()
            return True
        except Exception:
            if conn:
                conn.rollback()
            return False


def update_uid_binding_custom_name(db, user_id: int, uid: str, custom_name: str) -> bool:
    """仅更新 custom_name（空串表示清除）。"""
    uid = (uid or "").strip()
    if not uid:
        return False
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "UPDATE im_uid_bindings SET custom_name = ? WHERE user_id = ? AND uid = ?", (custom_name or "", user_id, uid))
            conn.commit()
            return True
        except Exception:
            if conn:
                conn.rollback()
            return False


def get_im_user_cache(db, user_id: int, sync_key: str) -> Optional[Dict[str, Any]]:
    """按 user_id + sync_key(tab_0) 取 IM 用户缓存。返回 { uid, nickname, avatar_url, extra_json }。"""
    sync_key = (sync_key or "tab_0").strip() or "tab_0"
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT uid, nickname, avatar_url, extra_json FROM im_user_cache WHERE user_id = ? AND sync_key = ?", (user_id, sync_key))
            row = cursor.fetchone()
            if not row:
                return None
            import json
            out = {"uid": (row[0] or "").strip(), "nickname": (row[1] or "").strip(), "avatar_url": (row[2] or "").strip()}
            if row[3]:
                try:
                    out["extra"] = json.loads(row[3])
                except Exception:
                    out["extra"] = {}
            else:
                out["extra"] = {}
            return out
        except Exception:
            return None


def set_im_user_cache(db, user_id: int, sync_key: str, uid: Optional[str] = None, nickname: Optional[str] = None,
                      avatar_url: Optional[str] = None, extra_json: Optional[dict] = None) -> bool:
    """写入 IM 用户缓存。"""
    sync_key = (sync_key or "tab_0").strip() or "tab_0"
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            import json
            extra_str = json.dumps(extra_json or {}, ensure_ascii=False) if extra_json is not None else None
            ex(cursor, """
                INSERT INTO im_user_cache (user_id, sync_key, uid, nickname, avatar_url, extra_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON DUPLICATE KEY UPDATE
                uid = COALESCE(VALUES(uid), uid), nickname = COALESCE(VALUES(nickname), nickname),
                avatar_url = COALESCE(VALUES(avatar_url), avatar_url), extra_json = COALESCE(VALUES(extra_json), extra_json)
            """, (user_id, sync_key, uid or "", nickname or "", avatar_url or "", extra_str))
            conn.commit()
            return True
        except Exception:
            if conn:
                conn.rollback()
            return False


def clear_im_user_cache_for_user(db, user_id: int) -> bool:
    """清除该用户的全部 IM 店铺标签缓存（昵称/头像等），用于「关闭全部店铺」后下次添加店铺时不再恢复旧标签名。"""
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "DELETE FROM im_user_cache WHERE user_id = ?", (user_id,))
            conn.commit()
            return True
        except Exception:
            if conn:
                conn.rollback()
            return False


def delete_im_user_cache_tab(db, user_id: int, sync_key: str) -> bool:
    """删除单个标签槽位的 IM 缓存（关闭该标签时调用，避免下次新开标签读到旧昵称/uid）。"""
    sync_key = (sync_key or "tab_0").strip() or "tab_0"
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "DELETE FROM im_user_cache WHERE user_id = ? AND sync_key = ?", (user_id, sync_key))
            conn.commit()
            return True
        except Exception:
            if conn:
                conn.rollback()
            return False


def get_im_tab_state_from_user_settings(db, user_id: int) -> Optional[str]:
    """从 user_settings 读 im_tab_state JSON 字符串。"""
    from .db_users import get_user_setting
    row = get_user_setting(db, user_id, "im_tab_state")
    return row.get("value") if row else None


def set_im_tab_state_to_user_settings(db, user_id: int, state_json: str) -> bool:
    """写入 user_settings im_tab_state。"""
    from .db_users import set_user_setting
    return set_user_setting(db, user_id, "im_tab_state", state_json)
