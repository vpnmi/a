# 发布失败原因：原 publish_fail_reasons.json 进库
from typing import Dict


def _auth_conn(db):
    conn, cursor, ex = db.get_auth_connection()
    return conn, cursor, ex


def get_all_publish_fail_reasons(db) -> Dict[str, str]:
    """返回 { fail_key: reason }。"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT fail_key, reason FROM publish_fail_reasons")
            return {str(row[0]): (row[1] or "") for row in cursor.fetchall() or []}
        except Exception:
            return {}


def get_publish_fail_reasons_by_keys(db, keys: list) -> Dict[str, str]:
    """根据 fail_key 列表查询失败原因，返回 { fail_key: reason }。"""
    if not keys:
        return {}
    seen = set()
    unique_keys = []
    for k in keys:
        if k and k not in seen:
            seen.add(k)
            unique_keys.append(k)
    if not unique_keys:
        return {}
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            placeholders = ",".join(["?"] * len(unique_keys))
            ex(cursor, f"SELECT fail_key, reason FROM publish_fail_reasons WHERE fail_key IN ({placeholders})", tuple(unique_keys))
            return {str(row[0]): (row[1] or "") for row in cursor.fetchall() or []}
        except Exception:
            return {}


_BATCH_SIZE = 50  # 每批最多插入行数，减少 SQL 执行次数与日志条数


def set_publish_fail_reasons(db, reasons: Dict[str, str]) -> bool:
    """合并写入失败原因（存在则更新）。reasons 为 { fail_key: reason }。批量 INSERT，避免逐条执行导致日志刷屏。"""
    if not reasons:
        return True
    rows = []
    for k, v in reasons.items():
        k = (k or "").strip()
        v = (v or "").strip()
        if k:
            rows.append((k, v))
    if not rows:
        return True
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            for i in range(0, len(rows), _BATCH_SIZE):
                chunk = rows[i : i + _BATCH_SIZE]
                placeholders = ", ".join(["(?, ?)"] * len(chunk))
                sql = "INSERT INTO publish_fail_reasons (fail_key, reason) VALUES %s ON DUPLICATE KEY UPDATE reason = VALUES(reason)" % placeholders
                params = tuple(x for row in chunk for x in row)
                ex(cursor, sql, params)
            conn.commit()
            return True
        except Exception:
            if conn:
                conn.rollback()
            return False
