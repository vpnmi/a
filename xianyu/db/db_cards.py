# cards 域，由 db_manager 委托调用
from typing import List, Dict, Optional, Any, Tuple
from loguru import logger

# ==================== 卡券管理方法 ====================

def create_card(db, name: str, card_type: str, api_config=None,
               text_content: str = None, data_content: str = None,
               description: str = None, enabled: bool = True, delay_seconds: int = 0,
               is_multi_spec: bool = False, spec_name: str = None, spec_value: str = None,
               user_id: int = None):
    """创建新卡券（支持多规格）"""
    with db.lock:
        try:
            # 验证多规格参数
            if is_multi_spec:
                if not spec_name or not spec_value:
                    raise ValueError("多规格卡券必须提供规格名称和规格值")

                # 检查唯一性：卡券名称+规格名称+规格值
                cursor = db.conn.cursor()
                cursor.execute('''
                SELECT COUNT(*) FROM cards
                WHERE name = ? AND spec_name = ? AND spec_value = ? AND user_id = ?
                ''', (name, spec_name, spec_value, user_id))

                if cursor.fetchone()[0] > 0:
                    raise ValueError(f"卡券已存在：{name} - {spec_name}:{spec_value}")
            else:
                # 检查唯一性：仅卡券名称
                cursor = db.conn.cursor()
                cursor.execute('''
                SELECT COUNT(*) FROM cards
                WHERE name = ? AND (is_multi_spec = 0 OR is_multi_spec IS NULL) AND user_id = ?
                ''', (name, user_id))

                if cursor.fetchone()[0] > 0:
                    raise ValueError(f"卡券名称已存在：{name}")

            # 处理api_config参数 - 如果是字典则转换为JSON字符串
            api_config_str = None
            if api_config is not None:
                if isinstance(api_config, dict):
                    import json
                    api_config_str = json.dumps(api_config)
                else:
                    api_config_str = str(api_config)

            cursor.execute('''
            INSERT INTO cards (name, type, api_config, text_content, data_content,
                             description, enabled, delay_seconds, is_multi_spec,
                             spec_name, spec_value, user_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (name, card_type, api_config_str, text_content, data_content,
                  description, enabled, delay_seconds, is_multi_spec,
                  spec_name, spec_value, user_id))
            db.conn.commit()
            card_id = cursor.lastrowid

            if is_multi_spec:
                logger.info(f"创建多规格卡券成功: {name} - {spec_name}:{spec_value} (ID: {card_id})")
            else:
                logger.info(f"创建卡券成功: {name} (ID: {card_id})")
            return card_id
        except Exception as e:
            logger.error(f"创建卡券失败: {e}")
            raise

def get_all_cards(db, user_id: int = None):
    """获取所有卡券（支持用户隔离）"""
    with db.lock:
        try:
            cursor = db.conn.cursor()
            if user_id is not None:
                cursor.execute('''
                SELECT id, name, type, api_config, text_content, data_content,
                       description, enabled, delay_seconds, is_multi_spec,
                       spec_name, spec_value, created_at, updated_at
                FROM cards
                WHERE user_id = ?
                ORDER BY created_at DESC
                ''', (user_id,))
            else:
                cursor.execute('''
                SELECT id, name, type, api_config, text_content, data_content,
                       description, enabled, delay_seconds, is_multi_spec,
                       spec_name, spec_value, created_at, updated_at
                FROM cards
                ORDER BY created_at DESC
                ''')

            cards = []
            for row in cursor.fetchall():
                # 解析api_config JSON字符串
                api_config = row[3]
                if api_config:
                    try:
                        import json
                        api_config = json.loads(api_config)
                    except (json.JSONDecodeError, TypeError):
                        # 如果解析失败，保持原始字符串
                        pass

                cards.append({
                    'id': row[0],
                    'name': row[1],
                    'type': row[2],
                    'api_config': api_config,
                    'text_content': row[4],
                    'data_content': row[5],
                    'description': row[6],
                    'enabled': bool(row[7]),
                    'delay_seconds': row[8] or 0,
                    'is_multi_spec': bool(row[9]) if row[9] is not None else False,
                    'spec_name': row[10],
                    'spec_value': row[11],
                    'created_at': row[12],
                    'updated_at': row[13]
                })

            return cards
        except Exception as e:
            logger.error(f"获取卡券列表失败: {e}")
            return []

def get_card_by_id(db, card_id: int, user_id: int = None):
    """根据ID获取卡券（支持用户隔离）"""
    with db.lock:
        try:
            cursor = db.conn.cursor()
            if user_id is not None:
                cursor.execute('''
                SELECT id, name, type, api_config, text_content, data_content,
                       description, enabled, delay_seconds, is_multi_spec,
                       spec_name, spec_value, created_at, updated_at
                FROM cards WHERE id = ? AND user_id = ?
                ''', (card_id, user_id))
            else:
                cursor.execute('''
                SELECT id, name, type, api_config, text_content, data_content,
                       description, enabled, delay_seconds, is_multi_spec,
                       spec_name, spec_value, created_at, updated_at
                FROM cards WHERE id = ?
                ''', (card_id,))

            row = cursor.fetchone()
            if row:
                # 解析api_config JSON字符串
                api_config = row[3]
                if api_config:
                    try:
                        import json
                        api_config = json.loads(api_config)
                    except (json.JSONDecodeError, TypeError):
                        # 如果解析失败，保持原始字符串
                        pass

                return {
                    'id': row[0],
                    'name': row[1],
                    'type': row[2],
                    'api_config': api_config,
                    'text_content': row[4],
                    'data_content': row[5],
                    'description': row[6],
                    'enabled': bool(row[7]),
                    'delay_seconds': row[8] or 0,
                    'is_multi_spec': bool(row[9]) if row[9] is not None else False,
                    'spec_name': row[10],
                    'spec_value': row[11],
                    'created_at': row[12],
                    'updated_at': row[13]
                }
            return None
        except Exception as e:
            logger.error(f"获取卡券失败: {e}")
            return None

def update_card(db, card_id: int, name: str = None, card_type: str = None,
               api_config=None, text_content: str = None, data_content: str = None,
               description: str = None, enabled: bool = None, delay_seconds: int = None,
               is_multi_spec: bool = None, spec_name: str = None, spec_value: str = None):
    """更新卡券"""
    with db.lock:
        try:
            # 处理api_config参数
            api_config_str = None
            if api_config is not None:
                if isinstance(api_config, dict):
                    import json
                    api_config_str = json.dumps(api_config)
                else:
                    api_config_str = str(api_config)

            cursor = db.conn.cursor()

            # 构建更新语句
            update_fields = []
            params = []

            if name is not None:
                update_fields.append("name = ?")
                params.append(name)
            if card_type is not None:
                update_fields.append("type = ?")
                params.append(card_type)
            if api_config_str is not None:
                update_fields.append("api_config = ?")
                params.append(api_config_str)
            if text_content is not None:
                update_fields.append("text_content = ?")
                params.append(text_content)
            if data_content is not None:
                update_fields.append("data_content = ?")
                params.append(data_content)
            if description is not None:
                update_fields.append("description = ?")
                params.append(description)
            if enabled is not None:
                update_fields.append("enabled = ?")
                params.append(enabled)
            if delay_seconds is not None:
                update_fields.append("delay_seconds = ?")
                params.append(delay_seconds)
            if is_multi_spec is not None:
                update_fields.append("is_multi_spec = ?")
                params.append(is_multi_spec)
            if spec_name is not None:
                update_fields.append("spec_name = ?")
                params.append(spec_name)
            if spec_value is not None:
                update_fields.append("spec_value = ?")
                params.append(spec_value)

            if not update_fields:
                return True  # 没有需要更新的字段

            update_fields.append("updated_at = CURRENT_TIMESTAMP")
            params.append(card_id)

            sql = f"UPDATE cards SET {', '.join(update_fields)} WHERE id = ?"
            db._execute_sql(cursor, sql, params)

            if cursor.rowcount > 0:
                db.conn.commit()
                logger.info(f"更新卡券成功: ID {card_id}")
                return True
            else:
                return False  # 没有找到对应的记录

        except Exception as e:
            logger.error(f"更新卡券失败: {e}")
            db.conn.rollback()
            raise

# ==================== 自动发货规则方法 ====================

def create_delivery_rule(db, keyword: str, card_id: int, delivery_count: int = 1,
                       enabled: bool = True, description: str = None, user_id: int = None):
    """创建发货规则"""
    with db.lock:
        try:
            cursor = db.conn.cursor()
            cursor.execute('''
            INSERT INTO delivery_rules (keyword, card_id, delivery_count, enabled, description, user_id)
            VALUES (?, ?, ?, ?, ?, ?)
            ''', (keyword, card_id, delivery_count, enabled, description, user_id))
            db.conn.commit()
            rule_id = cursor.lastrowid
            logger.info(f"创建发货规则成功: {keyword} -> 卡券ID {card_id} (规则ID: {rule_id})")
            return rule_id
        except Exception as e:
            logger.error(f"创建发货规则失败: {e}")
            raise

def get_all_delivery_rules(db, user_id: int = None):
    """获取所有发货规则"""
    with db.lock:
        try:
            cursor = db.conn.cursor()
            if user_id is not None:
                cursor.execute('''
                SELECT dr.id, dr.keyword, dr.card_id, dr.delivery_count, dr.enabled,
                       dr.description, dr.delivery_times, dr.created_at, dr.updated_at,
                       c.name as card_name, c.type as card_type,
                       c.is_multi_spec, c.spec_name, c.spec_value
                FROM delivery_rules dr
                LEFT JOIN cards c ON dr.card_id = c.id
                WHERE dr.user_id = ?
                ORDER BY dr.created_at DESC
                ''', (user_id,))
            else:
                cursor.execute('''
                SELECT dr.id, dr.keyword, dr.card_id, dr.delivery_count, dr.enabled,
                       dr.description, dr.delivery_times, dr.created_at, dr.updated_at,
                       c.name as card_name, c.type as card_type,
                       c.is_multi_spec, c.spec_name, c.spec_value
                FROM delivery_rules dr
                LEFT JOIN cards c ON dr.card_id = c.id
                ORDER BY dr.created_at DESC
                ''')

            rules = []
            for row in cursor.fetchall():
                rules.append({
                    'id': row[0],
                    'keyword': row[1],
                    'card_id': row[2],
                    'delivery_count': row[3],
                    'enabled': bool(row[4]),
                    'description': row[5],
                    'delivery_times': row[6],
                    'created_at': row[7],
                    'updated_at': row[8],
                    'card_name': row[9],
                    'card_type': row[10],
                    'is_multi_spec': bool(row[11]) if row[11] is not None else False,
                    'spec_name': row[12],
                    'spec_value': row[13]
                })

            return rules
        except Exception as e:
            logger.error(f"获取发货规则列表失败: {e}")
            return []

def get_delivery_rules_by_keyword(db, keyword: str):
    """根据关键字获取匹配的发货规则"""
    with db.lock:
        try:
            cursor = db.conn.cursor()
            # 使用更灵活的匹配方式：既支持商品内容包含关键字，也支持关键字包含在商品内容中
            cursor.execute('''
            SELECT dr.id, dr.keyword, dr.card_id, dr.delivery_count, dr.enabled,
                   dr.description, dr.delivery_times,
                   c.name as card_name, c.type as card_type, c.api_config,
                   c.text_content, c.data_content, c.enabled as card_enabled, c.description as card_description,
                   c.delay_seconds as card_delay_seconds
            FROM delivery_rules dr
            LEFT JOIN cards c ON dr.card_id = c.id
            WHERE dr.enabled = 1 AND c.enabled = 1
            AND (? LIKE '%' || dr.keyword || '%' OR dr.keyword LIKE '%' || ? || '%')
            ORDER BY
                CASE
                    WHEN ? LIKE '%' || dr.keyword || '%' THEN LENGTH(dr.keyword)
                    ELSE LENGTH(dr.keyword) / 2
                END DESC,
                dr.id ASC
            ''', (keyword, keyword, keyword))

            rules = []
            for row in cursor.fetchall():
                # 解析api_config JSON字符串
                api_config = row[9]
                if api_config:
                    try:
                        import json
                        api_config = json.loads(api_config)
                    except (json.JSONDecodeError, TypeError):
                        # 如果解析失败，保持原始字符串
                        pass

                rules.append({
                    'id': row[0],
                    'keyword': row[1],
                    'card_id': row[2],
                    'delivery_count': row[3],
                    'enabled': bool(row[4]),
                    'description': row[5],
                    'delivery_times': row[6],
                    'card_name': row[7],
                    'card_type': row[8],
                    'api_config': api_config,  # 修复字段名
                    'text_content': row[10],
                    'data_content': row[11],
                    'card_enabled': bool(row[12]),
                    'card_description': row[13],  # 卡券备注信息
                    'card_delay_seconds': row[14] or 0  # 延时秒数
                })

            return rules
        except Exception as e:
            logger.error(f"根据关键字获取发货规则失败: {e}")
            return []

def get_delivery_rule_by_id(db, rule_id: int, user_id: int = None):
    """根据ID获取发货规则（支持用户隔离）"""
    with db.lock:
        try:
            cursor = db.conn.cursor()
            if user_id is not None:
                db._execute_sql(cursor, '''
                SELECT dr.id, dr.keyword, dr.card_id, dr.delivery_count, dr.enabled,
                       dr.description, dr.delivery_times, dr.created_at, dr.updated_at,
                       c.name as card_name, c.type as card_type
                FROM delivery_rules dr
                LEFT JOIN cards c ON dr.card_id = c.id
                WHERE dr.id = ? AND dr.user_id = ?
                ''', (rule_id, user_id))
            else:
                db._execute_sql(cursor, '''
                SELECT dr.id, dr.keyword, dr.card_id, dr.delivery_count, dr.enabled,
                       dr.description, dr.delivery_times, dr.created_at, dr.updated_at,
                       c.name as card_name, c.type as card_type
                FROM delivery_rules dr
                LEFT JOIN cards c ON dr.card_id = c.id
                WHERE dr.id = ?
                ''', (rule_id,))

            row = cursor.fetchone()
            if row:
                return {
                    'id': row[0],
                    'keyword': row[1],
                    'card_id': row[2],
                    'delivery_count': row[3],
                    'enabled': bool(row[4]),
                    'description': row[5],
                    'delivery_times': row[6],
                    'created_at': row[7],
                    'updated_at': row[8],
                    'card_name': row[9],
                    'card_type': row[10]
                }
            return None
        except Exception as e:
            logger.error(f"获取发货规则失败: {e}")
            return None

def update_delivery_rule(db, rule_id: int, keyword: str = None, card_id: int = None,
                       delivery_count: int = None, enabled: bool = None,
                       description: str = None, user_id: int = None):
    """更新发货规则（支持用户隔离）"""
    with db.lock:
        try:
            cursor = db.conn.cursor()

            # 构建更新语句
            update_fields = []
            params = []

            if keyword is not None:
                update_fields.append("keyword = ?")
                params.append(keyword)
            if card_id is not None:
                update_fields.append("card_id = ?")
                params.append(card_id)
            if delivery_count is not None:
                update_fields.append("delivery_count = ?")
                params.append(delivery_count)
            if enabled is not None:
                update_fields.append("enabled = ?")
                params.append(enabled)
            if description is not None:
                update_fields.append("description = ?")
                params.append(description)

            if not update_fields:
                return True  # 没有需要更新的字段

            update_fields.append("updated_at = CURRENT_TIMESTAMP")
            params.append(rule_id)

            if user_id is not None:
                params.append(user_id)
                sql = f"UPDATE delivery_rules SET {', '.join(update_fields)} WHERE id = ? AND user_id = ?"
            else:
                sql = f"UPDATE delivery_rules SET {', '.join(update_fields)} WHERE id = ?"

            db._execute_sql(cursor, sql, params)

            if cursor.rowcount > 0:
                db.conn.commit()
                logger.info(f"更新发货规则成功: ID {rule_id}")
                return True
            else:
                return False  # 没有找到对应的记录

        except Exception as e:
            logger.error(f"更新发货规则失败: {e}")
            db.conn.rollback()
            raise

def increment_delivery_times(db, rule_id: int):
    """增加发货次数"""
    with db.lock:
        try:
            cursor = db.conn.cursor()
            cursor.execute('''
            UPDATE delivery_rules
            SET delivery_times = delivery_times + 1, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            ''', (rule_id,))
            db.conn.commit()
            logger.debug(f"发货规则 {rule_id} 发货次数已增加")
        except Exception as e:
            logger.error(f"更新发货次数失败: {e}")

def get_delivery_rules_by_keyword_and_spec(db, keyword: str, spec_name: str = None, spec_value: str = None):
    """根据关键字和规格信息获取匹配的发货规则（支持多规格）"""
    with db.lock:
        try:
            cursor = db.conn.cursor()

            # 优先匹配：卡券名称+规格名称+规格值
            if spec_name and spec_value:
                cursor.execute('''
                SELECT dr.id, dr.keyword, dr.card_id, dr.delivery_count, dr.enabled,
                       dr.description, dr.delivery_times,
                       c.name as card_name, c.type as card_type, c.api_config,
                       c.text_content, c.data_content, c.enabled as card_enabled,
                       c.description as card_description, c.delay_seconds as card_delay_seconds,
                       c.is_multi_spec, c.spec_name, c.spec_value
                FROM delivery_rules dr
                LEFT JOIN cards c ON dr.card_id = c.id
                WHERE dr.enabled = 1 AND c.enabled = 1
                AND (? LIKE '%' || dr.keyword || '%' OR dr.keyword LIKE '%' || ? || '%')
                AND c.is_multi_spec = 1 AND c.spec_name = ? AND c.spec_value = ?
                ORDER BY
                    CASE
                        WHEN ? LIKE '%' || dr.keyword || '%' THEN LENGTH(dr.keyword)
                        ELSE LENGTH(dr.keyword) / 2
                    END DESC,
                    dr.delivery_times ASC
                ''', (keyword, keyword, spec_name, spec_value, keyword))

                rules = []
                for row in cursor.fetchall():
                    # 解析api_config JSON字符串
                    api_config = row[9]
                    if api_config:
                        try:
                            import json
                            api_config = json.loads(api_config)
                        except (json.JSONDecodeError, TypeError):
                            # 如果解析失败，保持原始字符串
                            pass

                    rules.append({
                        'id': row[0],
                        'keyword': row[1],
                        'card_id': row[2],
                        'delivery_count': row[3],
                        'enabled': bool(row[4]),
                        'description': row[5],
                        'delivery_times': row[6] or 0,
                        'card_name': row[7],
                        'card_type': row[8],
                        'api_config': api_config,
                        'text_content': row[10],
                        'data_content': row[11],
                        'card_enabled': bool(row[12]),
                        'card_description': row[13],
                        'card_delay_seconds': row[14] or 0,
                        'is_multi_spec': bool(row[15]),
                        'spec_name': row[16],
                        'spec_value': row[17]
                    })

                if rules:
                    logger.info(f"找到多规格匹配规则: {keyword} - {spec_name}:{spec_value}")
                    return rules

            # 兜底匹配：仅卡券名称
            cursor.execute('''
            SELECT dr.id, dr.keyword, dr.card_id, dr.delivery_count, dr.enabled,
                   dr.description, dr.delivery_times,
                   c.name as card_name, c.type as card_type, c.api_config,
                   c.text_content, c.data_content, c.enabled as card_enabled,
                   c.description as card_description, c.delay_seconds as card_delay_seconds,
                   c.is_multi_spec, c.spec_name, c.spec_value
            FROM delivery_rules dr
            LEFT JOIN cards c ON dr.card_id = c.id
            WHERE dr.enabled = 1 AND c.enabled = 1
            AND (? LIKE '%' || dr.keyword || '%' OR dr.keyword LIKE '%' || ? || '%')
            AND (c.is_multi_spec = 0 OR c.is_multi_spec IS NULL)
            ORDER BY
                CASE
                    WHEN ? LIKE '%' || dr.keyword || '%' THEN LENGTH(dr.keyword)
                    ELSE LENGTH(dr.keyword) / 2
                END DESC,
                dr.delivery_times ASC
            ''', (keyword, keyword, keyword))

            rules = []
            for row in cursor.fetchall():
                # 解析api_config JSON字符串
                api_config = row[9]
                if api_config:
                    try:
                        import json
                        api_config = json.loads(api_config)
                    except (json.JSONDecodeError, TypeError):
                        # 如果解析失败，保持原始字符串
                        pass

                rules.append({
                    'id': row[0],
                    'keyword': row[1],
                    'card_id': row[2],
                    'delivery_count': row[3],
                    'enabled': bool(row[4]),
                    'description': row[5],
                    'delivery_times': row[6] or 0,
                    'card_name': row[7],
                    'card_type': row[8],
                    'api_config': api_config,
                    'text_content': row[10],
                    'data_content': row[11],
                    'card_enabled': bool(row[12]),
                    'card_description': row[13],
                    'card_delay_seconds': row[14] or 0,
                    'is_multi_spec': bool(row[15]) if row[15] is not None else False,
                    'spec_name': row[16],
                    'spec_value': row[17]
                })

            if rules:
                logger.info(f"找到兜底匹配规则: {keyword}")
            else:
                logger.info(f"未找到匹配规则: {keyword}")

            return rules

        except Exception as e:
            logger.error(f"获取发货规则失败: {e}")
            return []

def delete_card(db, card_id: int):
    """删除卡券"""
    with db.lock:
        try:
            cursor = db.conn.cursor()
            db._execute_sql(cursor, "DELETE FROM cards WHERE id = ?", (card_id,))

            if cursor.rowcount > 0:
                db.conn.commit()
                logger.info(f"删除卡券成功: ID {card_id}")
                return True
            else:
                return False  # 没有找到对应的记录

        except Exception as e:
            logger.error(f"删除卡券失败: {e}")
            db.conn.rollback()
            raise

def delete_delivery_rule(db, rule_id: int, user_id: int = None):
    """删除发货规则（支持用户隔离）"""
    with db.lock:
        try:
            cursor = db.conn.cursor()
            if user_id is not None:
                db._execute_sql(cursor, "DELETE FROM delivery_rules WHERE id = ? AND user_id = ?", (rule_id, user_id))
            else:
                db._execute_sql(cursor, "DELETE FROM delivery_rules WHERE id = ?", (rule_id,))

            if cursor.rowcount > 0:
                db.conn.commit()
                logger.info(f"删除发货规则成功: ID {rule_id} (用户ID: {user_id})")
                return True
            else:
                return False  # 没有找到对应的记录

        except Exception as e:
            logger.error(f"删除发货规则失败: {e}")
            db.conn.rollback()
            raise

def consume_batch_data(db, card_id: int):
    """消费批量数据的第一条记录（线程安全）"""
    with db.lock:
        try:
            cursor = db.conn.cursor()

            # 获取卡券的批量数据
            db._execute_sql(cursor, "SELECT data_content FROM cards WHERE id = ? AND type = 'data'", (card_id,))
            result = cursor.fetchone()

            if not result or not result[0]:
                logger.warning(f"卡券 {card_id} 没有批量数据")
                return None

            data_content = result[0]
            lines = [line.strip() for line in data_content.split('\n') if line.strip()]

            if not lines:
                logger.warning(f"卡券 {card_id} 批量数据为空")
                return None

            # 获取第一条数据
            first_line = lines[0]

            # 移除第一条数据，更新数据库
            remaining_lines = lines[1:]
            new_data_content = '\n'.join(remaining_lines)

            cursor.execute('''
            UPDATE cards
            SET data_content = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            ''', (new_data_content, card_id))

            db.conn.commit()

            logger.info(f"消费批量数据成功: 卡券ID={card_id}, 剩余={len(remaining_lines)}条")
            return first_line

        except Exception as e:
            logger.error(f"消费批量数据失败: {e}")
            db.conn.rollback()
            return None

# ==================== 商品信息管理 ====================

