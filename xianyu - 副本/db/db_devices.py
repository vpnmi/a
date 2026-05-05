# 设备表：程序启动上报，管理员分配给用户；走 auth 连接（必须放远程）
import hashlib
import platform
import uuid
from typing import List, Dict, Any, Optional
from loguru import logger


def _device_identifier():
    """与 db_manager._report_current_device 一致，用于查询本机设备。"""
    device_name = (platform.node() or "unknown").strip() or "unknown"
    raw = (device_name + "_" + str(uuid.getnode())).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:64]


def get_current_device(db) -> Optional[Dict[str, Any]]:
    """根据本机 device_identifier 查询设备记录，用于「本机」展示与绑定。"""
    ident = _device_identifier()
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, '''
                SELECT id, device_name, device_identifier, user_id, status, remark, created_at, updated_at
                FROM devices WHERE device_identifier = ?
            ''', (ident,))
            row = cursor.fetchone()
            if not row:
                return None
            cols = [d[0] for d in cursor.description]
            return dict(zip(cols, row))
        except Exception as e:
            logger.error("查询本机设备失败: %s", e)
            return None


def _auth_conn(db):
    conn, cursor, ex = db.get_auth_connection()
    return conn, cursor, ex


def upsert_device(db, device_name: str, device_identifier: str, remark: str = "") -> Optional[int]:
    """按 device_identifier 存在则更新 device_name/updated_at，否则插入。返回设备 id。"""
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT id FROM devices WHERE device_identifier = ?", (device_identifier,))
            row = cursor.fetchone()
            if row:
                ex(cursor,
                   "UPDATE devices SET device_name = ?, remark = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                   (device_name, remark if remark is not None else "", row[0]))
                conn.commit()
                return row[0]
            ex(cursor, '''
                INSERT INTO devices (device_name, device_identifier, status, remark)
                VALUES (?, ?, 'unassigned', ?)
            ''', (device_name, device_identifier, remark or ""))
            conn.commit()
            return cursor.lastrowid
        except Exception as e:
            logger.error("设备上报失败: %s", e, exc_info=True)
            if conn is not None:
                conn.rollback()
            return None


def get_device_by_id(db, device_id: int) -> Optional[Dict[str, Any]]:
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, '''
                SELECT id, device_name, device_identifier, user_id, status, remark, created_at, updated_at
                FROM devices WHERE id = ?
            ''', (device_id,))
            row = cursor.fetchone()
            if not row:
                return None
            cols = [d[0] for d in cursor.description]
            return dict(zip(cols, row))
        except Exception as e:
            logger.error("查询设备失败: %s", e)
            return None


def get_devices_by_ids(db, device_ids: List[int]) -> Dict[int, Dict[str, Any]]:
    """批量根据设备 id 获取设备信息，返回 id -> 设备字典。空列表或重复 id 只查一次。"""
    if not device_ids:
        return {}
    ids = list(dict.fromkeys(int(x) for x in device_ids if x is not None))
    if not ids:
        return {}
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            placeholders = ",".join("?" for _ in ids)
            ex(cursor, '''
                SELECT id, device_name, device_identifier, user_id, status, remark, created_at, updated_at
                FROM devices WHERE id IN (''' + placeholders + ''')
            ''', tuple(ids))
            rows = cursor.fetchall()
            cols = [d[0] for d in cursor.description]
            return {row[0]: dict(zip(cols, row)) for row in rows}
        except Exception as e:
            logger.error("批量查询设备失败: %s", e)
            return {}


def list_all_devices(db) -> List[Dict[str, Any]]:
    """后台管理用：全部设备。"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, '''
                SELECT id, device_name, device_identifier, user_id, status, remark, created_at, updated_at
                FROM devices ORDER BY id ASC
            ''')
            rows = cursor.fetchall()
            cols = [d[0] for d in cursor.description]
            return [dict(zip(cols, row)) for row in rows]
        except Exception as e:
            logger.error("列表设备失败: %s", e)
            return []


def list_devices_for_user(db, user_id: int) -> List[Dict[str, Any]]:
    """某用户可见的设备（已分配给该用户的）。"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, '''
                SELECT id, device_name, device_identifier, user_id, status, remark, created_at, updated_at
                FROM devices WHERE user_id = ? ORDER BY id ASC
            ''', (user_id,))
            rows = cursor.fetchall()
            cols = [d[0] for d in cursor.description]
            return [dict(zip(cols, row)) for row in rows]
        except Exception as e:
            logger.error("列表用户设备失败: %s", e)
            return []


def assign_device_to_user(db, device_id: int, user_id: Optional[int]) -> bool:
    """将设备分配给用户（user_id 为 None 表示取消分配，status 改为 unassigned）。"""
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            if user_id is None:
                ex(cursor, "UPDATE devices SET user_id = NULL, status = 'unassigned', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (device_id,))
            else:
                ex(cursor, "UPDATE devices SET user_id = ?, status = 'assigned', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (user_id, device_id))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            logger.error("分配设备失败: %s", e)
            if conn is not None:
                conn.rollback()
            return False
