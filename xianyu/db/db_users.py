# 用户/备份/系统设置/验证码/用户设置，由 db_manager 委托调用
import hashlib
import time
import aiohttp
from typing import List, Dict, Optional, Any, Tuple
from loguru import logger


def _auth_conn(db):
    """必须放远程：获取连接、游标与统一执行函数。"""
    return db.get_auth_connection()


# -------------------- 备份和恢复操作 --------------------
def export_backup(db, user_id: int = None) -> Dict[str, any]:
    """导出系统备份数据（支持用户隔离）"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            backup_data = {
                'version': '1.0',
                'timestamp': time.time(),
                'user_id': user_id,
                'data': {}
            }

            if user_id is not None:
                # 用户级备份：只备份该用户的数据
                # 备份用户的cookies
                ex(cursor, "SELECT * FROM cookies WHERE user_id = ?", (user_id,))
                columns = [description[0] for description in cursor.description]
                rows = cursor.fetchall()
                backup_data['data']['cookies'] = {
                    'columns': columns,
                    'rows': [list(row) for row in rows]
                }

                # 备份用户cookies相关的其他数据
                user_cookie_ids = [row[0] for row in rows]  # 获取用户的cookie_id列表

                if user_cookie_ids:
                    placeholders = ','.join(['?' for _ in user_cookie_ids])

                    # 备份关键字
                    ex(cursor, f"SELECT * FROM keywords WHERE cookie_id IN ({placeholders})", user_cookie_ids)
                    columns = [description[0] for description in cursor.description]
                    rows = cursor.fetchall()
                    backup_data['data']['keywords'] = {
                        'columns': columns,
                        'rows': [list(row) for row in rows]
                    }

                    # 备份其他相关表
                    related_tables = ['cookie_status', 'default_replies', 'message_notifications',
                                    'item_info', 'ai_reply_settings', 'ai_conversations']

                    for table in related_tables:
                        ex(cursor, f"SELECT * FROM {table} WHERE cookie_id IN ({placeholders})", user_cookie_ids)
                        columns = [description[0] for description in cursor.description]
                        rows = cursor.fetchall()
                        backup_data['data'][table] = {
                            'columns': columns,
                            'rows': [list(row) for row in rows]
                        }
            else:
                # 系统级备份：备份所有数据
                tables = [
                    'cookies', 'keywords', 'cookie_status', 'cards',
                    'delivery_rules', 'default_replies', 'notification_channels',
                    'message_notifications', 'system_settings', 'item_info',
                    'ai_reply_settings', 'ai_conversations', 'ai_item_cache'
                ]

                for table in tables:
                    ex(cursor, f"SELECT * FROM {table}")
                    columns = [description[0] for description in cursor.description]
                    rows = cursor.fetchall()

                    backup_data['data'][table] = {
                        'columns': columns,
                        'rows': [list(row) for row in rows]
                    }

            logger.info(f"导出备份成功，用户ID: {user_id}")
            return backup_data

        except Exception as e:
            logger.error(f"导出备份失败: {e}")
            raise

def import_backup(db, backup_data: Dict[str, any], user_id: int = None) -> bool:
    """导入系统备份数据（支持用户隔离）"""
    with db.lock:
        try:
            # 验证备份数据格式
            if not isinstance(backup_data, dict) or 'data' not in backup_data:
                raise ValueError("备份数据格式无效")

            # 开始事务
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "BEGIN TRANSACTION")

            if user_id is not None:
                # 用户级导入：只清空该用户的数据
                # 获取用户的cookie_id列表
                ex(cursor, "SELECT id FROM cookies WHERE user_id = ?", (user_id,))
                user_cookie_ids = [row[0] for row in cursor.fetchall()]

                if user_cookie_ids:
                    placeholders = ','.join(['?' for _ in user_cookie_ids])

                    # 删除用户相关数据
                    related_tables = ['message_notifications', 'default_replies', 'item_info',
                                    'cookie_status', 'keywords', 'ai_conversations', 'ai_reply_settings']

                    for table in related_tables:
                        ex(cursor, f"DELETE FROM {table} WHERE cookie_id IN ({placeholders})", user_cookie_ids)

                    # 删除用户的cookies
                    ex(cursor, "DELETE FROM cookies WHERE user_id = ?", (user_id,))
            else:
                # 系统级导入：清空所有数据（除了用户和管理员密码）
                tables = [
                    'message_notifications', 'notification_channels', 'default_replies',
                    'delivery_rules', 'cards', 'item_info', 'cookie_status', 'keywords',
                    'ai_conversations', 'ai_reply_settings', 'ai_item_cache', 'cookies'
                ]

                for table in tables:
                    ex(cursor, f"DELETE FROM {table}")

                # 清空系统设置（保留管理员密码）
                ex(cursor, "DELETE FROM system_settings WHERE `key` != 'admin_password_hash'")

            # 导入数据
            data = backup_data['data']
            for table_name, table_data in data.items():
                if table_name not in ['cookies', 'keywords', 'cookie_status', 'cards',
                                    'delivery_rules', 'default_replies', 'notification_channels',
                                    'message_notifications', 'system_settings', 'item_info',
                                    'ai_reply_settings', 'ai_conversations', 'ai_item_cache']:
                    continue

                columns = table_data['columns']
                rows = table_data['rows']

                if not rows:
                    continue

                # 如果是用户级导入，需要确保cookies表的user_id正确
                if user_id is not None and table_name == 'cookies':
                    # 更新所有导入的cookies的user_id
                    updated_rows = []
                    for row in rows:
                        row_dict = dict(zip(columns, row))
                        row_dict['user_id'] = user_id
                        updated_rows.append([row_dict[col] for col in columns])
                    rows = updated_rows

                # 构建插入语句
                placeholders = ','.join(['?' for _ in columns])

                if table_name == 'system_settings':
                    # 系统设置需要特殊处理，避免覆盖管理员密码；MySQL 保留字 key 需反引号
                    col_list = [f"`{c}`" if c == "key" else c for c in columns]
                    for row in rows:
                        if len(row) >= 1 and row[0] != 'admin_password_hash':
                            ex(cursor, f"INSERT INTO {table_name} ({','.join(col_list)}) VALUES ({placeholders})", row)
                else:
                    sql = f"INSERT INTO {table_name} ({','.join(columns)}) VALUES ({placeholders})"
                    if db.use_remote_for_auth():
                        sql = sql.replace('?', '%s')
                    cursor.executemany(sql, rows)

            # 提交事务
            conn.commit()
            logger.info("导入备份成功")
            return True

        except Exception as e:
            logger.error(f"导入备份失败: {e}")
            if conn is not None:
                conn.rollback()
            return False

# -------------------- 系统设置操作 --------------------
def get_system_setting(db, key: str) -> Optional[str]:
    """获取系统设置。进程内缓存同一 key 的查询结果，减少启动阶段重复远程请求。"""
    with db.lock:
        cache = getattr(db, "_system_setting_cache", None)
        if cache is not None and key in cache:
            return cache[key]
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT value FROM system_settings WHERE `key` = ?", (key,))
            result = cursor.fetchone()
            value = result[0] if result else None
            if getattr(db, "_system_setting_cache", None) is None:
                db._system_setting_cache = {}
            db._system_setting_cache[key] = value
            return value
        except Exception as e:
            logger.error(f"获取系统设置失败: {e}")
            return None


def set_system_setting(db, key: str, value: str, description: str = None) -> bool:
    """设置系统设置。写入后更新进程内缓存，保证后续 get 读到最新值。"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            if db.use_remote_for_auth():
                ex(cursor, "INSERT INTO system_settings (`key`, value, description, updated_at) VALUES (?, ?, ?, NOW()) ON DUPLICATE KEY UPDATE value=VALUES(value), description=VALUES(description), updated_at=NOW()", (key, value, description))
            else:
                ex(cursor, "INSERT OR REPLACE INTO system_settings (`key`, value, description, updated_at) VALUES (?, ?, ?, CURRENT_TIMESTAMP)", (key, value, description))
            conn.commit()
            if getattr(db, "_system_setting_cache", None) is not None:
                db._system_setting_cache[key] = value
            logger.debug(f"设置系统设置: {key}")
            return True
        except Exception as e:
            logger.error(f"设置系统设置失败: {e}")
            if conn is not None:
                conn.rollback()
            return False

