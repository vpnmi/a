# 登录态：原 current_user.json 进库，按 device_identifier 区分设备
from typing import Optional, Dict, Any


def _auth_conn(db):
    conn, cursor, ex = db.get_auth_connection()
    return conn, cursor, ex


def get_current_user_from_db(db, device_identifier: str) -> Optional[Dict[str, Any]]:
    """按设备标识查当前登录用户。返回 { user_id, username, role?, parent_user_id? } 或 None。"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT user_id, username, role, parent_user_id FROM user_sessions WHERE device_identifier = ?", (device_identifier,))
            row = cursor.fetchone()
            if not row:
                return None
            out = {"user_id": int(row[0]), "username": (row[1] or "").strip()}
            if row[2] is not None:
                out["role"] = row[2]
            if row[3] is not None:
                out["parent_user_id"] = int(row[3])
            return out
        except Exception:
            return None


def set_current_user_in_db(db, device_identifier: str, user_id: int, username: str,
                           role: Optional[str] = None, parent_user_id: Optional[int] = None) -> bool:
    """保存当前设备登录用户（upsert）。"""
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, """
                INSERT INTO user_sessions (device_identifier, user_id, username, role, parent_user_id)
                VALUES (?, ?, ?, ?, ?)
                ON DUPLICATE KEY UPDATE user_id = VALUES(user_id), username = VALUES(username),
                role = VALUES(role), parent_user_id = VALUES(parent_user_id)
            """, (device_identifier, user_id, username, role or "", parent_user_id))
            conn.commit()
            return True
        except Exception:
            if conn:
                conn.rollback()
            return False


def clear_current_user_in_db(db, device_identifier: str) -> bool:
    """清除当前设备登录态。"""
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "DELETE FROM user_sessions WHERE device_identifier = ?", (device_identifier,))
            conn.commit()
            return True
        except Exception:
            if conn:
                conn.rollback()
            return False
