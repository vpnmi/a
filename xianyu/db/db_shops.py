# 店铺表：由 db_manager 委托调用
from typing import List, Dict, Optional, Any
from loguru import logger


def _conn_cursor_ex(db):
    """必须放远程：获取连接、游标与统一执行函数。"""
    conn, cursor, ex = db.get_auth_connection()
    return conn, cursor, ex


def insert_shop(db, user_id: int, unb: str, nickname: str = "", avatar_url: str = "",
                remark: str = "", is_default: bool = False, cookie_id: Optional[str] = None,
                sync_key: Optional[str] = None, device_id: Optional[int] = None) -> Optional[int]:
    """新增或更新店铺。unb 全局唯一：若已存在则更新归属到当前 user（后写入覆盖），否则插入。返回 shop id 或 None。"""
    unb = (unb or "").strip()
    if not unb:
        return None
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _conn_cursor_ex(db)
            ex(cursor, "SELECT id FROM shops WHERE unb = ? LIMIT 1", (unb,))
            row = cursor.fetchone()
            if row:
                sid = row[0]
                ex(cursor, "SELECT COALESCE(MAX(shop_no), 0) + 1 FROM shops WHERE user_id = ?", (user_id,))
                next_no = cursor.fetchone()[0]
                sk = (sync_key or "").strip() or ("tab_%d" % next_no)
                ex(cursor, '''
                    UPDATE shops SET user_id = ?, nickname = ?, avatar_url = ?, remark = ?, is_default = ?, cookie_id = ?, shop_no = ?, sync_key = ?, device_id = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE unb = ?
                ''', (user_id, (nickname or "").strip(), (avatar_url or "").strip(), (remark or "").strip(),
                      1 if is_default else 0, (cookie_id or "").strip() or None, next_no, sk, device_id, unb))
                conn.commit()
                if is_default:
                    _clear_default_except(db, user_id, sid)
                logger.info("店铺更新归属: user_id=%s unb=%s shop_id=%s shop_no=%s", user_id, unb, sid, next_no)
                return sid
            ex(cursor, "SELECT COALESCE(MAX(shop_no), 0) + 1 FROM shops WHERE user_id = ?", (user_id,))
            next_no = cursor.fetchone()[0]
            sk = (sync_key or "").strip() or ("tab_%d" % next_no)
            ex(cursor, '''
                INSERT INTO shops (user_id, unb, nickname, avatar_url, remark, is_default, cookie_id, shop_no, sync_key, device_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (user_id, unb, (nickname or "").strip(), (avatar_url or "").strip(),
                  (remark or "").strip(), 1 if is_default else 0, (cookie_id or "").strip() or None, next_no, sk, device_id))
            conn.commit()
            sid = cursor.lastrowid
            if is_default:
                _clear_default_except(db, user_id, sid)
            logger.info("店铺新增: user_id=%s unb=%s shop_id=%s shop_no=%s sync_key=%s", user_id, unb, sid, next_no, sk)
            return sid
        except Exception as e:
            logger.error("店铺新增/更新失败: %s", e, exc_info=True)
            if conn is not None:
                conn.rollback()
            return None


def get_shops_by_user_id(db, user_id: int) -> List[Dict[str, Any]]:
    """按用户 ID 查询名下所有店铺，按 shop_no 升序（保证 001/002 稳定），其次 is_default 降序、id 升序。"""
    with db.lock:
        try:
            conn, cursor, ex = _conn_cursor_ex(db)
            ex(cursor, '''
                SELECT id, user_id, unb, nickname, avatar_url, remark, is_default, cookie_id, created_at, updated_at, shop_no, sync_key, device_id
                FROM shops WHERE user_id = ?
                ORDER BY COALESCE(shop_no, 999) ASC, is_default DESC, id ASC
            ''', (user_id,))
            rows = cursor.fetchall()
            cols = [d[0] for d in cursor.description]
            return [dict(zip(cols, row)) for row in rows]
        except Exception as e:
            logger.error("查询店铺列表失败: %s", e, exc_info=True)
            return []


def get_all_shops(db) -> List[Dict[str, Any]]:
    """查询全部店铺（超管多账号管理用），按 user_id、shop_no、id 排序；每条含 user_id，用于准确显示用户归属。"""
    with db.lock:
        try:
            conn, cursor, ex = _conn_cursor_ex(db)
            ex(cursor, '''
                SELECT id, user_id, unb, nickname, avatar_url, remark, is_default, cookie_id, created_at, updated_at, shop_no, sync_key, device_id
                FROM shops
                ORDER BY user_id ASC, COALESCE(shop_no, 999) ASC, is_default DESC, id ASC
            ''')
            rows = cursor.fetchall()
            cols = [d[0] for d in cursor.description]
            return [dict(zip(cols, row)) for row in rows]
        except Exception as e:
            logger.error("查询全部店铺失败: %s", e, exc_info=True)
            return []


def shop_has_device_bind(db, unb: str) -> bool:
    """该 unb 是否在店铺表中有绑定设备（device_id 非空），用于无 Redis 时判断「店铺可能在某设备在线」的兜底。"""
    unb = (unb or "").strip()
    if not unb:
        return False
    with db.lock:
        try:
            conn, cursor, ex = _conn_cursor_ex(db)
            ex(cursor, "SELECT 1 FROM shops WHERE unb = ? AND device_id IS NOT NULL LIMIT 1", (unb,))
            return cursor.fetchone() is not None
        except Exception:
            return False


def get_user_id_by_unb(db, unb: str) -> Optional[int]:
    """按店铺 unb 查归属用户 id，用于同步订单时只下发到该用户账号下的连接。unb 全局唯一。"""
    unb = (unb or "").strip()
    if not unb:
        return None
    with db.lock:
        try:
            conn, cursor, ex = _conn_cursor_ex(db)
            ex(cursor, "SELECT user_id FROM shops WHERE unb = ? LIMIT 1", (unb,))
            row = cursor.fetchone()
            return int(row[0]) if row and row[0] is not None else None
        except Exception as e:
            logger.debug("get_user_id_by_unb 失败: %s", e)
            return None


def get_shop_nickname_by_unb(db, user_id: int, unb: str) -> str:
    """按 unb(店铺 uid) 从店铺表查昵称，用于发布/关联店铺显示。unb 全局唯一，不按 user_id 过滤。"""
    unb = (unb or "").strip()
    if not unb:
        return ""
    with db.lock:
        try:
            conn, cursor, ex = _conn_cursor_ex(db)
            ex(cursor, "SELECT nickname FROM shops WHERE unb = ? LIMIT 1", (unb,))
            row = cursor.fetchone()
            return (row[0] or "").strip() if row else ""
        except Exception as e:
            logger.debug("按 unb 查店铺昵称失败: %s", e)
            return ""


def update_shop_nickname_by_unb(db, user_id: int, unb: str, nickname: str) -> bool:
    """按 unb 更新店铺昵称（unb 全局唯一，直接更新）。若该 unb 尚无店铺行则插入一条。"""
    unb = (unb or "").strip()
    nickname = (nickname or "").strip()
    if not unb or user_id is None:
        return False
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _conn_cursor_ex(db)
            ex(cursor, "UPDATE shops SET nickname = ?, updated_at = CURRENT_TIMESTAMP WHERE unb = ?", (nickname, unb))
            if cursor.rowcount > 0:
                conn.commit()
                return True
            ex(cursor, "SELECT COALESCE(MAX(shop_no), 0) + 1 FROM shops WHERE user_id = ?", (user_id,))
            next_no = cursor.fetchone()[0]
            sk = "tab_%d" % next_no
            ex(cursor, "INSERT INTO shops (user_id, unb, nickname, is_default, shop_no, sync_key) VALUES (?, ?, ?, 0, ?, ?)",
               (user_id, unb, nickname, next_no, sk))
            conn.commit()
            return True
        except Exception as e:
            logger.debug("update_shop_nickname_by_unb 失败: %s", str(e))
            if conn is not None:
                conn.rollback()
            return False


def get_shops_unb_to_nickname(db, user_id: int) -> Dict[str, str]:
    """按用户 ID 查询名下所有店铺，返回 unb -> nickname 映射，供关联店铺列等使用（以数据库店铺表为准）。"""
    shops = get_shops_by_user_id(db, user_id)
    out = {}
    for s in (shops or []):
        uid = (s.get("unb") or "").strip()
        if uid:
            out[uid] = (s.get("nickname") or "").strip() or uid
    return out


def update_shop(db, shop_id: int, user_id: int, **kwargs) -> bool:
    """更新店铺字段（nickname, avatar_url, remark, is_default, cookie_id, unb, device_id, sync_key）。仅允许改本 user 的店铺。"""
    allowed = {"nickname", "avatar_url", "remark", "is_default", "cookie_id", "unb", "device_id", "sync_key"}
    updates = {k: v for k, v in kwargs.items() if k in allowed}
    if not updates:
        return True
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _conn_cursor_ex(db)
            set_clause = ", ".join("%s = ?" % k for k in updates)
            params = list(updates.values()) + [shop_id, user_id]
            ex(cursor,
                "UPDATE shops SET %s, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?" % set_clause,
                tuple(params))
            conn.commit()
            if kwargs.get("is_default"):
                _clear_default_except(db, user_id, shop_id)
            return cursor.rowcount > 0
        except Exception as e:
            logger.error("更新店铺失败: %s", e)
            if conn is not None:
                conn.rollback()
            return False


def get_visible_shop_uids(db, user_id: int, role: Optional[str] = None, parent_user_id: Optional[int] = None) -> List[str]:
    """按「上级拥下级权、同级不越权」返回当前用户可见的店铺 unb 列表。超管全量。role 大小写不敏感。"""
    role = (str(role or "").strip().lower() or "user")
    with db.lock:
        try:
            conn, cursor, ex = _conn_cursor_ex(db)
            unb_set = set()
            if role == "super_admin":
                ex(cursor, "SELECT DISTINCT unb FROM shops WHERE unb IS NOT NULL AND unb != ''")
                unb_set |= {(r[0] or "").strip() for r in cursor.fetchall() if r and (r[0] or "").strip()}
            elif role == "agent":
                from .db_users import get_subordinate_user_ids
                ids = get_subordinate_user_ids(db, user_id)
                if not ids:
                    ids = [user_id]
                placeholders = ",".join("?" for _ in ids)
                ex(cursor, f"SELECT DISTINCT unb FROM shops WHERE user_id IN ({placeholders}) AND unb IS NOT NULL AND unb != ''", tuple(ids))
                unb_set |= {(r[0] or "").strip() for r in cursor.fetchall() if r and (r[0] or "").strip()}
            else:
                ex(cursor, "SELECT DISTINCT unb FROM shops WHERE user_id = ? AND unb IS NOT NULL AND unb != ''", (user_id,))
                unb_set |= {(r[0] or "").strip() for r in cursor.fetchall() if r and (r[0] or "").strip()}
            return [u for u in sorted(unb_set) if u]
        except Exception as e:
            logger.error("get_visible_shop_uids 失败: %s", e, exc_info=True)
            return []


def get_visible_shops_with_nickname(db, user_id: int, role: Optional[str] = None, parent_user_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """按数据库绑定关系返回当前用户可见的店铺列表（含 id、user_id、device_id、unb、nickname 等完整字段，供多账号管理显示所在设备、用户归属）。普通用户仅本 user_id，代理含下级，超管全量。role 大小写不敏感。排除未登录占位符 unb（im_tab_*）。"""
    role = (str(role or "").strip().lower() or "user")
    cols = "id, user_id, unb, nickname, avatar_url, remark, is_default, cookie_id, created_at, updated_at, shop_no, sync_key, device_id"
    unb_valid = "unb IS NOT NULL AND unb != '' AND unb NOT LIKE 'im_tab_%%'"
    with db.lock:
        try:
            conn, cursor, ex = _conn_cursor_ex(db)
            if role == "super_admin":
                ex(cursor, f"SELECT {cols} FROM shops WHERE {unb_valid} ORDER BY user_id ASC, COALESCE(shop_no, 999) ASC, id ASC")
                rows = cursor.fetchall()
                seen = set()
                out = []
                col_names = [d[0] for d in cursor.description]
                for r in rows:
                    if r and (r[2] or "").strip():  # unb 是第3列
                        u = (r[2] or "").strip()
                        if u not in seen:
                            seen.add(u)
                            out.append(dict(zip(col_names, r)))
                return out
            elif role == "agent":
                from .db_users import get_subordinate_user_ids
                ids = get_subordinate_user_ids(db, user_id)
                if not ids:
                    ids = [user_id]
                placeholders = ",".join("?" for _ in ids)
                ex(cursor, f"SELECT {cols} FROM shops WHERE user_id IN ({placeholders}) AND {unb_valid} ORDER BY COALESCE(shop_no, 999) ASC, id ASC", tuple(ids))
            else:
                ex(cursor, f"SELECT {cols} FROM shops WHERE user_id = ? AND {unb_valid} ORDER BY COALESCE(shop_no, 999) ASC, id ASC", (user_id,))
            rows = cursor.fetchall()
            col_names = [d[0] for d in cursor.description]
            return [dict(zip(col_names, r)) for r in rows if r and (r[2] or "").strip()]
        except Exception as e:
            logger.error("get_visible_shops_with_nickname 失败: %s", e, exc_info=True)
            return []


def set_shop_owner(db, shop_id: int, new_user_id: int) -> bool:
    """将店铺归属改为指定用户（仅超管在 UI 中调用，用于测试或调配）。"""
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _conn_cursor_ex(db)
            ex(cursor, "UPDATE shops SET user_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (new_user_id, shop_id))
            conn.commit()
            if cursor.rowcount > 0:
                logger.info("店铺 %s 归属已改为 user_id=%s", shop_id, new_user_id)
            return cursor.rowcount > 0
        except Exception as e:
            logger.error("修改店铺归属失败: %s", e)
            if conn is not None:
                conn.rollback()
            return False


def delete_shop(db, shop_id: int, user_id: int) -> bool:
    """删除店铺（仅允许删本 user 的）。不删 cookie，仅删店铺记录。"""
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _conn_cursor_ex(db)
            ex(cursor, "DELETE FROM shops WHERE id = ? AND user_id = ?", (shop_id, user_id))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            logger.error("删除店铺失败: %s", e)
            if conn is not None:
                conn.rollback()
            return False


def set_default_shop(db, shop_id: int, user_id: int) -> bool:
    """将指定店铺设为默认，同用户下其它店铺取消默认。"""
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _conn_cursor_ex(db)
            ex(cursor, "UPDATE shops SET is_default = 0 WHERE user_id = ?", (user_id,))
            ex(cursor, "UPDATE shops SET is_default = 1, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?",
               (shop_id, user_id))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            logger.error("设置默认店铺失败: %s", e)
            if conn is not None:
                conn.rollback()
            return False


def _clear_default_except(db, user_id: int, except_shop_id: int) -> None:
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _conn_cursor_ex(db)
            ex(cursor, "UPDATE shops SET is_default = 0 WHERE user_id = ? AND id != ?", (user_id, except_shop_id))
            conn.commit()
        except Exception:
            if conn is not None:
                conn.rollback()
