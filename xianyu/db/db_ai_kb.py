# AI 客服知识库与产品库：整体/分类/商品提示词、分类知识条目、分类-商品关联
from __future__ import annotations
from typing import List, Dict, Optional, Any
from loguru import logger


def get_global_prompt(db, user_id: int, cookie_id: str = "") -> Optional[Dict[str, Any]]:
    """获取整体提示词。cookie_id 为空表示该用户全局。"""
    cookie_id = (cookie_id or "").strip()
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "SELECT id, prompt_text, version, updated_at FROM ai_kb_global_prompt WHERE user_id = ? AND cookie_id = ? LIMIT 1", (user_id, cookie_id))
            row = cursor.fetchone()
            if not row:
                return None
            return {"id": row[0], "prompt_text": (row[1] or "").strip(), "version": int(row[2] or 0), "updated_at": row[3]}
        except Exception as e:
            logger.debug("get_global_prompt 失败: %s", e)
            return None


def set_global_prompt(db, user_id: int, prompt_text: str, cookie_id: str = "") -> bool:
    """设置整体提示词。cookie_id 为空表示该用户全局。"""
    cookie_id = (cookie_id or "").strip()
    prompt_text = (prompt_text or "").strip()
    with db.lock:
        conn = None
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, """INSERT INTO ai_kb_global_prompt (user_id, cookie_id, prompt_text, version) VALUES (?, ?, ?, 1)
                ON DUPLICATE KEY UPDATE prompt_text = VALUES(prompt_text), version = version + 1, updated_at = CURRENT_TIMESTAMP""", (user_id, cookie_id, prompt_text))
            conn.commit()
            return True
        except Exception as e:
            logger.error("set_global_prompt 失败: %s", e)
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            return False


def get_category_prompt(db, user_id: int, category_id: int) -> Optional[Dict[str, Any]]:
    """获取某分类的分类提示词。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "SELECT id, prompt_text, version, updated_at FROM ai_kb_category_prompt WHERE user_id = ? AND category_id = ? LIMIT 1", (user_id, category_id))
            row = cursor.fetchone()
            if not row:
                return None
            return {"id": row[0], "prompt_text": (row[1] or "").strip(), "version": int(row[2] or 0), "updated_at": row[3]}
        except Exception as e:
            logger.debug("get_category_prompt 失败: %s", e)
            return None


def set_category_prompt(db, user_id: int, category_id: int, prompt_text: str) -> bool:
    """设置某分类的分类提示词。"""
    prompt_text = (prompt_text or "").strip()
    with db.lock:
        conn = None
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, """INSERT INTO ai_kb_category_prompt (user_id, category_id, prompt_text, version) VALUES (?, ?, ?, 1)
                ON DUPLICATE KEY UPDATE prompt_text = VALUES(prompt_text), version = version + 1, updated_at = CURRENT_TIMESTAMP""", (user_id, category_id, prompt_text))
            conn.commit()
            return True
        except Exception as e:
            logger.error("set_category_prompt 失败: %s", e)
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            return False


def list_kb_entries(db, user_id: int, category_id: int) -> List[Dict[str, Any]]:
    """按分类列出知识条目，按 sort_order, id 排序。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "SELECT id, title, content, keywords, sort_order, source_type, updated_at FROM ai_kb_entries WHERE user_id = ? AND category_id = ? ORDER BY sort_order ASC, id ASC", (user_id, category_id))
            rows = cursor.fetchall() or []
            return [{"id": r[0], "title": (r[1] or "").strip(), "content": (r[2] or "").strip(), "keywords": (r[3] or "").strip(), "sort_order": int(r[4] or 0), "source_type": (r[5] or "manual").strip(), "updated_at": r[6]} for r in rows if r]
        except Exception as e:
            logger.debug("list_kb_entries 失败: %s", e)
            return []


