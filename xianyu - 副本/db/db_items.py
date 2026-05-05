# items 域，由 db_manager 委托调用
from typing import List, Dict, Optional, Any, Tuple
from loguru import logger

def batch_save_item_basic_info(db, items_data: list) -> int:
    """批量保存商品基本信息（并发安全）

    Args:
        items_data: 商品数据列表，每个元素包含 cookie_id, item_id, item_title 等字段

    Returns:
        int: 成功保存的商品数量
    """
    if not items_data:
        return 0

    success_count = 0
    try:
        with db.lock:
            cursor = db.conn.cursor()

            # 使用事务批量处理
            cursor.execute('BEGIN TRANSACTION')

            for item_data in items_data:
                try:
                    cookie_id = item_data.get('cookie_id')
                    item_id = item_data.get('item_id')
                    item_title = item_data.get('item_title', '')
                    item_description = item_data.get('item_description', '')
                    item_category = item_data.get('item_category', '')
                    item_price = item_data.get('item_price', '')
                    item_detail = item_data.get('item_detail', '')

                    if not cookie_id or not item_id:
                        continue

                    # 使用 INSERT OR IGNORE + UPDATE 模式
                    cursor.execute('''
                    INSERT OR IGNORE INTO item_info (cookie_id, item_id, item_title, item_description,
                                                   item_category, item_price, item_detail, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                    ''', (cookie_id, item_id, item_title, item_description,
                          item_category, item_price, item_detail))

                    if cursor.rowcount == 0:
                        # 记录已存在，进行条件更新
                        update_sql = '''
                        UPDATE item_info SET
                            item_title = CASE WHEN (item_title IS NULL OR item_title = '') AND ? != '' THEN ? ELSE item_title END,
                            item_description = CASE WHEN (item_description IS NULL OR item_description = '') AND ? != '' THEN ? ELSE item_description END,
                            item_category = CASE WHEN (item_category IS NULL OR item_category = '') AND ? != '' THEN ? ELSE item_category END,
                            item_price = CASE WHEN (item_price IS NULL OR item_price = '') AND ? != '' THEN ? ELSE item_price END,
                            item_detail = CASE WHEN (item_detail IS NULL OR item_detail = '' OR TRIM(item_detail) = '') AND ? != '' THEN ? ELSE item_detail END,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE cookie_id = ? AND item_id = ?
                        '''
                        db._execute_sql(cursor, update_sql, (
                            item_title, item_title,
                            item_description, item_description,
                            item_category, item_category,
                            item_price, item_price,
                            item_detail, item_detail,
                            cookie_id, item_id
                        ))

                    success_count += 1

                except Exception as item_e:
                    logger.warning(f"批量保存单个商品失败 {item_data.get('item_id', 'unknown')}: {item_e}")
                    continue

            cursor.execute('COMMIT')
            logger.info(f"批量保存商品信息完成: {success_count}/{len(items_data)} 个商品")
            return success_count

    except Exception as e:
        logger.error(f"批量保存商品信息失败: {e}")
        try:
            cursor.execute('ROLLBACK')
        except:
            pass
        return success_count

def delete_item_info(db, cookie_id: str, item_id: str) -> bool:
    """删除商品信息

    Args:
        cookie_id: Cookie ID
        item_id: 商品ID

    Returns:
        bool: 操作是否成功
    """
    try:
        with db.lock:
            cursor = db.conn.cursor()
            cursor.execute('DELETE FROM item_info WHERE cookie_id = ? AND item_id = ?',
                         (cookie_id, item_id))

            if cursor.rowcount > 0:
                db.conn.commit()
                logger.info(f"删除商品信息成功: {cookie_id} - {item_id}")
                return True
            else:
                logger.warning(f"未找到要删除的商品信息: {cookie_id} - {item_id}")
                return False

    except Exception as e:
        logger.error(f"删除商品信息失败: {e}")
        db.conn.rollback()
        return False

def batch_delete_item_info(db, items_to_delete: list) -> int:
    """批量删除商品信息

    Args:
        items_to_delete: 要删除的商品列表，每个元素包含 cookie_id 和 item_id

    Returns:
        int: 成功删除的商品数量
    """
    if not items_to_delete:
        return 0

    success_count = 0
    try:
        with db.lock:
            cursor = db.conn.cursor()
            cursor.execute('BEGIN TRANSACTION')

            for item_data in items_to_delete:
                try:
                    cookie_id = item_data.get('cookie_id')
                    item_id = item_data.get('item_id')

                    if not cookie_id or not item_id:
                        continue

                    cursor.execute('DELETE FROM item_info WHERE cookie_id = ? AND item_id = ?',
                                 (cookie_id, item_id))

                    if cursor.rowcount > 0:
                        success_count += 1
                        logger.debug(f"删除商品信息: {cookie_id} - {item_id}")

                except Exception as item_e:
                    logger.warning(f"删除单个商品失败 {item_data.get('item_id', 'unknown')}: {item_e}")
                    continue

            cursor.execute('COMMIT')
            logger.info(f"批量删除商品信息完成: {success_count}/{len(items_to_delete)} 个商品")
            return success_count

    except Exception as e:
        logger.error(f"批量删除商品信息失败: {e}")
        try:
            cursor.execute('ROLLBACK')
        except:
            pass
        return success_count

# ==================== 用户设置管理方法 ====================

# -------------------- 用户设置/用户列表（委托 db_users） --------------------
