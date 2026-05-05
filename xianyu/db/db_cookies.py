# Cookie/关键词/AI回复/默认回复/通知渠道/消息通知，由 db_manager 委托调用
from typing import List, Tuple, Dict, Optional, Any
from loguru import logger


def _auth_conn(db):
    """必须放远程：获取连接、游标与统一执行函数。"""
    return db.get_auth_connection()


# -------------------- Cookie操作 --------------------
def save_cookie(db, cookie_id: str, cookie_value: str, user_id: int = None) -> bool:
    """保存Cookie到数据库，如存在则更新"""
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            if user_id is None:
                ex(cursor, "SELECT user_id FROM cookies WHERE id = ?", (cookie_id,))
                existing = cursor.fetchone()
                if existing:
                    user_id = existing[0]
                else:
                    ex(cursor, "SELECT id FROM users WHERE username = 'admin'")
                    admin_user = cursor.fetchone()
                    user_id = admin_user[0] if admin_user else 1
            if db.use_remote_for_auth():
                ex(cursor, "INSERT INTO cookies (id, value, user_id) VALUES (?, ?, ?) ON DUPLICATE KEY UPDATE value = VALUES(value), user_id = VALUES(user_id)", (cookie_id, cookie_value, user_id))
            else:
                ex(cursor, "INSERT OR REPLACE INTO cookies (id, value, user_id) VALUES (?, ?, ?)", (cookie_id, cookie_value, user_id))
            conn.commit()
            logger.info(f"Cookie保存成功: {cookie_id} (用户ID: {user_id})")
            ex(cursor, "SELECT user_id FROM cookies WHERE id = ?", (cookie_id,))
            saved_user_id = cursor.fetchone()
            if saved_user_id:
                logger.info(f"Cookie保存验证: {cookie_id} 实际绑定到用户ID: {saved_user_id[0]}")
            else:
                logger.error(f"Cookie保存验证失败: {cookie_id} 未找到记录")
            return True
        except Exception as e:
            logger.error(f"Cookie保存失败: {e}")
            if conn is not None:
                conn.rollback()
            return False

def delete_cookie(db, cookie_id: str) -> bool:
    """从数据库删除Cookie及其关键字"""
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "DELETE FROM keywords WHERE cookie_id = ?", (cookie_id,))
            ex(cursor, "DELETE FROM cookies WHERE id = ?", (cookie_id,))
            conn.commit()
            logger.debug(f"Cookie删除成功: {cookie_id}")
            return True
        except Exception as e:
            logger.error(f"Cookie删除失败: {e}")
            if conn is not None:
                conn.rollback()
            return False

def get_cookie(db, cookie_id: str) -> Optional[str]:
    """获取指定Cookie值"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT value FROM cookies WHERE id = ?", (cookie_id,))
            result = cursor.fetchone()
            return result[0] if result else None
        except Exception as e:
            logger.error(f"获取Cookie失败: {e}")
            return None

def get_all_cookies(db, user_id: int = None) -> Dict[str, str]:
    """获取所有Cookie（支持用户隔离）"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            if user_id is not None:
                ex(cursor, "SELECT id, value FROM cookies WHERE user_id = ?", (user_id,))
            else:
                ex(cursor, "SELECT id, value FROM cookies")
            return {row[0]: row[1] for row in cursor.fetchall()}
        except Exception as e:
            logger.error(f"获取所有Cookie失败: {e}")
            return {}

def get_cookie_by_id(db, cookie_id: str) -> Optional[Dict[str, str]]:
    """根据ID获取Cookie信息

    Args:
        cookie_id: Cookie ID

    Returns:
        Dict包含cookie信息，包括cookies_str字段，如果不存在返回None
    """
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT id, value, created_at FROM cookies WHERE id = ?", (cookie_id,))
            result = cursor.fetchone()
            if result:
                return {
                    'id': result[0],
                    'cookies_str': result[1],  # 使用cookies_str字段名以匹配调用方期望
                    'value': result[1],        # 保持向后兼容
                    'created_at': result[2]
                }
            return None
        except Exception as e:
            logger.error(f"根据ID获取Cookie失败: {e}")
            return None

