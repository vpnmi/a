# IM 聊天落库：客户、会话、消息（客服聚合/分类/下发用）
from typing import Optional, Dict, Any

try:
    from loguru import logger as _im_logger
except Exception:
    import logging
    _im_logger = logging.getLogger(__name__)


def _auth_conn(db):
    conn, cursor, ex = db.get_auth_connection()
    return conn, cursor, ex


def ensure_customer(db, user_id: int, customer_uid: str, nickname: Optional[str] = None,
                   avatar_url: Optional[str] = None, last_ip: Optional[str] = None,
                   source: Optional[str] = None,
                   customer_extra_json: Optional[Dict[str, Any]] = None,
                   encrypted_user_id: Optional[str] = None,
                   ip_location: Optional[str] = None,
                   introduction: Optional[str] = None,
                   followers: Optional[str] = None,
                   following: Optional[str] = None,
                   follow_status: Optional[str] = None,
                   attention_privacy_protected: Optional[str] = None,
                   page_head_json: Optional[str] = None,
                   tags: Optional[str] = None) -> Optional[int]:
    """存在则更新昵称/头像/IP/来源/客户扩展信息及 user.page.head 建档字段并返回 id，不存在则插入并返回 id。"""
    import json
    customer_uid = (customer_uid or "").strip()
    if not customer_uid or user_id is None:
        return None
    extra_str = ""
    if customer_extra_json is not None and isinstance(customer_extra_json, dict):
        try:
            extra_str = json.dumps(customer_extra_json, ensure_ascii=False)[:4096]
        except Exception:
            extra_str = ""
    page_head_str = (page_head_json or "").strip()
    if len(page_head_str) > 1024 * 1024:
        page_head_str = page_head_str[:1024 * 1024]
    tags_str = (tags or "").strip()[:512]
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            _sql = (
                "INSERT INTO im_customers (user_id, customer_uid, nickname, avatar_url, last_ip, source, customer_extra_json, "
                "encrypted_user_id, ip_location, introduction, followers, following, follow_status, attention_privacy_protected, page_head_json, tags) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON DUPLICATE KEY UPDATE "
                "nickname = COALESCE(NULLIF(VALUES(nickname), ''), nickname), "
                "avatar_url = COALESCE(NULLIF(VALUES(avatar_url), ''), avatar_url), "
                "last_ip = COALESCE(NULLIF(VALUES(last_ip), ''), last_ip), "
                "source = COALESCE(NULLIF(VALUES(source), ''), source), "
                "customer_extra_json = COALESCE(NULLIF(VALUES(customer_extra_json), ''), customer_extra_json), "
                "encrypted_user_id = COALESCE(NULLIF(VALUES(encrypted_user_id), ''), encrypted_user_id), "
                "ip_location = COALESCE(NULLIF(VALUES(ip_location), ''), ip_location), "
                "introduction = COALESCE(NULLIF(VALUES(introduction), ''), introduction), "
                "followers = COALESCE(NULLIF(VALUES(followers), ''), followers), "
                "following = COALESCE(NULLIF(VALUES(following), ''), following), "
                "follow_status = COALESCE(NULLIF(VALUES(follow_status), ''), follow_status), "
                "attention_privacy_protected = COALESCE(NULLIF(VALUES(attention_privacy_protected), ''), attention_privacy_protected), "
                "page_head_json = COALESCE(NULLIF(VALUES(page_head_json), ''), page_head_json), "
                "tags = COALESCE(NULLIF(VALUES(tags), ''), tags)"
            )
            ex(cursor, _sql, (
                user_id, customer_uid, nickname or "", avatar_url or "", last_ip or "", source or "", extra_str,
                (encrypted_user_id or "").strip()[:256],
                (ip_location or "").strip()[:128],
                (introduction or "")[:65535],
                (followers or "").strip()[:32],
                (following or "").strip()[:32],
                (follow_status or "").strip()[:16] if follow_status is not None else "",
                (attention_privacy_protected or "").strip()[:16],
                page_head_str,
                tags_str,
            ))
            conn.commit()
            ex(cursor, "SELECT id, avatar_url FROM im_customers WHERE user_id = ? AND customer_uid = ?", (user_id, customer_uid))
            row = cursor.fetchone()
            if row:
                return (int(row[0]), (row[1] or "").strip() if len(row) > 1 and row[1] else "")
            return (None, "")
        except Exception as e:
            if conn:
                conn.rollback()
            _im_logger.warning("ensure_customer 失败 user_id=%s customer_uid=%s: %s", user_id, customer_uid, e)
            return (None, "")


def get_im_customer_avatar(db, user_id: int, customer_uid: str) -> Optional[str]:
    """按 user_id + customer_uid 查 im_customers 的 avatar_url，有则返回（可能空串），无记录则返回 None。用于避免重复拉取头像。"""
    customer_uid = (customer_uid or "").strip()
    if not customer_uid or user_id is None:
        return None
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT avatar_url FROM im_customers WHERE user_id = ? AND customer_uid = ?", (user_id, customer_uid))
            row = cursor.fetchone()
            if row is None:
                return None
            return (row[0] or "").strip() if row[0] is not None else ""
        except Exception as e:
            _im_logger.debug("get_im_customer_avatar 失败: %s", e)
            return None