def get_kb_entry(db, entry_id: int, user_id: int) -> Optional[Dict[str, Any]]:
    """获取单条知识条目。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "SELECT id, category_id, title, content, keywords, sort_order, source_type, updated_at FROM ai_kb_entries WHERE id = ? AND user_id = ? LIMIT 1", (entry_id, user_id))
            row = cursor.fetchone()
            if not row:
                return None
            return {"id": row[0], "category_id": row[1], "title": (row[2] or "").strip(), "content": (row[3] or "").strip(), "keywords": (row[4] or "").strip(), "sort_order": int(row[5] or 0), "source_type": (row[6] or "manual").strip(), "updated_at": row[7]}
        except Exception as e:
            logger.debug("get_kb_entry 失败: %s", e)
            return None


def create_kb_entry(db, user_id: int, category_id: int, title: str, content: str = "", keywords: str = "", sort_order: int = 0) -> int:
    """新增知识条目。返回新 id，失败返回 0。"""
    title = (title or "").strip()[:255]
    content = (content or "").strip()
    keywords = (keywords or "").strip()[:512]
    with db.lock:
        conn = None
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "INSERT INTO ai_kb_entries (user_id, category_id, title, content, keywords, sort_order, source_type) VALUES (?, ?, ?, ?, ?, ?, 'manual')", (user_id, category_id, title, content, keywords, sort_order))
            conn.commit()
            db._execute_sql(cursor, "SELECT LAST_INSERT_ID()")
            row = cursor.fetchone()
            return int(row[0] or 0) if row else 0
        except Exception as e:
            logger.error("create_kb_entry 失败: %s", e)
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            return 0


def update_kb_entry(db, entry_id: int, user_id: int, title: str = None, content: str = None, keywords: str = None, sort_order: int = None) -> bool:
    """更新知识条目。None 表示不修改该字段。"""
    with db.lock:
        conn = None
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            updates = []
            params = []
            if title is not None:
                updates.append("title = ?")
                params.append((title or "").strip()[:255])
            if content is not None:
                updates.append("content = ?")
                params.append((content or "").strip())
            if keywords is not None:
                updates.append("keywords = ?")
                params.append((keywords or "").strip()[:512])
            if sort_order is not None:
                updates.append("sort_order = ?")
                params.append(sort_order)
            if not updates:
                return True
            params.extend([entry_id, user_id])
            db._execute_sql(cursor, "UPDATE ai_kb_entries SET " + ", ".join(updates) + ", updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?", tuple(params))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            logger.error("update_kb_entry 失败: %s", e)
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            return False


def delete_kb_entry(db, entry_id: int, user_id: int) -> bool:
    """删除知识条目。"""
    with db.lock:
        conn = None
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "DELETE FROM ai_kb_entries WHERE id = ? AND user_id = ?", (entry_id, user_id))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            logger.error("delete_kb_entry 失败: %s", e)
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            return False


def get_item_prompt(db, user_id: int, cookie_id: str, item_id: str) -> Optional[Dict[str, Any]]:
    """获取某商品的商品级提示词。"""
    cookie_id = (cookie_id or "").strip()
    item_id = (item_id or "").strip()
    if not item_id:
        return None
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "SELECT id, prompt_text, version, updated_at FROM ai_kb_item_prompt WHERE user_id = ? AND cookie_id = ? AND item_id = ? LIMIT 1", (user_id, cookie_id, item_id))
            row = cursor.fetchone()
            if not row:
                return None
            return {"id": row[0], "prompt_text": (row[1] or "").strip(), "version": int(row[2] or 0), "updated_at": row[3]}
        except Exception as e:
            logger.debug("get_item_prompt 失败: %s", e)
            return None


def set_item_prompt(db, user_id: int, cookie_id: str, item_id: str, prompt_text: str) -> bool:
    """设置某商品的商品级提示词。"""
    cookie_id = (cookie_id or "").strip()
    item_id = (item_id or "").strip()
    prompt_text = (prompt_text or "").strip()
    if not item_id:
        return False
    with db.lock:
        conn = None
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, """INSERT INTO ai_kb_item_prompt (user_id, cookie_id, item_id, prompt_text, version) VALUES (?, ?, ?, ?, 1)
                ON DUPLICATE KEY UPDATE prompt_text = VALUES(prompt_text), version = version + 1, updated_at = CURRENT_TIMESTAMP""", (user_id, cookie_id, item_id, prompt_text))
            conn.commit()
            return True
        except Exception as e:
            logger.error("set_item_prompt 失败: %s", e)
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            return False


def get_category_id_by_item(db, user_id: int, cookie_id: str, item_id: str) -> Optional[int]:
    """根据 item_id 解析所属二级分类 id，供接入对话时使用。"""
    cookie_id = (cookie_id or "").strip()
    item_id = (item_id or "").strip()
    if not item_id:
        return None
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "SELECT category_id FROM ai_category_item WHERE user_id = ? AND cookie_id = ? AND item_id = ? LIMIT 1", (user_id, cookie_id, item_id))
            row = cursor.fetchone()
            return int(row[0]) if row and row[0] else None
        except Exception as e:
            logger.debug("get_category_id_by_item 失败: %s", e)
            return None


def add_ai_category_items(db, user_id: int, category_id: int, cookie_id: str, item_ids: list) -> tuple:
    """批量写入 ai_category_item，重复 (user_id, category_id, cookie_id, item_id) 则跳过。
    返回 (added_count, skipped_count)。"""
    cookie_id = (cookie_id or "").strip()
    item_ids = [str(x).strip() for x in (item_ids or []) if str(x).strip()]
    if not item_ids:
        return (0, 0)
    use_mysql = getattr(db, "use_mysql", False)
    added = 0
    skipped = 0
    with db.lock:
        conn = None
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            if use_mysql:
                sql = "INSERT IGNORE INTO ai_category_item (user_id, category_id, cookie_id, item_id, sort_order) VALUES (?, ?, ?, ?, 0)"
            else:
                sql = "INSERT OR IGNORE INTO ai_category_item (user_id, category_id, cookie_id, item_id, sort_order) VALUES (?, ?, ?, ?, 0)"
            for item_id in item_ids:
                try:
                    db._execute_sql(cursor, sql, (user_id, category_id, cookie_id, item_id))
                    if cursor.rowcount and cursor.rowcount > 0:
                        added += 1
                    else:
                        skipped += 1
                except Exception as e:
                    logger.debug("add_ai_category_item 单条跳过: %s", e)
                    skipped += 1
            if conn:
                conn.commit()
        except Exception as e:
            logger.error("add_ai_category_items 失败: %s", e)
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
    return (added, skipped)