def get_cookie_details(db, cookie_id: str) -> Optional[Dict[str, any]]:
    """获取Cookie的详细信息，包括user_id和auto_confirm"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT id, value, user_id, auto_confirm, created_at FROM cookies WHERE id = ?", (cookie_id,))
            result = cursor.fetchone()
            if result:
                return {
                    'id': result[0],
                    'value': result[1],
                    'user_id': result[2],
                    'auto_confirm': bool(result[3]),
                    'created_at': result[4]
                }
            return None
        except Exception as e:
            logger.error(f"获取Cookie详细信息失败: {e}")
            return None

def update_auto_confirm(db, cookie_id: str, auto_confirm: bool) -> bool:
    """更新Cookie的自动确认发货设置"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "UPDATE cookies SET auto_confirm = ? WHERE id = ?", (int(auto_confirm), cookie_id))
            conn.commit()
            logger.info(f"更新账号 {cookie_id} 自动确认发货设置: {'开启' if auto_confirm else '关闭'}")
            return True
        except Exception as e:
            logger.error(f"更新自动确认发货设置失败: {e}")
            return False

def get_auto_confirm(db, cookie_id: str) -> bool:
    """获取Cookie的自动确认发货设置"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT auto_confirm FROM cookies WHERE id = ?", (cookie_id,))
            result = cursor.fetchone()
            if result:
                return bool(result[0])
            return True  # 默认开启
        except Exception as e:
            logger.error(f"获取自动确认发货设置失败: {e}")
            return True  # 出错时默认开启

# -------------------- 关键字操作 --------------------
def save_keywords(db, cookie_id: str, keywords: List[Tuple[str, str]]) -> bool:
    """保存关键字列表，先删除旧数据再插入新数据（向后兼容方法）"""
    # 转换为新格式（不包含item_id）
    keywords_with_item_id = [(keyword, reply, None) for keyword, reply in keywords]
    return save_keywords_with_item_id(db, cookie_id, keywords_with_item_id)

def save_keywords_with_item_id(db, cookie_id: str, keywords: List[Tuple[str, str, str]]) -> bool:
    """保存关键字列表（包含商品ID），先删除旧数据再插入新数据"""
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "DELETE FROM keywords WHERE cookie_id = ?", (cookie_id,))
            for keyword, reply, item_id in keywords:
                ex(cursor, "INSERT INTO keywords (cookie_id, keyword, reply, item_id) VALUES (?, ?, ?, ?)", (cookie_id, keyword, reply, item_id))
            conn.commit()
            logger.info(f"关键字保存成功: {cookie_id}, {len(keywords)}条")
            return True
        except Exception as e:
            logger.error(f"关键字保存失败: {e}")
            if conn is not None:
                conn.rollback()
            return False

def get_keywords(db, cookie_id: str) -> List[Tuple[str, str]]:
    """获取指定Cookie的关键字列表（向后兼容方法）"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT keyword, reply FROM keywords WHERE cookie_id = ?", (cookie_id,))
            return [(row[0], row[1]) for row in cursor.fetchall()]
        except Exception as e:
            logger.error(f"获取关键字失败: {e}")
            return []

def get_keywords_with_item_id(db, cookie_id: str) -> List[Tuple[str, str, str]]:
    """获取指定Cookie的关键字列表（包含商品ID）"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT keyword, reply, item_id FROM keywords WHERE cookie_id = ?", (cookie_id,))
            return [(row[0], row[1], row[2]) for row in cursor.fetchall()]
        except Exception as e:
            logger.error(f"获取关键字失败: {e}")
            return []

def check_keyword_duplicate(db, cookie_id: str, keyword: str, item_id: str = None) -> bool:
    """检查关键词是否重复"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            if item_id:
                ex(cursor, "SELECT COUNT(*) FROM keywords WHERE cookie_id = ? AND keyword = ? AND item_id = ?", (cookie_id, keyword, item_id))
            else:
                ex(cursor, "SELECT COUNT(*) FROM keywords WHERE cookie_id = ? AND keyword = ? AND (item_id IS NULL OR item_id = '')", (cookie_id, keyword))

            count = cursor.fetchone()[0]
            return count > 0
        except Exception as e:
            logger.error(f"检查关键词重复失败: {e}")
            return False