def ensure_session(db, user_id: int, customer_id: int, cookie_id: str, my_shop_id: str,
                   cid: Optional[str] = None, item_id: Optional[str] = None, reminder_url: Optional[str] = None):
    """存在则更新 last_message_at 及非空的 cid/item_id/reminder_url，不存在则插入并返回 session_id。"""
    cookie_id = (cookie_id or "").strip()
    my_shop_id = (my_shop_id or "").strip()
    cid = (cid or "").strip()[:128]
    item_id = (item_id or "").strip()[:64]
    reminder_url = (reminder_url or "").strip()[:512]
    if user_id is None or customer_id is None:
        return None
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            from datetime import datetime
            now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
            ex(cursor, """
                INSERT INTO im_sessions (user_id, customer_id, cookie_id, my_shop_id, cid, item_id, reminder_url, last_message_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON DUPLICATE KEY UPDATE
                    last_message_at = VALUES(last_message_at),
                    cid = COALESCE(NULLIF(VALUES(cid), ''), cid),
                    item_id = COALESCE(NULLIF(VALUES(item_id), ''), item_id),
                    reminder_url = COALESCE(NULLIF(VALUES(reminder_url), ''), reminder_url)
            """, (user_id, customer_id, cookie_id, my_shop_id, cid, item_id, reminder_url, now))
            conn.commit()
            ex(cursor, "SELECT id FROM im_sessions WHERE user_id = ? AND customer_id = ? AND my_shop_id = ?",
               (user_id, customer_id, my_shop_id))
            row = cursor.fetchone()
            return int(row[0]) if row else None
        except Exception as e:
            if conn:
                conn.rollback()
            _im_logger.warning("ensure_session 失败: %r", e)
            _im_logger.exception("ensure_session 异常详情")
            return None


def insert_message(db, session_id: int, direction: int, content: str, msg_type: str = "text",
                   remote_msg_id: Optional[str] = None, client_ip: Optional[str] = None) -> bool:
    """direction: 0=对方发, 1=我们发。"""
    if session_id is None:
        return False
    content = (content or "").strip()[:65535]
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            # 若表有 read_by_self/read_by_peer 列则写入，否则兼容老表
            try:
                sql = "INSERT INTO im_messages (session_id, direction, content, msg_type, remote_msg_id, client_ip, read_by_self, read_by_peer) VALUES (?, ?, ?, ?, ?, ?, 0, 0)"
                ex(cursor, sql, (session_id, direction, content or "", (msg_type or "text")[:32], (remote_msg_id or "")[:128], (client_ip or "")[:64]))
            except Exception as e1:
                _im_logger.debug("insert_message 带 read_by_self/read_by_peer 失败，回退为无已读列: %s", e1)
                sql = "INSERT INTO im_messages (session_id, direction, content, msg_type, remote_msg_id, client_ip) VALUES (?, ?, ?, ?, ?, ?)"
                ex(cursor, sql, (session_id, direction, content or "", (msg_type or "text")[:32], (remote_msg_id or "")[:128], (client_ip or "")[:64]))
            conn.commit()
            return True
        except Exception as e:
            if conn:
                conn.rollback()
            _im_logger.warning("insert_message 失败 session_id=%s direction=%s: %s", session_id, direction, e)
            return False


def update_message_read_status(db, remote_msg_ids: list, read_by_self: bool = None, read_by_peer: bool = None) -> int:
    """已读推送反写：按 remote_msg_id 列表更新对应消息的已读状态。返回更新行数。"""
    if not remote_msg_ids:
        return 0
    ids = [(str(x or "").strip())[:128] for x in remote_msg_ids if (x or "").strip()]
    if not ids:
        return 0
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            placeholders = ",".join(["?" for _ in ids])
            updated = 0
            if read_by_peer is True:
                sql = "UPDATE im_messages SET read_by_peer = 1 WHERE remote_msg_id IN (%s)" % placeholders
                ex(cursor, sql, ids)
                updated += cursor.rowcount
            if read_by_self is True:
                sql = "UPDATE im_messages SET read_by_self = 1 WHERE remote_msg_id IN (%s)" % placeholders
                ex(cursor, sql, ids)
                updated += cursor.rowcount
            if updated and conn:
                conn.commit()
            if updated == 0 and ids:
                _im_logger.debug("update_message_read_status 反写 0 条 read_by_peer=%s ids=%s（库内 remote_msg_id 为 32 位 hex）", read_by_peer, ids[:20])
            return updated
        except Exception:
            if conn:
                conn.rollback()
            return 0


