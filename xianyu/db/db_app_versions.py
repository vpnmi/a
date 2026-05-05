# 应用版本发布表：版本列表，每版本可设强制升级或仅提示下载

from typing import List, Dict, Optional, Any
from loguru import logger


def _auth_conn(db):
    return db.get_auth_connection()


def _parse_version(s: str) -> tuple:
    """将版本字符串转为可比较的元组，如 '1.0.1' -> (1, 0, 1)。"""
    if not s or not isinstance(s, str):
        return (0, 0, 0)
    parts = (s.strip().split("-")[0].split("."))[:4]
    out = []
    for p in parts:
        p = "".join(c for c in p if c.isdigit())
        out.append(int(p) if p else 0)
    while len(out) < 3:
        out.append(0)
    return tuple(out[:3])


def list_app_versions(db) -> List[Dict[str, Any]]:
    """获取所有版本记录，按 id 倒序（新在前）。列名统一小写，id 按列名取并转为 int，避免驱动返回 ID/顺序导致误用。"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT id, version, download_url, force_upgrade, description, created_at FROM app_versions ORDER BY id DESC")
            rows = cursor.fetchall()
            cols = [str(d[0]).lower() if d[0] is not None else "" for d in cursor.description]
            # SELECT 第一列就是 id，列名找不到时用第 0 列，和读取一致、删除时用同一 id
            id_idx = next((i for i, c in enumerate(cols) if c == "id"), 0)
            out = []
            for row in rows:
                d = dict(zip(cols, row))
                if id_idx < len(row) and row[id_idx] is not None:
                    try:
                        d["id"] = int(row[id_idx])
                    except (TypeError, ValueError):
                        d["id"] = None
                else:
                    d["id"] = None
                out.append(d)
            return out
        except Exception as e:
            logger.error("list_app_versions 失败: %s", e)
            return []


def add_app_version(db, version: str, download_url: str = "", force_upgrade: int = 0, description: str = "") -> Optional[int]:
    """新增一条版本记录。返回新 id，失败返回 None。"""
    version = (version or "").strip()
    if not version:
        return None
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "INSERT INTO app_versions (version, download_url, force_upgrade, description) VALUES (?, ?, ?, ?)",
               (version, (download_url or "").strip(), 1 if force_upgrade else 0, (description or "").strip()))
            conn.commit()
            cursor.execute("SELECT LAST_INSERT_ID()")
            row = cursor.fetchone()
            return int(row[0]) if row else None
        except Exception as e:
            logger.error("add_app_version 失败: %s", e)
            if conn is not None:
                conn.rollback()
            return None


def update_app_version(db, id: int, version: str, download_url: str = "", force_upgrade: int = 0, description: str = "") -> bool:
    """更新指定 id 的版本记录。"""
    version = (version or "").strip()
    if not version:
        return False
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "UPDATE app_versions SET version = ?, download_url = ?, force_upgrade = ?, description = ? WHERE id = ?",
               (version, (download_url or "").strip(), 1 if force_upgrade else 0, (description or "").strip(), id))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            logger.error("update_app_version 失败: %s", e)
            if conn is not None:
                conn.rollback()
            return False


def delete_app_version(db, id: int) -> bool:
    """删除指定 id 的版本记录。id 必须大于 0，否则不执行并返回 False。"""
    if id is None or (isinstance(id, int) and id <= 0):
        logger.warning("delete_app_version 跳过：id=%s 无效（须 > 0）", id)
        return False
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "DELETE FROM app_versions WHERE id = ?", (int(id),))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            logger.error("delete_app_version 失败: %s", e)
            if conn is not None:
                conn.rollback()
            return False


def get_app_version_by_version(db, version: str) -> Optional[Dict[str, Any]]:
    """按版本号查 app_versions 表的一条记录，用于获取该版本的升级策略（force_upgrade、download_url 等）。与下方「升级策略」UI 关联。"""
    version = (version or "").strip()
    if not version:
        return None
    all_rows = list_app_versions(db)
    for r in all_rows:
        v = (r.get("version") or "").strip()
        if v == version:
            return r
    return None


def get_latest_newer_than(db, current_version: str) -> Optional[Dict[str, Any]]:
    """
    在版本列表中找出所有「大于 current_version」的版本，取其中版本号最大的一条返回。
    用于客户端：若返回非空，则弹窗提醒；根据 force_upgrade 决定强制升级或仅提示下载。
    """
    current = _parse_version(current_version)
    all_rows = list_app_versions(db)
    newer = []
    for r in all_rows:
        v = (r.get("version") or "").strip()
        if not v:
            continue
        t = _parse_version(v)
        if t > current:
            newer.append((t, r))
    if not newer:
        return None
    newer.sort(key=lambda x: x[0], reverse=True)
    return newer[0][1]