def get_all_keywords(db, user_id: int = None) -> Dict[str, List[Tuple[str, str]]]:
    """获取所有Cookie的关键字（支持用户隔离）"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            if user_id is not None:
                ex(cursor, """
                SELECT k.cookie_id, k.keyword, k.reply
                FROM keywords k
                JOIN cookies c ON k.cookie_id = c.id
                WHERE c.user_id = ?
                """, (user_id,))
            else:
                ex(cursor, "SELECT cookie_id, keyword, reply FROM keywords")

            result = {}
            for row in cursor.fetchall():
                cookie_id, keyword, reply = row
                if cookie_id not in result:
                    result[cookie_id] = []
                result[cookie_id].append((keyword, reply))

            return result
        except Exception as e:
            logger.error(f"获取所有关键字失败: {e}")
            return {}

def save_cookie_status(db, cookie_id: str, enabled: bool):
    """保存Cookie的启用状态"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            if db.use_remote_for_auth():
                ex(cursor, "INSERT INTO cookie_status (cookie_id, enabled, updated_at) VALUES (?, ?, NOW()) ON DUPLICATE KEY UPDATE enabled = VALUES(enabled), updated_at = NOW()", (cookie_id, enabled))
            else:
                ex(cursor, "INSERT OR REPLACE INTO cookie_status (cookie_id, enabled, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)", (cookie_id, enabled))
            conn.commit()
            logger.debug(f"保存Cookie状态: {cookie_id} -> {'启用' if enabled else '禁用'}")
        except Exception as e:
            logger.error(f"保存Cookie状态失败: {e}")
            raise

def get_cookie_status(db, cookie_id: str) -> bool:
    """获取Cookie的启用状态"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, 'SELECT enabled FROM cookie_status WHERE cookie_id = ?', (cookie_id,))
            result = cursor.fetchone()
            return bool(result[0]) if result else True  # 默认启用
        except Exception as e:
            logger.error(f"获取Cookie状态失败: {e}")
            return True  # 出错时默认启用

def get_all_cookie_status(db) -> Dict[str, bool]:
    """获取所有Cookie的启用状态"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, 'SELECT cookie_id, enabled FROM cookie_status')

            result = {}
            for row in cursor.fetchall():
                cookie_id, enabled = row
                result[cookie_id] = bool(enabled)

            return result
        except Exception as e:
            logger.error(f"获取所有Cookie状态失败: {e}")
            return {}