def persist_incoming_message(db, user_id: Optional[int], cookie_id: str, my_shop_id: str,
                             customer_uid: str, nickname: Optional[str], content: str,
                             msg_type: str = "text", remote_msg_id: Optional[str] = None,
                             client_ip: Optional[str] = None,
                             cid: Optional[str] = None, item_id: Optional[str] = None,
                             reminder_url: Optional[str] = None,
                             avatar_url: Optional[str] = None,
                             customer_extra: Optional[Dict[str, Any]] = None):
    """收到对方消息时调用：确保客户与会话存在并写入一条 direction=0 的消息；客户会更新昵称/头像/扩展信息，会话会写入/更新 cid/item_id/reminder_url。返回 (session_id, 库内该客户已有头像URL)，便于落库与是否拉头像一次完成。"""
    if user_id is None:
        return (None, "")
    cust_id, existing_avatar = ensure_customer(db, user_id, customer_uid, nickname=nickname, avatar_url=avatar_url, last_ip=client_ip, customer_extra_json=customer_extra)
    if cust_id is None:
        return (None, "")
    sid = ensure_session(db, user_id, cust_id, cookie_id, my_shop_id, cid=cid, item_id=item_id, reminder_url=reminder_url)
    if sid is None:
        return (None, existing_avatar)
    if not insert_message(db, sid, 0, content, msg_type=msg_type, remote_msg_id=remote_msg_id, client_ip=client_ip):
        return (None, existing_avatar)
    return (sid, existing_avatar)


def message_exists_by_remote_id(db, remote_msg_id: Optional[str]) -> bool:
    """按 remote_msg_id 判断是否已落库，用于回显去重（同一条 messageId 只落一次）。"""
    rid = (remote_msg_id or "").strip()[:128]
    if not rid:
        return False
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT 1 FROM im_messages WHERE remote_msg_id = ? LIMIT 1", (rid,))
            return cursor.fetchone() is not None
        except Exception:
            return False


def persist_outgoing_message(db, user_id: Optional[int], cookie_id: str, my_shop_id: str,
                            customer_uid: str, content: str, msg_type: str = "text",
                            cid: Optional[str] = None, item_id: Optional[str] = None,
                            reminder_url: Optional[str] = None,
                            remote_msg_id: Optional[str] = None) -> bool:
    """我们发送消息时调用：查会话并写入一条 direction=1 的消息；若传入 remote_msg_id 且已存在则跳过（回显去重）；若传入 cid/item_id/reminder_url 会更新会话表。"""
    if user_id is None or not (customer_uid or "").strip():
        return False
    rid = (remote_msg_id or "").strip()[:128]
    if rid and message_exists_by_remote_id(db, rid):
        return True
    customer_uid = (customer_uid or "").strip()
    cid_s = (cid or "").strip()[:128]
    item_id_s = (item_id or "").strip()[:64]
    reminder_url_s = (reminder_url or "").strip()[:512]
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, """
                SELECT s.id FROM im_sessions s
                JOIN im_customers c ON c.id = s.customer_id AND c.user_id = s.user_id
                WHERE s.user_id = ? AND c.customer_uid = ? AND s.my_shop_id = ?
                ORDER BY s.last_message_at DESC LIMIT 1
            """, (user_id, customer_uid, (my_shop_id or "").strip()))
            row = cursor.fetchone()
            if not row:
                cust_id, _ = ensure_customer(db, user_id, customer_uid)
                if cust_id is None:
                    return False
                sid = ensure_session(db, user_id, cust_id, (cookie_id or "").strip(), (my_shop_id or "").strip(),
                                    cid=cid_s or None, item_id=item_id_s or None, reminder_url=reminder_url_s or None)
            else:
                sid = row[0]
                if sid is not None and (cid_s or item_id_s or reminder_url_s):
                    ex(cursor, """
                        UPDATE im_sessions SET
                            cid = COALESCE(NULLIF(?, ''), cid),
                            item_id = COALESCE(NULLIF(?, ''), item_id),
                            reminder_url = COALESCE(NULLIF(?, ''), reminder_url)
                        WHERE id = ?
                    """, (cid_s, item_id_s, reminder_url_s, sid))
                    conn.commit()
            if sid is not None:
                return insert_message(db, int(sid), 1, content, msg_type=msg_type, remote_msg_id=rid or None)
        except Exception as e:
            _im_logger.warning("persist_outgoing_message 失败: %s", e)
    return False


def get_recent_customer_uid_for_shop(db, user_id, my_shop_id: str) -> Optional[str]:
    """按 (user_id, my_shop_id) 取最近一条会话的 customer_uid，用于己方回显落库时推断对方。"""
    my_shop_id = (my_shop_id or "").strip()
    if user_id is None or not my_shop_id:
        return None
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            # 兼容带或不带 @goofish 的 my_shop_id
            alt = (my_shop_id + "@goofish") if "@" not in my_shop_id else (my_shop_id.split("@")[0] if "@" in my_shop_id else my_shop_id)
            ex(cursor, """
                SELECT c.customer_uid FROM im_sessions s
                JOIN im_customers c ON c.id = s.customer_id AND c.user_id = s.user_id
                WHERE s.user_id = ? AND (s.my_shop_id = ? OR s.my_shop_id = ?)
                ORDER BY s.last_message_at DESC LIMIT 1
            """, (user_id, my_shop_id, alt))
            row = cursor.fetchone()
            return (row[0] or "").strip() or None if row else None
        except Exception:
            return None