def get_all_system_settings(db) -> Dict[str, str]:
    """获取所有系统设置"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT `key`, value FROM system_settings")

            settings = {}
            for row in cursor.fetchall():
                settings[row[0]] = row[1]

            return settings
        except Exception as e:
            logger.error(f"获取所有系统设置失败: {e}")
            return {}

# 管理员密码现在统一使用用户表管理，不再需要单独的方法

# ==================== 用户管理方法 ====================

def _user_row_to_dict(cursor, row) -> Dict[str, Any]:
    cols = [d[0] for d in cursor.description]
    return dict(zip(cols, row))


def can_create_user_with_role(db, creator_id: Optional[int], creator_role: Optional[str],
                              new_role: str, new_parent_user_id: Optional[int]) -> bool:
    """层级校验：谁可以创建谁。creator_id/creator_role 为 None 表示开放注册（仅允许创建 role=user, parent=None）。"""
    if creator_id is None or creator_role is None:
        return new_role == "user" and new_parent_user_id is None
    if creator_role == "super_admin":
        if new_role == "agent":
            return new_parent_user_id == creator_id
        if new_role == "user":
            return True  # 超管可创建任意下级，parent 由业务指定
        return False
    if creator_role == "agent":
        return new_role == "user" and new_parent_user_id == creator_id
    return False  # user 不能创建用户


def create_user(db, username: str, email: str, password: str,
                role: str = "user", parent_user_id: Optional[int] = None,
                creator_id: Optional[int] = None, creator_role: Optional[str] = None,
                real_name: str = "", phone: str = "") -> bool:
    """创建新用户。role/parent_user_id 由层级决定；注册用户未选代理商时默认归 admin（超管）管理。real_name/phone 为姓名、手机号。"""
    if not can_create_user_with_role(db, creator_id, creator_role, role, parent_user_id):
        logger.warning("创建用户层级校验不通过: creator=%s role=%s new_role=%s parent=%s", creator_id, creator_role, role, parent_user_id)
        return False
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            if role == "user" and parent_user_id is None:
                ex(cursor, "SELECT id FROM users WHERE role = ? ORDER BY id LIMIT 1", ("super_admin",))
                row = cursor.fetchone()
                if row:
                    parent_user_id = row[0]
                    logger.info("注册用户未选代理商，默认上级设为 admin(id=%s)", parent_user_id)
            password_hash = hashlib.sha256((password or '').encode('utf-8')).hexdigest()
            real_name = (real_name or "").strip()[:128]
            phone = (phone or "").strip()[:32]
            _col_pwd = "password_hash"  # 列名固定，避免误写成 ppassword_hash
            ex(cursor, f'''
            INSERT INTO users (username, email, {_col_pwd}, role, parent_user_id, real_name, phone)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (username, email, password_hash, role, parent_user_id, real_name, phone))
            conn.commit()
            logger.info(f"创建用户成功: {username} ({email}) role={role}")
            return True
        except Exception as e:
            err = str(e).lower()
            if "unique" in err or "duplicate" in err:
                logger.error("创建用户失败，用户名或邮箱已存在: %s", e)
            else:
                logger.error("创建用户失败: %s", e)
            if conn is not None:
                conn.rollback()
            return False

def get_user_by_username(db, username: str) -> Optional[Dict[str, Any]]:
    """根据用户名获取用户信息"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, '''
            SELECT id, username, email, password_hash, is_active, role, parent_user_id, created_at, updated_at
            FROM users WHERE username = ?
            ''', (username,))

            row = cursor.fetchone()
            if row:
                return _user_row_to_dict(cursor, row)
            return None
        except Exception as e:
            logger.error(f"获取用户信息失败: {e}")
            return None

def get_user_by_email(db, email: str) -> Optional[Dict[str, Any]]:
    """根据邮箱获取用户信息"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, '''
            SELECT id, username, email, password_hash, is_active, role, parent_user_id, created_at, updated_at
            FROM users WHERE email = ?
            ''', (email,))

            row = cursor.fetchone()
            if row:
                return _user_row_to_dict(cursor, row)
            return None
        except Exception as e:
            logger.error(f"获取用户信息失败: {e}")
            return None


def get_user_by_id(db, user_id: int) -> Optional[Dict[str, Any]]:
    """根据用户 id 获取用户信息（含 role、parent_user_id）。"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, '''
            SELECT id, username, email, password_hash, is_active, role, parent_user_id, created_at, updated_at
            FROM users WHERE id = ?
            ''', (user_id,))
            row = cursor.fetchone()
            if row:
                return _user_row_to_dict(cursor, row)
            return None
        except Exception as e:
            logger.error("获取用户信息失败: %s", e)
            return None


def get_users_by_ids(db, user_ids: List[int]) -> Dict[int, Dict[str, Any]]:
    """批量根据用户 id 获取用户信息，返回 id -> 用户字典。空列表或重复 id 只查一次。"""
    if not user_ids:
        return {}
    ids = list(dict.fromkeys(int(x) for x in user_ids if x is not None))
    if not ids:
        return {}
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            placeholders = ",".join("?" for _ in ids)
            ex(cursor, '''
            SELECT id, username, email, password_hash, is_active, role, parent_user_id, created_at, updated_at
            FROM users WHERE id IN (''' + placeholders + ''')
            ''', tuple(ids))
            rows = cursor.fetchall()
            cols = [d[0] for d in cursor.description]
            return {row[0]: dict(zip(cols, row)) for row in rows}
        except Exception as e:
            logger.error("批量获取用户信息失败: %s", e)
            return {}


def get_subordinate_user_ids(db, user_id: int) -> List[int]:
    """返回「当前用户 + 所有直接/间接下级」的 user_id 列表，用于代理商可见范围（上级拥下级权）。"""
    out = [user_id]
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            while True:
                placeholders = ",".join("?" for _ in out)
                ex(cursor, f"SELECT id FROM users WHERE parent_user_id IN ({placeholders})", tuple(out))
                rows = cursor.fetchall()
                added = [r[0] for r in rows if r and r[0] not in out]
                if not added:
                    break
                out = list(set(out) + set(added))
            return out
        except Exception as e:
            logger.error("获取下级用户 id 列表失败: %s", e)
            return [user_id]


def list_users_by_parent(db, parent_user_id: Optional[int]) -> List[Dict[str, Any]]:
    """列出直接下级用户。parent_user_id 为 None 时列出所有 parent_user_id IS NULL 的用户（顶级）。"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            if parent_user_id is None:
                ex(cursor, '''
                SELECT id, username, email, is_active, role, parent_user_id, created_at, updated_at
                FROM users WHERE parent_user_id IS NULL ORDER BY id
                ''')
            else:
                ex(cursor, '''
                SELECT id, username, email, is_active, role, parent_user_id, created_at, updated_at
                FROM users WHERE parent_user_id = ? ORDER BY id
                ''', (parent_user_id,))
            rows = cursor.fetchall()
            cols = [d[0] for d in cursor.description]
            return [dict(zip(cols, row)) for row in rows]
        except Exception as e:
            logger.error("列出下级用户失败: %s", e)
            return []


def get_all_users(db) -> List[Dict[str, Any]]:
    """列出所有用户（id, username, role），用于设备分配等下拉框。"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT id, username, role FROM users ORDER BY id")
            rows = cursor.fetchall()
            cols = [d[0] for d in cursor.description]
            return [dict(zip(cols, row)) for row in rows]
        except Exception as e:
            logger.error("列出用户失败: %s", e)
            return []


def get_all_users_for_admin(db) -> List[Dict[str, Any]]:
    """后台用户管理用：返回所有用户的 id, username, email, role, parent_user_id, is_active。"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, """
                SELECT id, username, email, role, parent_user_id, is_active, created_at
                FROM users ORDER BY COALESCE(parent_user_id, 0), id
            """)
            rows = cursor.fetchall()
            cols = [d[0] for d in cursor.description]
            return [dict(zip(cols, row)) for row in rows]
        except Exception as e:
            logger.error("列出用户(管理)失败: %s", e)
            return []


def update_user_parent(db, user_id: int, new_parent_user_id: Optional[int]) -> bool:
    """修改用户的上级（仅超管可调；超管无上级不可改；代理商上级只能为超管，注册用户上级为超管或代理商）。"""
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT id, role FROM users WHERE id = ?", (user_id,))
            row = cursor.fetchone()
            if not row:
                return False
            role = (row[1] or "").strip() if len(row) > 1 else ""
            if role == "super_admin":
                return False
            if new_parent_user_id is not None:
                ex(cursor, "SELECT id, role FROM users WHERE id = ?", (new_parent_user_id,))
                pr = cursor.fetchone()
                if not pr:
                    return False
                parent_role = (pr[1] or "").strip() if len(pr) > 1 else ""
                if role == "agent" and parent_role != "super_admin":
                    return False
                if role == "user" and parent_role not in ("super_admin", "agent"):
                    return False
            ex(cursor, "UPDATE users SET parent_user_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (new_parent_user_id, user_id))
            conn.commit()
            logger.info("用户 %s 上级已更新为 %s", user_id, new_parent_user_id)
            return True
        except Exception as e:
            logger.error("更新用户上级失败: %s", e)
            if conn is not None:
                conn.rollback()
            return False


def update_user_role(db, user_id: int, new_role: str, operator_id: Optional[int] = None, operator_role: Optional[str] = None) -> bool:
    """修改用户角色（仅超管可调；超管角色不可改；agent/user 可互相切换，可提升为 super_admin）。"""
    if (operator_role or "").strip() != "super_admin":
        return False
    new_role = (new_role or "").strip()
    if new_role not in ("agent", "user", "super_admin"):
        return False
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT id, role FROM users WHERE id = ?", (user_id,))
            row = cursor.fetchone()
            if not row:
                return False
            old_role = (row[1] or "").strip() if len(row) > 1 else ""
            if old_role == "super_admin":
                return False
            if old_role == new_role:
                return True
            new_parent_id = None
            if new_role == "super_admin":
                new_parent_id = None
            elif new_role == "agent":
                ex(cursor, "SELECT id FROM users WHERE role = ? ORDER BY id LIMIT 1", ("super_admin",))
                r = cursor.fetchone()
                new_parent_id = r[0] if r else None
            elif new_role == "user":
                ex(cursor, "SELECT id FROM users WHERE role = ? ORDER BY id LIMIT 1", ("super_admin",))
                r = cursor.fetchone()
                new_parent_id = r[0] if r else None
            ex(cursor, "UPDATE users SET role = ?, parent_user_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (new_role, new_parent_id, user_id))
            conn.commit()
            logger.info("用户 %s 角色已更新: %s -> %s", user_id, old_role, new_role)
            return True
        except Exception as e:
            logger.error("更新用户角色失败: %s", e)
            if conn is not None:
                conn.rollback()
            return False


def _dict_get_ignore_case(d: dict, key: str, default=None):
    """从字典按 key 取 value，忽略 key 大小写（兼容 MySQL 返回列名大小写差异，单文件/调试包一致）。"""
    if not d:
        return default
    key_lower = key.lower()
    for k, v in d.items():
        if (k or "").lower() == key_lower:
            return v
    return default


def verify_user_password(db, username: str, password: str) -> bool:
    """验证用户密码。统一用 utf-8 与 str 比较，避免打包/单文件环境下编码或类型不一致。列名大小写不敏感。"""
    user = get_user_by_username(db, username)
    if not user:
        return False
    stored = _dict_get_ignore_case(user, 'password_hash')
    if stored is None:
        return False
    if isinstance(stored, bytes):
        stored = stored.decode('utf-8')
    stored = (stored or '').strip()
    password_hash = hashlib.sha256((password or '').encode('utf-8')).hexdigest()
    is_active = _dict_get_ignore_case(user, 'is_active', True)
    if is_active is not None and isinstance(is_active, (int, float)):
        is_active = bool(is_active)
    elif is_active is not None and isinstance(is_active, str):
        is_active = is_active.strip().lower() not in ('0', 'false', 'no', '')
    else:
        is_active = True
    return stored == password_hash and is_active

def update_user_password(db, username: str, new_password: str) -> bool:
    """更新用户密码"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            password_hash = hashlib.sha256((new_password or '').encode('utf-8')).hexdigest()

            ex(cursor, '''
            UPDATE users SET password_hash = ?, updated_at = CURRENT_TIMESTAMP
            WHERE username = ?
            ''', (password_hash, username))

            if cursor.rowcount > 0:
                conn.commit()
                logger.info(f"用户 {username} 密码更新成功")
                return True
            else:
                logger.warning(f"用户 {username} 不存在，密码更新失败")
                return False

        except Exception as e:
            logger.error(f"更新用户密码失败: {e}")
            if conn is not None:
                conn.rollback()
            return False

def generate_verification_code(db) -> str:
    """生成6位数字验证码"""
    return ''.join(random.choices(string.digits, k=6))

def generate_captcha(db) -> Tuple[str, str]:
    """生成图形验证码
    返回: (验证码文本, base64编码的图片)
    """
    try:
        # 生成4位随机验证码（数字+字母）
        chars = string.ascii_uppercase + string.digits
        captcha_text = ''.join(random.choices(chars, k=4))

        # 创建图片
        width, height = 120, 40
        image = Image.new('RGB', (width, height), color='white')
        draw = ImageDraw.Draw(image)

        # 尝试使用系统字体，如果失败则使用默认字体
        try:
            # Windows系统字体
            font = ImageFont.truetype("arial.ttf", 20)
        except:
            try:
                # 备用字体
                font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 20)
            except:
                # 使用默认字体
                font = ImageFont.load_default()

        # 绘制验证码文本
        for i, char in enumerate(captcha_text):
            # 随机颜色
            color = (
                random.randint(0, 100),
                random.randint(0, 100),
                random.randint(0, 100)
            )

            # 随机位置（稍微偏移）
            x = 20 + i * 20 + random.randint(-3, 3)
            y = 8 + random.randint(-3, 3)

            draw.text((x, y), char, font=font, fill=color)

        # 添加干扰线
        for _ in range(3):
            start = (random.randint(0, width), random.randint(0, height))
            end = (random.randint(0, width), random.randint(0, height))
            draw.line([start, end], fill=(random.randint(100, 200), random.randint(100, 200), random.randint(100, 200)), width=1)

        # 添加干扰点
        for _ in range(20):
            x = random.randint(0, width)
            y = random.randint(0, height)
            draw.point((x, y), fill=(random.randint(0, 255), random.randint(0, 255), random.randint(0, 255)))

        # 转换为base64
        buffer = io.BytesIO()
        image.save(buffer, format='PNG')
        img_base64 = base64.b64encode(buffer.getvalue()).decode()

        return captcha_text, f"data:image/png;base64,{img_base64}"

    except Exception as e:
        logger.error(f"生成图形验证码失败: {e}")
        # 返回简单的文本验证码作为备用
        simple_code = ''.join(random.choices(string.digits, k=4))
        return simple_code, ""

def save_captcha(db, session_id: str, captcha_text: str, expires_minutes: int = 5) -> bool:
    """保存图形验证码"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            expires_at = time.time() + (expires_minutes * 60)

            # 删除该session的旧验证码
            ex(cursor, 'DELETE FROM captcha_codes WHERE session_id = ?', (session_id,))

            ex(cursor, '''
            INSERT INTO captcha_codes (session_id, code, expires_at)
            VALUES (?, ?, ?)
            ''', (session_id, captcha_text.upper(), expires_at))

            conn.commit()
            logger.debug(f"保存图形验证码成功: {session_id}")
            return True
        except Exception as e:
            logger.error(f"保存图形验证码失败: {e}")
            if conn is not None:
                conn.rollback()
            return False

def verify_captcha(db, session_id: str, user_input: str) -> bool:
    """验证图形验证码"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            current_time = time.time()

            # 查找有效的验证码
            ex(cursor, '''
            SELECT id FROM captcha_codes
            WHERE session_id = ? AND code = ? AND expires_at > ?
            ORDER BY created_at DESC LIMIT 1
            ''', (session_id, user_input.upper(), current_time))

            row = cursor.fetchone()
            if row:
                # 删除已使用的验证码
                ex(cursor, 'DELETE FROM captcha_codes WHERE id = ?', (row[0],))
                conn.commit()
                logger.debug(f"图形验证码验证成功: {session_id}")
                return True
            else:
                logger.warning(f"图形验证码验证失败: {session_id} - {user_input}")
                return False
        except Exception as e:
            logger.error(f"验证图形验证码失败: {e}")
            return False

def save_verification_code(db, email: str, code: str, code_type: str = 'register', expires_minutes: int = 10) -> bool:
    """保存邮箱验证码"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            expires_at = time.time() + (expires_minutes * 60)

            ex(cursor, '''
            INSERT INTO email_verifications (email, code, type, expires_at)
            VALUES (?, ?, ?, ?)
            ''', (email, code, code_type, expires_at))

            conn.commit()
            logger.info(f"保存验证码成功: {email} ({code_type})")
            return True
        except Exception as e:
            logger.error(f"保存验证码失败: {e}")
            if conn is not None:
                conn.rollback()
            return False

def verify_email_code(db, email: str, code: str, code_type: str = 'register') -> bool:
    """验证邮箱验证码"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            current_time = time.time()

            # 查找有效的验证码
            ex(cursor, '''
            SELECT id FROM email_verifications
            WHERE email = ? AND code = ? AND type = ? AND expires_at > ? AND used = FALSE
            ORDER BY created_at DESC LIMIT 1
            ''', (email, code, code_type, current_time))

            row = cursor.fetchone()
            if row:
                # 标记验证码为已使用
                ex(cursor, '''
                UPDATE email_verifications SET used = TRUE WHERE id = ?
                ''', (row[0],))
                conn.commit()
                logger.info(f"验证码验证成功: {email} ({code_type})")
                return True
            else:
                logger.warning(f"验证码验证失败: {email} - {code} ({code_type})")
                return False
        except Exception as e:
            logger.error(f"验证邮箱验证码失败: {e}")
            return False

async def send_verification_email(db, email: str, code: str) -> bool:
    """发送验证码邮件"""
    try:
        subject = "闲鱼自动回复系统 - 邮箱验证码"
        # 使用简单的纯文本邮件内容
        text_content = f"""【闲鱼自动回复系统】邮箱验证码

您好！

感谢您使用闲鱼自动回复系统。为了确保账户安全，请使用以下验证码完成邮箱验证：

验证码：{code}

重要提醒：
• 验证码有效期为 10 分钟，请及时使用
• 请勿将验证码分享给任何人
• 如非本人操作，请忽略此邮件
• 系统不会主动索要您的验证码

如果您在使用过程中遇到任何问题，请联系我们的技术支持团队。
感谢您选择闲鱼自动回复系统！

---
此邮件由系统自动发送，请勿直接回复
© 2025 闲鱼自动回复系统"""

        # 使用GET请求发送邮件
        api_url = "https://dy.zhinianboke.com/api/emailSend"
        params = {
            'subject': subject,
            'receiveUser': email,
            'sendHtml': text_content
        }

        async with aiohttp.ClientSession() as session:
            try:
                logger.info(f"发送验证码邮件: {email}")
                async with session.get(api_url, params=params, timeout=15) as response:
                    response_text = await response.text()
                    logger.info(f"邮件API响应: {response.status}")

                    if response.status == 200:
                        logger.info(f"验证码邮件发送成功: {email}")
                        return True
                    else:
                        logger.error(f"验证码邮件发送失败: {email}, 状态码: {response.status}, 响应: {response_text[:200]}")
                        return False
            except Exception as e:
                logger.error(f"邮件发送异常: {email}, 错误: {e}")
                return False

    except Exception as e:
        logger.error(f"发送验证码邮件异常: {e}")
        return False


def get_user_settings(db, user_id: int):
    """获取用户的所有设置"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, '''
            SELECT `key`, value, description, updated_at
            FROM user_settings
            WHERE user_id = ?
            ORDER BY `key`
            ''', (user_id,))

            settings = {}
            for row in cursor.fetchall():
                settings[row[0]] = {
                    'value': row[1],
                    'description': row[2],
                    'updated_at': row[3]
                }

            return settings
        except Exception as e:
            logger.error(f"获取用户设置失败: {e}")
            return {}

def get_user_setting(db, user_id: int, key: str):
    """获取用户的特定设置（MySQL 中 key 为保留字，用反引号转义）。"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, '''
            SELECT value, description, updated_at
            FROM user_settings
            WHERE user_id = ? AND `key` = ?
            ''', (user_id, key))

            row = cursor.fetchone()
            if row:
                return {
                    'key': key,
                    'value': row[0],
                    'description': row[1],
                    'updated_at': row[2]
                }
            return None
        except Exception as e:
            logger.error(f"获取用户设置失败: {e}")
            return None

def set_user_setting(db, user_id: int, key: str, value: str, description: str = None):
    """设置用户配置（MySQL 用 ON DUPLICATE KEY UPDATE，key 为保留字需反引号）。"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            if db.use_remote_for_auth():
                ex(cursor, '''
                INSERT INTO user_settings (user_id, `key`, value, description, updated_at)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON DUPLICATE KEY UPDATE value = VALUES(value), description = VALUES(description), updated_at = CURRENT_TIMESTAMP
                ''', (user_id, key, value, description))
            else:
                ex(cursor, '''
                INSERT OR REPLACE INTO user_settings (user_id, `key`, value, description, updated_at)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                ''', (user_id, key, value, description))

            conn.commit()
            logger.info(f"用户设置更新成功: user_id={user_id}, key={key}")
            return True
        except Exception as e:
            logger.error(f"设置用户配置失败: {e}")
            if conn is not None:
                conn.rollback()
            return False

# ==================== 管理员专用方法 ====================

def get_all_users(db):
    """获取所有用户信息（管理员专用）"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, '''
            SELECT id, username, email, created_at, updated_at
            FROM users
            ORDER BY created_at DESC
            ''')

            users = []
            for row in cursor.fetchall():
                users.append({
                    'id': row[0],
                    'username': row[1],
                    'email': row[2],
                    'created_at': row[3],
                    'updated_at': row[4]
                })

            return users
        except Exception as e:
            logger.error(f"获取所有用户失败: {e}")
            return []

def delete_user_and_data(db, user_id: int):
    """删除用户及其所有相关数据"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)

            # 开始事务
            ex(cursor, 'BEGIN TRANSACTION')

            # 删除用户相关的所有数据
            # 1. 删除用户设置
            ex(cursor, 'DELETE FROM user_settings WHERE user_id = ?', (user_id,))

            # 2. 删除用户的卡券
            ex(cursor, 'DELETE FROM cards WHERE user_id = ?', (user_id,))

            # 3. 删除用户的发货规则
            ex(cursor, 'DELETE FROM delivery_rules WHERE user_id = ?', (user_id,))

            # 4. 删除用户的通知渠道
            ex(cursor, 'DELETE FROM notification_channels WHERE user_id = ?', (user_id,))

            # 5. 删除用户的Cookie
            ex(cursor, 'DELETE FROM cookies WHERE user_id = ?', (user_id,))

            # 6. 删除用户的关键字
            ex(cursor, 'DELETE FROM keywords WHERE cookie_id IN (SELECT id FROM cookies WHERE user_id = ?)', (user_id,))

            # 7. 删除用户的默认回复
            ex(cursor, 'DELETE FROM default_replies WHERE cookie_id IN (SELECT id FROM cookies WHERE user_id = ?)', (user_id,))

            # 8. 删除用户的AI回复设置
            ex(cursor, 'DELETE FROM ai_reply_settings WHERE cookie_id IN (SELECT id FROM cookies WHERE user_id = ?)', (user_id,))

            # 9. 删除用户的消息通知
            ex(cursor, 'DELETE FROM message_notifications WHERE cookie_id IN (SELECT id FROM cookies WHERE user_id = ?)', (user_id,))

            # 10. 最后删除用户本身
            ex(cursor, 'DELETE FROM users WHERE id = ?', (user_id,))

            # 提交事务
            ex(cursor, 'COMMIT')

            logger.info(f"用户及相关数据删除成功: user_id={user_id}")
            return True

        except Exception as e:
            # 回滚事务
            ex(cursor, 'ROLLBACK')
            logger.error(f"删除用户及相关数据失败: {e}")
            return False

# -------------------- 采集发布表 collected_items --------------------