# -------------------- AI回复设置操作 --------------------
def save_ai_reply_settings(db, cookie_id: str, settings: dict) -> bool:
    """保存AI回复设置"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            params = (cookie_id, settings.get('ai_enabled', False), settings.get('model_name', 'qwen-plus'),
                settings.get('api_key', ''), settings.get('base_url', 'https://dashscope.aliyuncs.com/compatible-mode/v1'),
                settings.get('max_discount_percent', 10), settings.get('max_discount_amount', 100),
                settings.get('max_bargain_rounds', 3), settings.get('custom_prompts', ''))
            if db.use_remote_for_auth():
                ex(cursor, """INSERT INTO ai_reply_settings (cookie_id, ai_enabled, model_name, api_key, base_url, max_discount_percent, max_discount_amount, max_bargain_rounds, custom_prompts, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NOW()) ON DUPLICATE KEY UPDATE ai_enabled=VALUES(ai_enabled), model_name=VALUES(model_name), api_key=VALUES(api_key), base_url=VALUES(base_url), max_discount_percent=VALUES(max_discount_percent), max_discount_amount=VALUES(max_discount_amount), max_bargain_rounds=VALUES(max_bargain_rounds), custom_prompts=VALUES(custom_prompts), updated_at=NOW()""", params)
            else:
                ex(cursor, "INSERT OR REPLACE INTO ai_reply_settings (cookie_id, ai_enabled, model_name, api_key, base_url, max_discount_percent, max_discount_amount, max_bargain_rounds, custom_prompts, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)", params)
            conn.commit()
            logger.debug(f"AI回复设置保存成功: {cookie_id}")
            return True
        except Exception as e:
            logger.error(f"保存AI回复设置失败: {e}")
            if conn is not None:
                conn.rollback()
            return False

def get_ai_reply_settings(db, cookie_id: str) -> dict:
    """获取AI回复设置"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, '''
            SELECT ai_enabled, model_name, api_key, base_url,
                   max_discount_percent, max_discount_amount, max_bargain_rounds,
                   custom_prompts
            FROM ai_reply_settings WHERE cookie_id = ?
            ''', (cookie_id,))

            result = cursor.fetchone()
            if result:
                return {
                    'ai_enabled': bool(result[0]),
                    'model_name': result[1],
                    'api_key': result[2],
                    'base_url': result[3],
                    'max_discount_percent': result[4],
                    'max_discount_amount': result[5],
                    'max_bargain_rounds': result[6],
                    'custom_prompts': result[7]
                }
            else:
                # 返回默认设置
                return {
                    'ai_enabled': False,
                    'model_name': 'qwen-plus',
                    'api_key': '',
                    'base_url': 'https://dashscope.aliyuncs.com/compatible-mode/v1',
                    'max_discount_percent': 10,
                    'max_discount_amount': 100,
                    'max_bargain_rounds': 3,
                    'custom_prompts': ''
                }
        except Exception as e:
            logger.error(f"获取AI回复设置失败: {e}")
            return {
                'ai_enabled': False,
                'model_name': 'qwen-plus',
                'api_key': '',
                'base_url': 'https://dashscope.aliyuncs.com/compatible-mode/v1',
                'max_discount_percent': 10,
                'max_discount_amount': 100,
                'max_bargain_rounds': 3,
                'custom_prompts': ''
            }

def get_all_ai_reply_settings(db) -> Dict[str, dict]:
    """获取所有账号的AI回复设置"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, '''
            SELECT cookie_id, ai_enabled, model_name, api_key, base_url,
                   max_discount_percent, max_discount_amount, max_bargain_rounds,
                   custom_prompts
            FROM ai_reply_settings
            ''')

            result = {}
            for row in cursor.fetchall():
                cookie_id = row[0]
                result[cookie_id] = {
                    'ai_enabled': bool(row[1]),
                    'model_name': row[2],
                    'api_key': row[3],
                    'base_url': row[4],
                    'max_discount_percent': row[5],
                    'max_discount_amount': row[6],
                    'max_bargain_rounds': row[7],
                    'custom_prompts': row[8]
                }

            return result
        except Exception as e:
            logger.error(f"获取所有AI回复设置失败: {e}")
            return {}

# -------------------- 默认回复操作 --------------------
def save_default_reply(db, cookie_id: str, enabled: bool, reply_content: str = None):
    """保存默认回复设置"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            if db.use_remote_for_auth():
                ex(cursor, "INSERT INTO default_replies (cookie_id, enabled, reply_content, updated_at) VALUES (?, ?, ?, NOW()) ON DUPLICATE KEY UPDATE enabled=VALUES(enabled), reply_content=VALUES(reply_content), updated_at=NOW()", (cookie_id, enabled, reply_content))
            else:
                ex(cursor, "INSERT OR REPLACE INTO default_replies (cookie_id, enabled, reply_content, updated_at) VALUES (?, ?, ?, CURRENT_TIMESTAMP)", (cookie_id, enabled, reply_content))
            conn.commit()
            logger.debug(f"保存默认回复设置: {cookie_id} -> {'启用' if enabled else '禁用'}")
        except Exception as e:
            logger.error(f"保存默认回复设置失败: {e}")
            raise

def get_default_reply(db, cookie_id: str) -> Optional[Dict[str, any]]:
    """获取指定账号的默认回复设置"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, '''
            SELECT enabled, reply_content FROM default_replies WHERE cookie_id = ?
            ''', (cookie_id,))
            result = cursor.fetchone()
            if result:
                enabled, reply_content = result
                return {
                    'enabled': bool(enabled),
                    'reply_content': reply_content or ''
                }
            return None
        except Exception as e:
            logger.error(f"获取默认回复设置失败: {e}")
            return None

def get_all_default_replies(db) -> Dict[str, Dict[str, any]]:
    """获取所有账号的默认回复设置"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, 'SELECT cookie_id, enabled, reply_content FROM default_replies')

            result = {}
            for row in cursor.fetchall():
                cookie_id, enabled, reply_content = row
                result[cookie_id] = {
                    'enabled': bool(enabled),
                    'reply_content': reply_content or ''
                }

            return result
        except Exception as e:
            logger.error(f"获取所有默认回复设置失败: {e}")
            return {}

def delete_default_reply(db, cookie_id: str) -> bool:
    """删除指定账号的默认回复设置"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "DELETE FROM default_replies WHERE cookie_id = ?", (cookie_id,))
            conn.commit()
            logger.debug(f"删除默认回复设置: {cookie_id}")
            return True
        except Exception as e:
            logger.error(f"删除默认回复设置失败: {e}")
            if conn is not None:
                conn.rollback()
            return False

# -------------------- 通知渠道操作 --------------------
def create_notification_channel(db, name: str, channel_type: str, config: str, user_id: int = None) -> int:
    """创建通知渠道"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, '''
            INSERT INTO notification_channels (name, type, config, user_id)
            VALUES (?, ?, ?, ?)
            ''', (name, channel_type, config, user_id))
            conn.commit()
            channel_id = cursor.lastrowid
            logger.debug(f"创建通知渠道: {name} (ID: {channel_id})")
            return channel_id
        except Exception as e:
            logger.error(f"创建通知渠道失败: {e}")
            if conn is not None:
                conn.rollback()
            raise

def get_notification_channels(db, user_id: int = None) -> List[Dict[str, any]]:
    """获取所有通知渠道"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            if user_id is not None:
                ex(cursor, '''
                SELECT id, name, type, config, enabled, created_at, updated_at
                FROM notification_channels
                WHERE user_id = ?
                ORDER BY created_at DESC
                ''', (user_id,))
            else:
                ex(cursor, '''
                SELECT id, name, type, config, enabled, created_at, updated_at
                FROM notification_channels
                ORDER BY created_at DESC
                ''')

            channels = []
            for row in cursor.fetchall():
                channels.append({
                    'id': row[0],
                    'name': row[1],
                    'type': row[2],
                    'config': row[3],
                    'enabled': bool(row[4]),
                    'created_at': row[5],
                    'updated_at': row[6]
                })

            return channels
        except Exception as e:
            logger.error(f"获取通知渠道失败: {e}")
            return []

def get_notification_channel(db, channel_id: int) -> Optional[Dict[str, any]]:
    """获取指定通知渠道"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, '''
            SELECT id, name, type, config, enabled, created_at, updated_at
            FROM notification_channels WHERE id = ?
            ''', (channel_id,))

            row = cursor.fetchone()
            if row:
                return {
                    'id': row[0],
                    'name': row[1],
                    'type': row[2],
                    'config': row[3],
                    'enabled': bool(row[4]),
                    'created_at': row[5],
                    'updated_at': row[6]
                }
            return None
        except Exception as e:
            logger.error(f"获取通知渠道失败: {e}")
            return None

def update_notification_channel(db, channel_id: int, name: str, config: str, enabled: bool = True) -> bool:
    """更新通知渠道"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, '''
            UPDATE notification_channels
            SET name = ?, config = ?, enabled = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            ''', (name, config, enabled, channel_id))
            conn.commit()
            logger.debug(f"更新通知渠道: {channel_id}")
            return cursor.rowcount > 0
        except Exception as e:
            logger.error(f"更新通知渠道失败: {e}")
            if conn is not None:
                conn.rollback()
            return False

def delete_notification_channel(db, channel_id: int) -> bool:
    """删除通知渠道"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "DELETE FROM notification_channels WHERE id = ?", (channel_id,))
            conn.commit()
            logger.debug(f"删除通知渠道: {channel_id}")
            return cursor.rowcount > 0
        except Exception as e:
            logger.error(f"删除通知渠道失败: {e}")
            if conn is not None:
                conn.rollback()
            return False

# -------------------- 消息通知配置操作 --------------------
def set_message_notification(db, cookie_id: str, channel_id: int, enabled: bool = True) -> bool:
    """设置账号的消息通知"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            if db.use_remote_for_auth():
                ex(cursor, "INSERT INTO message_notifications (cookie_id, channel_id, enabled) VALUES (?, ?, ?) ON DUPLICATE KEY UPDATE enabled=VALUES(enabled)", (cookie_id, channel_id, enabled))
            else:
                ex(cursor, "INSERT OR REPLACE INTO message_notifications (cookie_id, channel_id, enabled) VALUES (?, ?, ?)", (cookie_id, channel_id, enabled))
            conn.commit()
            logger.debug(f"设置消息通知: {cookie_id} -> {channel_id}")
            return True
        except Exception as e:
            logger.error(f"设置消息通知失败: {e}")
            if conn is not None:
                conn.rollback()
            return False

def get_account_notifications(db, cookie_id: str) -> List[Dict[str, any]]:
    """获取账号的通知配置"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, '''
            SELECT mn.id, mn.channel_id, mn.enabled, nc.name, nc.type, nc.config
            FROM message_notifications mn
            JOIN notification_channels nc ON mn.channel_id = nc.id
            WHERE mn.cookie_id = ? AND nc.enabled = 1
            ORDER BY mn.id
            ''', (cookie_id,))

            notifications = []
            for row in cursor.fetchall():
                notifications.append({
                    'id': row[0],
                    'channel_id': row[1],
                    'enabled': bool(row[2]),
                    'channel_name': row[3],
                    'channel_type': row[4],
                    'channel_config': row[5]
                })

            return notifications
        except Exception as e:
            logger.error(f"获取账号通知配置失败: {e}")
            return []

def get_all_message_notifications(db) -> Dict[str, List[Dict[str, any]]]:
    """获取所有账号的通知配置"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, '''
            SELECT mn.cookie_id, mn.id, mn.channel_id, mn.enabled, nc.name, nc.type, nc.config
            FROM message_notifications mn
            JOIN notification_channels nc ON mn.channel_id = nc.id
            WHERE nc.enabled = 1
            ORDER BY mn.cookie_id, mn.id
            ''')

            result = {}
            for row in cursor.fetchall():
                cookie_id = row[0]
                if cookie_id not in result:
                    result[cookie_id] = []

                result[cookie_id].append({
                    'id': row[1],
                    'channel_id': row[2],
                    'enabled': bool(row[3]),
                    'channel_name': row[4],
                    'channel_type': row[5],
                    'channel_config': row[6]
                })

            return result
        except Exception as e:
            logger.error(f"获取所有消息通知配置失败: {e}")
            return {}

def delete_message_notification(db, notification_id: int) -> bool:
    """删除消息通知配置"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "DELETE FROM message_notifications WHERE id = ?", (notification_id,))
            conn.commit()
            logger.debug(f"删除消息通知配置: {notification_id}")
            return cursor.rowcount > 0
        except Exception as e:
            logger.error(f"删除消息通知配置失败: {e}")
            if conn is not None:
                conn.rollback()
            return False

def delete_account_notifications(db, cookie_id: str) -> bool:
    """删除账号的所有消息通知配置"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "DELETE FROM message_notifications WHERE cookie_id = ?", (cookie_id,))
            conn.commit()
            logger.debug(f"删除账号通知配置: {cookie_id}")
            return cursor.rowcount > 0
        except Exception as e:
            logger.error(f"删除账号通知配置失败: {e}")
            if conn is not None:
                conn.rollback()
            return False

