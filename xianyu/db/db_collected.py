# collected 域，由 db_manager 委托调用。仅写远程 MySQL，无本地库、无同步。
import json
import os
import time
from datetime import datetime
from typing import List, Dict, Optional, Any, Tuple
from loguru import logger


def _invalidate_main_conn_on_error(db, e):
    """连接类异常时置空主连接，下次 get_connection() 自动重建。"""
    if getattr(db, 'is_connection_error', lambda x: False)(e):
        getattr(db, 'invalidate_connection', lambda: None)()


def _sql_pending_not_in_publish_record() -> str:
    """待发：尚未写入 publish_record。用 NOT EXISTS 替代 id NOT IN (子查询)，大表下 MySQL 更易利用 pr.collect_id 索引，避免界面卡顿。"""
    return "NOT EXISTS (SELECT 1 FROM publish_record pr WHERE pr.collect_id = collected_items.id)"


def _append_collector_username_bucket(where: list, params: list, usernames: list) -> None:
    """按采集人分桶：在 collector_username 列上 IN / IS NULL，避免 COALESCE(collector_username,'') 无法走索引。
    调用方保证 usernames 非空 list；空列表应在调用前转为 1=0。"""
    norms = [(u or "").strip()[:128] for u in usernames]
    seen = set()
    non_empty = []
    empty_wanted = False
    for x in norms:
        if x == "":
            empty_wanted = True
        elif x not in seen:
            seen.add(x)
            non_empty.append(x)
    parts = []
    if non_empty:
        ph = ",".join("?" * len(non_empty))
        parts.append(f"collector_username IN ({ph})")
        params.extend(non_empty)
    if empty_wanted:
        parts.append("(collector_username IS NULL OR collector_username = '')")
    if not parts:
        where.append("1 = 0")
    elif len(parts) == 1:
        where.append(parts[0])
    else:
        where.append("(" + " OR ".join(parts) + ")")


def _append_scope_user_ids(where: list, params: list, scope_user_ids) -> None:
    """按软件登录账号隔离 collected_items.user_id。scope_user_ids 非 None 时生效：空列表=无可见行。"""
    if scope_user_ids is None:
        return
    ids = []
    for x in scope_user_ids:
        try:
            i = int(x)
            if i not in ids:
                ids.append(i)
        except (TypeError, ValueError):
            continue
    if not ids:
        where.append("1 = 0")
        return
    if len(ids) == 1:
        where.append("user_id = ?")
        params.append(ids[0])
    else:
        ph = ",".join("?" * len(ids))
        where.append(f"user_id IN ({ph})")
        params.extend(ids)


def _canonical_my_item_id_early(v) -> str:
    """本店商品ID 规范形式（供写库用）：纯数字时去掉前导零。与后方 _canonical_my_item_id 一致。"""
    if v is None:
        return ""
    s = str(v).strip()
    if not s:
        return ""
    if s.isdigit():
        return str(int(s))
    return s


def _get_remote_mysql_conn():
    """当配置了 DB_HOST/DB_USER 时返回远程 MySQL 连接，否则返回 None。用于「任务/批次结束后同步」."""
    host = (os.getenv("DB_HOST") or "").strip()
    user = (os.getenv("DB_USER") or "").strip()
    if not host or not user:
        return None
    try:
        import pymysql
        port = int(os.getenv("DB_PORT", "3306"))
        password = os.getenv("DB_PASSWORD", "")
        database = (os.getenv("DB_NAME") or "xianyu").strip()
        return pymysql.connect(host=host, port=port, user=user, password=password, database=database, charset="utf8mb4")
    except Exception as e:
        logger.warning("连接远程 MySQL 失败: {}", e)
        return None


def sync_collected_rows_to_remote(db, row_ids: list) -> int:
    """仅远程 MySQL，无本地同步，直接返回 0。"""
    return 0


def sync_item_info_batch_to_remote(db, cookie_id: str, source_item_ids: list) -> int:
    """仅远程 MySQL，无本地同步，直接返回 0。"""
    return 0


def sync_publish_batch_to_remote(db, success_list: list) -> int:
    """仅远程 MySQL，无本地同步，直接返回 0。"""
    return 0


def insert_collected_item(db, source_shop_id: str, source_item_id: str, my_shop_id: str,
                          title: str, source_json: str = None, mine_json: str = None,
                          user_id: int = None, my_item_id: str = None, shelf_status: int = 1,
                          keyword_category: str = None, collector_username: str = "") -> int:
    """插入一条采集记录，返回 id。my_item_id 发布后填入。keyword_category 为关键字采集时的关键字。collector_username 为采集人（软件登录账号）。仅写远程 MySQL。"""
    with db.lock:
        try:
            conn = db.get_collected_write_connection()
            cursor = conn.cursor()
            kw = (keyword_category or "").strip()[:64]
            coll_user = (collector_username or "").strip()[:128]
            db._execute_sql(cursor, '''
                INSERT INTO collected_items
                (source_shop_id, source_item_id, my_shop_id, my_item_id, title, shelf_status, source_json, mine_json, user_id, keyword_category, collector_username)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (source_shop_id, source_item_id, my_shop_id or "", my_item_id or None, title, shelf_status,
                  source_json or "{}", mine_json or "{}", user_id, kw, coll_user))
            conn.commit()
            row_id = cursor.lastrowid
            try:
                from .db_count_stats import inc_count_stat, KEY_COLLECTED_TOTAL, KEY_COLLECTED_PENDING_BASE
                inc_count_stat(db, KEY_COLLECTED_TOTAL, 1)
                inc_count_stat(db, KEY_COLLECTED_PENDING_BASE, 1)
            except Exception:
                pass
        except Exception as e:
            _invalidate_main_conn_on_error(db, e)
            logger.error(f"插入采集记录失败: {e}")
            raise
    return row_id


def insert_item1688(db, data: dict) -> int:
    """插入一条 1688 采集记录到 item1688 表，返回 id。
    data 字段: offer_id, vendor_id, vendor_name, keyword, search_url, collector_username, user_id,
               title, price, location, category_id, top_category_id, main_image_url, image_urls_json,
               video_urls_json, sku_map_json, product_attributes_json, detail_desc, target_my_shop_id,
               source_json 等
    """
    with db.lock:
        try:
            conn = db.get_collected_write_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                INSERT INTO item1688 (
                    offer_id, vendor_id, vendor_name, keyword, search_url, collector_username, user_id,
                    title, price, location, category_id, top_category_id, main_image_url, image_urls_json,
                    video_urls_json, sku_map_json, product_attributes_json, detail_desc, target_my_shop_id,
                    source_json, sync_version, is_shared, publish_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                data.get("offer_id", ""),
                data.get("vendor_id", ""),
                data.get("vendor_name", ""),
                data.get("keyword", ""),
                data.get("search_url", ""),
                data.get("collector_username", ""),
                data.get("user_id"),
                data.get("title", ""),
                data.get("price", ""),
                data.get("location", ""),
                data.get("category_id", ""),
                data.get("top_category_id", ""),
                data.get("main_image_url", ""),
                data.get("image_urls_json", "[]"),
                data.get("video_urls_json", "[]"),
                data.get("sku_map_json", "[]"),
                data.get("product_attributes_json", "{}"),
                data.get("detail_desc", ""),
                data.get("target_my_shop_id", ""),
                data.get("source_json", "{}"),
                data.get("sync_version", 1),
                data.get("is_shared", 1),
                data.get("publish_status", 0)
            ))
            conn.commit()
            row_id = cursor.lastrowid
            logger.info(f"[item1688] 插入成功，id={row_id}, offer_id={data.get('offer_id')}")
        except Exception as e:
            _invalidate_main_conn_on_error(db, e)
            logger.error(f"[item1688] 插入失败: {e}")
            raise
    return row_id


def get_item1688_by_offer_id(db, offer_id: str) -> Optional[dict]:
    """根据 offer_id 查询 1688 采集记录，返回完整数据或 None"""
    if not offer_id:
        return None
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                SELECT id, offer_id, vendor_id, vendor_name, keyword, search_url, collector_username, user_id,
                       title, price, location, category_id, top_category_id, main_image_url, image_urls_json,
                       video_urls_json, sku_map_json, product_attributes_json, detail_desc, target_my_shop_id,
                       my_item_id, publish_status, source_json, sync_version, is_shared, created_at, updated_at
                FROM item1688 WHERE offer_id = ? AND is_deleted = 0 LIMIT 1
            ''', (offer_id,))
            row = cursor.fetchone()
            if not row:
                return None
            return {
                "id": row[0], "offer_id": row[1], "vendor_id": row[2], "vendor_name": row[3],
                "keyword": row[4], "search_url": row[5], "collector_username": row[6], "user_id": row[7],
                "title": row[8], "price": row[9], "location": row[10], "category_id": row[11],
                "top_category_id": row[12], "main_image_url": row[13], "image_urls_json": row[14],
                "video_urls_json": row[15], "sku_map_json": row[16], "product_attributes_json": row[17],
                "detail_desc": row[18], "target_my_shop_id": row[19], "my_item_id": row[20],
                "publish_status": row[21], "source_json": row[22], "sync_version": row[23],
                "is_shared": row[24], "created_at": row[25], "updated_at": row[26]
            }
        except Exception as e:
            logger.error(f"[item1688] 查询失败 offer_id={offer_id}: {e}")
            return None


def add_item1688_pending_claim(db, item1688_id: int, collector_username: str) -> bool:
    """B 账号采集时发现该 offer 已存在（A 采过）：不重复入库，但把该条加入 B 的待发（认领）。已认领则忽略。返回是否新插入。"""
    if not item1688_id or not (collector_username or "").strip():
        return False
    username = (collector_username or "").strip()[:128]
    with db.lock:
        try:
            conn = db.get_collected_write_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                INSERT IGNORE INTO item1688_pending_claims (item1688_id, collector_username)
                VALUES (?, ?)
            ''', (int(item1688_id), username))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            _invalidate_main_conn_on_error(db, e)
            logger.error(f"[item1688] 认领待发失败 item1688_id={item1688_id}: {e}")
            return False


def get_item1688_pending_list(db, limit: int = 100, collector_username: str = None) -> list:
    """查询待发布的 1688 采集列表。按采集人过滤时包含本人采集的与本人认领的（别账号已采、去重时加入待发）。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            sql = '''
                SELECT id, offer_id, title, price, location, keyword, sku_map_json, image_urls_json,
                       source_json, collector_username, created_at
                FROM item1688 WHERE publish_status = 0 AND is_deleted = 0 AND (last_publish_fail_at IS NULL)
            '''
            params = []
            if collector_username:
                uname = (collector_username or "").strip()[:128]
                sql += " AND (COALESCE(collector_username, '') = ? OR id IN (SELECT item1688_id FROM item1688_pending_claims WHERE collector_username = ?))"
                params.append(uname)
                params.append(uname)
            sql += " ORDER BY created_at DESC LIMIT ?"
            params.append(limit)
            db._execute_sql(cursor, sql, tuple(params))
            rows = cursor.fetchall()
            out = []
            for r in rows:
                out.append({
                    "id": r[0], "offer_id": r[1], "title": r[2], "price": r[3], "location": r[4],
                    "keyword": r[5], "sku_map_json": r[6], "image_urls_json": r[7],
                    "source_json": r[8], "collector_username": r[9], "created_at": r[10]
                })
            return out
        except Exception as e:
            logger.error(f"[item1688] 查询待发布列表失败: {e}")
            return []


def update_item1688_publish_status(db, id: int, my_item_id: str, status: int = 1) -> bool:
    """更新 1688 采集记录的发布状态和回填 my_item_id。发布成功(status=1)时同时清除 last_publish_fail_at，使该条从失败列表移除。"""
    if not id:
        return False
    with db.lock:
        try:
            conn = db.get_collected_write_connection()
            cursor = conn.cursor()
            if status == 1:
                db._execute_sql(cursor, '''
                    UPDATE item1688 SET publish_status = ?, my_item_id = ?, last_publish_fail_at = NULL, updated_at = NOW() WHERE id = ?
                ''', (status, my_item_id or "", id))
            else:
                db._execute_sql(cursor, '''
                    UPDATE item1688 SET publish_status = ?, my_item_id = ?, updated_at = NOW() WHERE id = ?
                ''', (status, my_item_id or "", id))
            conn.commit()
            return True
        except Exception as e:
            logger.error(f"[item1688] 更新发布状态失败 id={id}: {e}")
            return False


def get_item1688_list(db, publish_status: int = None, collector_username: str = None,
                      collector_usernames: list = None, user_id: int = None,
                      limit: int = 100, offset: int = 0, list_only: bool = True) -> list:
    """查询 1688 采集列表，按采集时间倒序（最新在前）。
    publish_status: None=全部, 0=待发布, 1=已发布。
    collector_username: 按单采集人过滤，None=不按人过滤。
    collector_usernames: 按采集人列表过滤（与闲鱼 pending_collector_usernames 一致）。None=不按人过滤；[]=无权限(0条)；[a,b]=仅这些采集人。优先使用 collector_usernames。
    user_id: 非超管待发时传入当前登录 user_id，与 collector 条件 OR：本人 user_id 或 collector_username 在列表中均可见（避免 username 与库不一致时 003 看不到待发）。
    list_only=True 时只查展示用字段。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            if list_only:
                sql = '''
                    SELECT id, offer_id, vendor_id, title, price, location, keyword,
                           created_at, updated_at, collector_username, publish_status
                    FROM item1688
                '''
            else:
                sql = '''
                    SELECT id, offer_id, vendor_id, vendor_name, keyword, search_url, collector_username, user_id,
                           title, price, location, category_id, top_category_id, main_image_url, image_urls_json,
                           video_urls_json, sku_map_json, product_attributes_json, detail_desc, target_my_shop_id,
                           my_item_id, publish_status, source_json, sync_version, is_shared, created_at, updated_at
                    FROM item1688
                '''
            params = []
            where = ["is_deleted = 0"]
            if publish_status is not None:
                where.append("publish_status = ?")
                params.append(int(publish_status))
                # 待发(publish_status=0)时排除已标记失败的，失败项只出现在「失败」页
                if publish_status == 0:
                    where.append("(last_publish_fail_at IS NULL)")
            if collector_usernames is not None:
                if len(collector_usernames) == 0 and (user_id is None or user_id == 0):
                    where.append("1 = 0")
                else:
                    conds = []
                    if user_id not in (None, 0):
                        conds.append("(user_id = ?)")
                        params.append(int(user_id))
                    if len(collector_usernames) > 0:
                        buck = []
                        bp = []
                        _append_collector_username_bucket(buck, bp, collector_usernames)
                        if buck:
                            conds.append("(" + buck[0] + ")")
                            params.extend(bp)
                    if conds:
                        where.append("(" + " OR ".join(conds) + ")")
                    else:
                        where.append("1 = 0")
            elif collector_username:
                where.append("collector_username = ?")
                params.append(collector_username)
            elif user_id not in (None, 0):
                where.append("user_id = ?")
                params.append(int(user_id))
            where_sql = " WHERE " + " AND ".join(where) if where else ""
            sql += where_sql + " ORDER BY created_at DESC LIMIT ? OFFSET ?"
            params.extend([limit, offset])
            db._execute_sql(cursor, sql, tuple(params))
            rows = cursor.fetchall()
            out = []
            if list_only:
                for r in rows:
                    out.append({
                        "id": r[0], "offer_id": r[1], "vendor_id": r[2], "title": r[3], "price": r[4],
                        "location": r[5], "keyword": r[6], "created_at": r[7], "updated_at": r[8],
                        "collector_username": r[9] or "", "publish_status": r[10] or 0
                    })
            else:
                for r in rows:
                    out.append({
                        "id": r[0], "offer_id": r[1], "vendor_id": r[2], "vendor_name": r[3], "keyword": r[4],
                        "search_url": r[5], "collector_username": r[6], "user_id": r[7], "title": r[8],
                        "price": r[9], "location": r[10], "category_id": r[11], "top_category_id": r[12],
                        "main_image_url": r[13], "image_urls_json": r[14], "video_urls_json": r[15],
                        "sku_map_json": r[16], "product_attributes_json": r[17], "detail_desc": r[18],
                        "target_my_shop_id": r[19], "my_item_id": r[20], "publish_status": r[21] or 0,
                        "source_json": r[22], "sync_version": r[23], "is_shared": r[24],
                        "created_at": r[25], "updated_at": r[26]
                    })
            return out
        except Exception as e:
            logger.error(f"[item1688] 查询列表失败: {e}")
            return []


def get_item1688_by_ids(db, ids: list) -> list:
    """根据 id 列表查询 1688 采集记录（含完整数据），返回列表。用于发布时获取完整数据。"""
    if not ids:
        return []
    seen = set()
    unique_ids = []
    for i in ids:
        if i is not None and i not in seen:
            seen.add(i)
            unique_ids.append(i)
    if not unique_ids:
        return []
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            placeholders = ",".join("?" * len(unique_ids))
            sql = f'''
                SELECT id, offer_id, vendor_id, vendor_name, keyword, search_url, collector_username, user_id,
                       title, price, location, category_id, top_category_id, main_image_url, image_urls_json,
                       video_urls_json, sku_map_json, product_attributes_json, detail_desc, target_my_shop_id,
                       my_item_id, publish_status, source_json, sync_version, is_shared, created_at, updated_at
                FROM item1688
                WHERE id IN ({placeholders}) AND is_deleted = 0
            '''
            db._execute_sql(cursor, sql, tuple(unique_ids))
            rows = cursor.fetchall()
            out = []
            for r in rows:
                item = {
                    "id": r[0], "offer_id": r[1], "vendor_id": r[2], "vendor_name": r[3], "keyword": r[4],
                    "search_url": r[5], "collector_username": r[6], "user_id": r[7], "title": r[8],
                    "price": r[9], "location": r[10], "category_id": r[11], "top_category_id": r[12],
                    "main_image_url": r[13], "image_urls_json": r[14], "video_urls_json": r[15],
                    "sku_map_json": r[16], "product_attributes_json": r[17], "detail_desc": r[18],
                    "target_my_shop_id": r[19], "my_item_id": r[20], "publish_status": r[21] or 0,
                    "source_json": r[22], "sync_version": r[23], "is_shared": r[24],
                    "created_at": r[25], "updated_at": r[26]
                }
                item["_is_1688"] = True  # 商品管理发布时据此走1688分支
                out.append(item)
            return out
        except Exception as e:
            logger.error(f"[item1688] 根据 id 查询失败: {e}")
            return []


def get_item1688_count(db, publish_status: int = None, collector_username: str = None,
                       collector_usernames: list = None, user_id: int = None) -> int:
    """查询 1688 采集表条数（无 limit）。
    publish_status: None=全部, 0=待发布, 1=已发布。
    collector_usernames: 同 get_item1688_list；user_id 同 get_item1688_list，与 collector 条件 OR。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            sql = "SELECT COUNT(*) FROM item1688 WHERE is_deleted = 0"
            params = []
            if publish_status is not None:
                sql += " AND publish_status = ?"
                params.append(int(publish_status))
                if publish_status == 0:
                    sql += " AND (last_publish_fail_at IS NULL)"
            if collector_usernames is not None:
                if len(collector_usernames) == 0 and (user_id is None or user_id == 0):
                    sql += " AND 1 = 0"
                else:
                    conds = []
                    if user_id not in (None, 0):
                        conds.append("(user_id = ?)")
                        params.append(int(user_id))
                    if len(collector_usernames) > 0:
                        buck = []
                        bp = []
                        _append_collector_username_bucket(buck, bp, collector_usernames)
                        if buck:
                            conds.append("(" + buck[0] + ")")
                            params.extend(bp)
                    if conds:
                        sql += " AND (" + " OR ".join(conds) + ")"
                    else:
                        sql += " AND 1 = 0"
            elif collector_username:
                sql += " AND collector_username = ?"
                params.append(collector_username)
            elif user_id not in (None, 0):
                sql += " AND user_id = ?"
                params.append(int(user_id))
            db._execute_sql(cursor, sql, tuple(params))
            row = cursor.fetchone()
            return int(row[0] or 0) if row else 0
        except Exception as e:
            logger.error(f"[item1688] 查询条数失败: {e}")
            return 0


def get_item1688_fail_count(db) -> int:
    """查询 1688 采集表中发布失败条数（last_publish_fail_at 非空）。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            sql = "SELECT COUNT(*) FROM item1688 WHERE is_deleted = 0 AND last_publish_fail_at IS NOT NULL"
            db._execute_sql(cursor, sql, ())
            row = cursor.fetchone()
            return int(row[0] or 0) if row else 0
        except Exception as e:
            logger.error(f"[item1688] 查询失败条数失败: {e}")
            return 0


def get_item1688_existing_by_offer_ids(db, offer_ids: list) -> dict:
    """根据 offer_id 列表查询已存在的 1688 采集记录，返回 offer_id -> item1688 主键 id 的字典（用于详情采集前去重与认领）。"""
    if not offer_ids:
        return {}
    seen = set()
    unique = []
    for o in offer_ids:
        s = str(o).strip() if o is not None else ""
        if not s or s in seen:
            continue
        seen.add(s)
        unique.append(s)
    if not unique:
        return {}
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            placeholders = ",".join("?" * len(unique))
            sql = f"SELECT offer_id, id FROM item1688 WHERE is_deleted = 0 AND offer_id IN ({placeholders})"
            db._execute_sql(cursor, sql, tuple(unique))
            return {str(row[0]): int(row[1]) for row in (cursor.fetchall() or [])}
        except Exception as e:
            logger.error(f"[item1688] 根据 offer_id 列表查已存在失败: {e}")
            return {}


def get_item1688_ids_by_offer_ids(db, offer_ids: list) -> list:
    """根据 offer_id 列表查询 item1688 主键 id，用于失败持久化时由 offer_id 反查 id。返回 id 列表（去重、保持可迭代顺序）。"""
    if not offer_ids:
        return []
    seen = set()
    unique = []
    for o in offer_ids:
        s = str(o).strip() if o is not None else ""
        if not s or s in seen:
            continue
        seen.add(s)
        unique.append(s)
    if not unique:
        return []
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            placeholders = ",".join("?" * len(unique))
            sql = f"SELECT id FROM item1688 WHERE is_deleted = 0 AND offer_id IN ({placeholders})"
            db._execute_sql(cursor, sql, tuple(unique))
            return [row[0] for row in (cursor.fetchall() or [])]
        except Exception as e:
            logger.error(f"[item1688] 根据 offer_id 查 id 失败: {e}")
            return []


def get_item1688_fail_list(db, limit: int = 500, offset: int = 0) -> list:
    """查询 1688 发布失败列表（last_publish_fail_at 非空），用于「失败」页展示。返回与 get_item1688_list list_only 同结构的 dict 列表，并带 source_item_id=offer_id 供失败原因匹配。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            sql = '''
                SELECT id, offer_id, vendor_id, title, price, location, keyword,
                       created_at, updated_at, collector_username, publish_status
                FROM item1688
                WHERE is_deleted = 0 AND last_publish_fail_at IS NOT NULL
                ORDER BY last_publish_fail_at DESC, created_at DESC
                LIMIT ? OFFSET ?
            '''
            db._execute_sql(cursor, sql, (limit, offset))
            rows = cursor.fetchall()
            out = []
            for r in rows:
                d = {
                    "id": r[0], "offer_id": r[1], "vendor_id": r[2], "title": r[3], "price": r[4],
                    "location": r[5], "keyword": r[6], "created_at": r[7], "updated_at": r[8],
                    "collector_username": r[9] or "", "publish_status": r[10] or 0
                }
                d["source_item_id"] = r[1]  # offer_id，供失败原因 key 匹配
                out.append(d)
            return out
        except Exception as e:
            logger.error(f"[item1688] 查询失败列表失败: {e}")
            return []


def get_collected_items(db, user_id: int = None, my_shop_id: str = None, limit: int = 100, offset: int = 0,
                        include_deleted: bool = False, publish_status: str = None,
                        exclude_collect_ids: list = None, exclude_source_item_ids: list = None,
                        list_only: bool = False, pending_collector_usernames: list = None,
                        scope_user_ids: list = None) -> list:
    """查询采集列表，按采集时间倒序（最新在前）。
    publish_status: None=全部, "pending"=待发布, "published"=已发布。
    pending_collector_usernames: 待发布时按角色过滤。None=超管看全部，[]=无权限，[str]=仅这些采集人的记录。
    scope_user_ids: 非 None 时仅返回 user_id 在该列表中的行（软件登录账号隔离）；与 user_id 单参数二选一，优先 scope_user_ids。
    list_only=True 时只查展示用字段（不含 source_json、mine_json）。"""
    exclude_collect_ids = exclude_collect_ids or []
    exclude_source_item_ids = exclude_source_item_ids or []
    pending_collector_usernames = pending_collector_usernames if pending_collector_usernames is not None else None
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            if list_only:
                sql = '''
                    SELECT id, source_shop_id, source_item_id, my_shop_id, my_item_id, title,
                           created_at, updated_at, relay_chat, COALESCE(keyword_category, ''), COALESCE(ai_rewritten, 0), COALESCE(collector_username, '')
                    FROM collected_items
                '''
            else:
                sql = '''
                    SELECT id, source_shop_id, source_item_id, my_shop_id, my_item_id, title, shelf_status,
                           source_json, mine_json, user_id, created_at, updated_at, is_deleted, relay_chat,
                           COALESCE(keyword_category, ''), COALESCE(ai_rewritten, 0), COALESCE(collector_username, '')
                    FROM collected_items
                '''
            params = []
            where = []
            if not include_deleted:
                where.append("is_deleted = 0")
            if scope_user_ids is not None:
                _append_scope_user_ids(where, params, scope_user_ids)
            elif user_id is not None:
                where.append("user_id = ?")
                params.append(user_id)
            if publish_status == "pending":
                if pending_collector_usernames is not None:
                    if len(pending_collector_usernames) == 0:
                        where.append("1 = 0")
                    else:
                        _append_collector_username_bucket(where, params, pending_collector_usernames)
                where.append(_sql_pending_not_in_publish_record())
                if exclude_collect_ids:
                    placeholders = ",".join("?" * len(exclude_collect_ids))
                    where.append(f"id NOT IN ({placeholders})")
                    params.extend(exclude_collect_ids)
                if exclude_source_item_ids:
                    placeholders = ",".join("?" * len(exclude_source_item_ids))
                    where.append(f"source_item_id NOT IN ({placeholders})")
                    params.extend(exclude_source_item_ids)
            elif publish_status == "published":
                if my_shop_id and my_shop_id.strip():
                    where.append("id IN (SELECT collect_id FROM publish_record WHERE my_shop_id = ?)")
                    params.append(str(my_shop_id).strip())
                else:
                    where.append("my_item_id IS NOT NULL AND my_item_id != ''")
            # publish_status is None（全部采集）时不按 my_shop_id 过滤，直接拉库 is_deleted=0 全量
            if where:
                sql += " WHERE " + " AND ".join(where)
            sql += " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
            params.extend([limit, offset])
            db._execute_sql(cursor, sql, tuple(params))
            rows = cursor.fetchall()
            if list_only:
                def _row_dict(r):
                    return {"id": r[0], "source_shop_id": r[1], "source_item_id": r[2], "my_shop_id": r[3],
                            "my_item_id": r[4], "title": r[5], "created_at": r[6], "updated_at": r[7],
                            "relay_chat": r[8] if len(r) > 8 else 0, "keyword_category": r[9] if len(r) > 9 else "",
                            "ai_rewritten": 1 if (len(r) > 10 and r[10]) else 0,
                            "collector_username": (r[11] or "").strip() if len(r) > 11 else ""}
            else:
                def _row_dict(r):
                    d = {"id": r[0], "source_shop_id": r[1], "source_item_id": r[2], "my_shop_id": r[3],
                         "my_item_id": r[4], "title": r[5], "shelf_status": r[6], "source_json": r[7],
                         "mine_json": r[8], "user_id": r[9], "created_at": r[10], "updated_at": r[11], "is_deleted": r[12]}
                    d["relay_chat"] = r[13] if len(r) > 13 else 0
                    d["keyword_category"] = r[14] if len(r) > 14 else ""
                    d["ai_rewritten"] = 1 if (len(r) > 15 and r[15]) else 0
                    d["collector_username"] = (r[16] or "").strip() if len(r) > 16 else ""
                    return d
            return [_row_dict(r) for r in rows]
        except Exception as e:
            _invalidate_main_conn_on_error(db, e)
            logger.error(f"查询采集列表失败: {e}")
            return []


def get_collected_items_updated_after(db, since_updated_at: str, publish_status: str = None,
                                      exclude_collect_ids: list = None, exclude_source_item_ids: list = None,
                                      list_only: bool = True, limit: int = 5000,
                                      pending_collector_usernames: list = None,
                                      include_deleted: bool = False, scope_user_ids: list = None) -> list:
    """增量查询：updated_at 严格大于 since_updated_at 且满足 publish_status / exclude 条件的记录，用于缓存差额补齐。
    include_deleted=True 时不过滤 is_deleted（全部采集用）。"""
    exclude_collect_ids = exclude_collect_ids or []
    exclude_source_item_ids = exclude_source_item_ids or []
    pending_collector_usernames = pending_collector_usernames if pending_collector_usernames is not None else None
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            if list_only:
                sql = '''
                    SELECT id, source_shop_id, source_item_id, my_shop_id, my_item_id, title,
                           created_at, updated_at, relay_chat, COALESCE(keyword_category, ''), COALESCE(ai_rewritten, 0), COALESCE(collector_username, '')
                    FROM collected_items
                '''
            else:
                sql = '''
                    SELECT id, source_shop_id, source_item_id, my_shop_id, my_item_id, title, shelf_status,
                           source_json, mine_json, user_id, created_at, updated_at, is_deleted, relay_chat,
                           COALESCE(keyword_category, ''), COALESCE(ai_rewritten, 0), COALESCE(collector_username, '')
                    FROM collected_items
                '''
            where = ["updated_at > ?"]
            if not include_deleted:
                where.insert(0, "is_deleted = 0")
            params = [since_updated_at]
            _append_scope_user_ids(where, params, scope_user_ids)
            if publish_status == "pending":
                if pending_collector_usernames is not None:
                    if len(pending_collector_usernames) == 0:
                        where.append("1 = 0")
                    else:
                        _append_collector_username_bucket(where, params, pending_collector_usernames)
                where.append(_sql_pending_not_in_publish_record())
                if exclude_collect_ids:
                    placeholders = ",".join("?" * len(exclude_collect_ids))
                    where.append(f"id NOT IN ({placeholders})")
                    params.extend(exclude_collect_ids)
                if exclude_source_item_ids:
                    placeholders = ",".join("?" * len(exclude_source_item_ids))
                    where.append(f"source_item_id NOT IN ({placeholders})")
                    params.extend(exclude_source_item_ids)
            sql += " WHERE " + " AND ".join(where)
            sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
            params.append(limit)
            db._execute_sql(cursor, sql, tuple(params))
            rows = cursor.fetchall()
            if list_only:
                def _row_dict(r):
                    return {"id": r[0], "source_shop_id": r[1], "source_item_id": r[2], "my_shop_id": r[3],
                            "my_item_id": r[4], "title": r[5], "created_at": r[6], "updated_at": r[7],
                            "relay_chat": r[8] if len(r) > 8 else 0, "keyword_category": r[9] if len(r) > 9 else "",
                            "ai_rewritten": 1 if (len(r) > 10 and r[10]) else 0,
                            "collector_username": (r[11] or "").strip() if len(r) > 11 else ""}
            else:
                def _row_dict(r):
                    d = {"id": r[0], "source_shop_id": r[1], "source_item_id": r[2], "my_shop_id": r[3],
                         "my_item_id": r[4], "title": r[5], "shelf_status": r[6], "source_json": r[7],
                         "mine_json": r[8], "user_id": r[9], "created_at": r[10], "updated_at": r[11], "is_deleted": r[12]}
                    d["relay_chat"] = r[13] if len(r) > 13 else 0
                    d["keyword_category"] = r[14] if len(r) > 14 else ""
                    d["ai_rewritten"] = 1 if (len(r) > 15 and r[15]) else 0
                    d["collector_username"] = (r[16] or "").strip() if len(r) > 16 else ""
                    return d
            return [_row_dict(r) for r in rows]
        except Exception as e:
            _invalidate_main_conn_on_error(db, e)
            logger.error(f"增量查询采集列表失败: {e}")
            return []


def get_collected_count(db, publish_status: str = None, my_shop_id: str = None, include_deleted: bool = False,
                        exclude_collect_ids: list = None, exclude_source_item_ids: list = None,
                        pending_collector_usernames: list = None, scope_user_ids: list = None) -> int:
    """采集表条数（无 limit），用于按钮显示。优先读 count_stats 缓存；无缓存或不可用时回退 COUNT(*)。
    publish_status: None=全部, "pending"=待发布, "published"=已发布。
    pending_collector_usernames: 待发布时按角色过滤；非 None 时不使用待发缓存，直接 COUNT。
    scope_user_ids: 非 None 时仅统计 user_id 在该列表中的行（软件登录账号隔离）。"""
    exclude_collect_ids = exclude_collect_ids or []
    exclude_source_item_ids = exclude_source_item_ids or []
    try:
        from .db_count_stats import get_count_stat, set_count_stat
        from .db_count_stats import KEY_COLLECTED_TOTAL, KEY_COLLECTED_PENDING_BASE, KEY_COLLECTED_FAIL, KEY_MY_SHOP_ITEMS
        # 全部（未删除）：始终走下方实时 COUNT，不用 KEY_COLLECTED_TOTAL 缓存
        # 待发：改为始终实时 COUNT，避免缓存未随采集/导入更新导致「显示 30 实际 60」
        # 已发（按店铺）= 本店商品数
        if publish_status == "published" and my_shop_id and str(my_shop_id).strip():
            sid = str(my_shop_id).strip()
            v = get_count_stat(db, KEY_MY_SHOP_ITEMS, sid)
            if v > 0:
                return v
    except Exception:
        pass
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            sql = "SELECT COUNT(*) FROM collected_items"
            params = []
            where = []
            if not include_deleted:
                where.append("is_deleted = 0")
            _append_scope_user_ids(where, params, scope_user_ids)
            if publish_status == "pending":
                if pending_collector_usernames is not None:
                    if len(pending_collector_usernames) == 0:
                        where.append("1 = 0")
                    else:
                        _append_collector_username_bucket(where, params, pending_collector_usernames)
                where.append(_sql_pending_not_in_publish_record())
                if exclude_collect_ids:
                    placeholders = ",".join("?" * len(exclude_collect_ids))
                    where.append(f"id NOT IN ({placeholders})")
                    params.extend(exclude_collect_ids)
                if exclude_source_item_ids:
                    placeholders = ",".join("?" * len(exclude_source_item_ids))
                    where.append(f"source_item_id NOT IN ({placeholders})")
                    params.extend(exclude_source_item_ids)
            elif publish_status == "published":
                if my_shop_id and my_shop_id.strip():
                    where.append("id IN (SELECT collect_id FROM publish_record WHERE my_shop_id = ?)")
                    params.append(str(my_shop_id).strip())
                else:
                    where.append("my_item_id IS NOT NULL AND my_item_id != ''")
            # publish_status is None（全部采集）：不按 my_shop_id 过滤；include_deleted=True 时全表 COUNT
            if where:
                sql += " WHERE " + " AND ".join(where)
            db._execute_sql(cursor, sql, tuple(params))
            row = cursor.fetchone()
            out = int(row[0] or 0) if row else 0
            # 回写缓存（仅部分场景，避免误覆盖；待发按采集人过滤时不回写；按软件账号 scope 查询时不写全库 total）
            try:
                if (
                    scope_user_ids is None
                    and publish_status is None
                    and not (my_shop_id and str(my_shop_id).strip())
                    and not include_deleted
                ):
                    set_count_stat(db, KEY_COLLECTED_TOTAL, out)
                if publish_status == "published" and my_shop_id and str(my_shop_id).strip():
                    set_count_stat(db, KEY_MY_SHOP_ITEMS, out, str(my_shop_id).strip())
            except Exception:
                pass
            return out
        except Exception as e:
            _invalidate_main_conn_on_error(db, e)
            logger.error(f"查询采集条数失败: {e}")
            return 0


def get_collected_count_and_items_ro(db, limit: int, offset: int, publish_status: str = None,
                                     exclude_collect_ids: list = None, exclude_source_item_ids: list = None,
                                     list_only: bool = False, pending_collector_usernames: list = None,
                                     scope_user_ids: list = None) -> tuple:
    """只读连接查采集列表。返回 (total_count, items)。pending_collector_usernames 同 get_collected_items。scope_user_ids 同 get_collected_count。"""
    exclude_collect_ids = exclude_collect_ids or []
    exclude_source_item_ids = exclude_source_item_ids or []
    pending_collector_usernames = pending_collector_usernames if pending_collector_usernames is not None else None
    params = []
    where = ["is_deleted = 0"]
    _append_scope_user_ids(where, params, scope_user_ids)
    if publish_status == "pending":
        if pending_collector_usernames is not None:
            if len(pending_collector_usernames) == 0:
                where.append("1 = 0")
            else:
                _append_collector_username_bucket(where, params, pending_collector_usernames)
        where.append(_sql_pending_not_in_publish_record())
        if exclude_collect_ids:
            placeholders = ",".join("?" * len(exclude_collect_ids))
            where.append(f"id NOT IN ({placeholders})")
            params.extend(exclude_collect_ids)
        if exclude_source_item_ids:
            placeholders = ",".join("?" * len(exclude_source_item_ids))
            where.append(f"source_item_id NOT IN ({placeholders})")
            params.extend(exclude_source_item_ids)
    where_sql = " WHERE " + " AND ".join(where) if where else ""
    lock_ro = getattr(db, "_lock_ro", None)
    conn_getter = getattr(db, "get_connection_ro", None) or db.get_connection
    with (lock_ro if lock_ro else db.lock):
        try:
            conn = conn_getter() if lock_ro else db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "SELECT COUNT(*) FROM collected_items" + where_sql, tuple(params))
            row = cursor.fetchone()
            total_count = int(row[0] or 0) if row else 0
            if list_only:
                sql = '''
                    SELECT id, source_shop_id, source_item_id, my_shop_id, my_item_id, title,
                           created_at, updated_at, relay_chat, COALESCE(keyword_category, ''), COALESCE(ai_rewritten, 0), COALESCE(collector_username, '')
                    FROM collected_items
                ''' + where_sql + " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
            else:
                sql = '''
                    SELECT id, source_shop_id, source_item_id, my_shop_id, my_item_id, title, shelf_status,
                           source_json, mine_json, user_id, created_at, updated_at, is_deleted, relay_chat,
                           COALESCE(keyword_category, ''), COALESCE(ai_rewritten, 0), COALESCE(collector_username, '')
                    FROM collected_items
                ''' + where_sql + " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
            db._execute_sql(cursor, sql, tuple(params) + (limit, offset))
            rows = cursor.fetchall()

            if list_only:
                def _row_dict(r):
                    return {"id": r[0], "source_shop_id": r[1], "source_item_id": r[2], "my_shop_id": r[3],
                            "my_item_id": r[4], "title": r[5], "created_at": r[6], "updated_at": r[7],
                            "relay_chat": r[8] if len(r) > 8 else 0, "keyword_category": r[9] if len(r) > 9 else "",
                            "ai_rewritten": 1 if (len(r) > 10 and r[10]) else 0,
                            "collector_username": (r[11] or "").strip() if len(r) > 11 else ""}
            else:
                def _row_dict(r):
                    d = {"id": r[0], "source_shop_id": r[1], "source_item_id": r[2], "my_shop_id": r[3],
                         "my_item_id": r[4], "title": r[5], "shelf_status": r[6], "source_json": r[7],
                         "mine_json": r[8], "user_id": r[9], "created_at": r[10], "updated_at": r[11], "is_deleted": r[12]}
                    d["relay_chat"] = r[13] if len(r) > 13 else 0
                    d["keyword_category"] = r[14] if len(r) > 14 else ""
                    d["ai_rewritten"] = 1 if (len(r) > 15 and r[15]) else 0
                    d["collector_username"] = (r[16] or "").strip() if len(r) > 16 else ""
                    return d
            items = [_row_dict(r) for r in rows]
            return total_count, items
        except Exception as e:
            logger.error(f"get_collected_count_and_items_ro 查询失败: {e}")
            return 0, []


def _list_row_dict(r, has_is_deleted: bool = False):
    """list_only 查询结果转 dict：id, source_shop_id, source_item_id, my_shop_id, my_item_id, title, created_at, updated_at, relay_chat, keyword_category, ai_rewritten[, collector_username][, is_deleted]。"""
    n = len(r)
    d = {"id": r[0], "source_shop_id": r[1], "source_item_id": r[2], "my_shop_id": r[3],
         "my_item_id": r[4], "title": r[5], "created_at": r[6], "updated_at": r[7],
         "relay_chat": r[8] if n > 8 else 0, "keyword_category": r[9] if n > 9 else "",
         "ai_rewritten": 1 if (n > 10 and r[10]) else 0,
         "collector_username": (r[11] or "").strip() if n > 11 else ""}
    if has_is_deleted and n > 12:
        d["is_deleted"] = r[12]
    return d


def get_collected_items_by_ids(db, ids: list) -> list:
    """根据采集记录 id 列表查询完整行（含 source_json 等），用于发布、删除后更新。返回与 ids 同序的列表，缺失的 id 不包含在结果中。"""
    if not ids:
        return []
    seen = set()
    unique_ids = []
    for i in ids:
        if i is not None and i not in seen:
            seen.add(i)
            unique_ids.append(i)
    if not unique_ids:
        return []
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            placeholders = ",".join("?" * len(unique_ids))
            sql = f'''
                SELECT id, source_shop_id, source_item_id, my_shop_id, my_item_id, title, shelf_status,
                       source_json, mine_json, user_id, created_at, updated_at, is_deleted, relay_chat, COALESCE(ai_rewritten, 0), COALESCE(keyword_category, ''), COALESCE(collector_username, '')
                FROM collected_items
                WHERE id IN ({placeholders})
            '''
            db._execute_sql(cursor, sql, tuple(unique_ids))
            rows = cursor.fetchall()
            def _row_dict(r):
                d = {"id": r[0], "source_shop_id": r[1], "source_item_id": r[2], "my_shop_id": r[3],
                     "my_item_id": r[4], "title": r[5], "shelf_status": r[6], "source_json": r[7],
                     "mine_json": r[8], "user_id": r[9], "created_at": r[10], "updated_at": r[11], "is_deleted": r[12]}
                d["relay_chat"] = r[13] if len(r) > 13 else 0
                d["ai_rewritten"] = 1 if (len(r) > 14 and r[14]) else 0
                d["keyword_category"] = r[15] if len(r) > 15 else ""
                d["collector_username"] = (r[16] or "").strip() if len(r) > 16 else ""
                return d
            id_to_row = {r[0]: _row_dict(r) for r in rows}
            return [id_to_row[i] for i in unique_ids if i in id_to_row]
        except Exception as e:
            logger.error(f"根据 id 查询采集记录失败: {e}")
            return []


def get_collected_items_by_ids_list(db, ids: list) -> list:
    """按 id 列表只查展示用字段（不含 source_json、mine_json），用于发布失败列表等。返回与 ids 同序，含 is_deleted 便于过滤。"""
    if not ids:
        return []
    seen = set()
    unique_ids = []
    for i in ids:
        if i is not None and i not in seen:
            seen.add(i)
            unique_ids.append(i)
    if not unique_ids:
        return []
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            placeholders = ",".join("?" * len(unique_ids))
            sql = f'''
                SELECT id, source_shop_id, source_item_id, my_shop_id, my_item_id, title,
                       created_at, updated_at, relay_chat, COALESCE(keyword_category, ''), COALESCE(ai_rewritten, 0), COALESCE(collector_username, ''), is_deleted
                FROM collected_items
                WHERE id IN ({placeholders})
            '''
            db._execute_sql(cursor, sql, tuple(unique_ids))
            rows = cursor.fetchall()
            id_to_row = {r[0]: _list_row_dict(r, has_is_deleted=True) for r in rows}
            return [id_to_row[i] for i in unique_ids if i in id_to_row]
        except Exception as e:
            logger.error(f"根据 id 查询采集记录(list)失败: {e}")
            return []


def get_collected_items_by_source_item_ids(db, source_item_ids: list) -> list:
    """根据 source_item_id 列表查询完整行（含 source_json），用于发布等。返回与传入顺序一致。"""
    if not source_item_ids:
        return []
    seen = set()
    unique = []
    for s in source_item_ids:
        if s is None or not str(s).strip():
            continue
        k = str(s).strip()
        if k not in seen:
            seen.add(k)
            unique.append(k)
    if not unique:
        return []
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            placeholders = ",".join("?" * len(unique))
            sql = f'''
                SELECT id, source_shop_id, source_item_id, my_shop_id, my_item_id, title, shelf_status,
                       source_json, mine_json, user_id, created_at, updated_at, is_deleted, relay_chat, COALESCE(ai_rewritten, 0), COALESCE(keyword_category, '')
                FROM collected_items
                WHERE is_deleted = 0 AND source_item_id IN ({placeholders})
            '''
            db._execute_sql(cursor, sql, tuple(unique))
            rows = cursor.fetchall()
            def _row_dict(r):
                d = {"id": r[0], "source_shop_id": r[1], "source_item_id": r[2], "my_shop_id": r[3],
                     "my_item_id": r[4], "title": r[5], "shelf_status": r[6], "source_json": r[7],
                     "mine_json": r[8], "user_id": r[9], "created_at": r[10], "updated_at": r[11], "is_deleted": r[12]}
                d["relay_chat"] = r[13] if len(r) > 13 else 0
                d["ai_rewritten"] = 1 if (len(r) > 14 and r[14]) else 0
                d["keyword_category"] = r[15] if len(r) > 15 else ""
                return d
            sid_to_row = {str(r[2]): _row_dict(r) for r in rows}
            return [sid_to_row[k] for k in unique if k in sid_to_row]
        except Exception as e:
            logger.error(f"根据 source_item_id 查询采集记录失败: {e}")
            return []


def get_collected_items_by_source_item_ids_list(db, source_item_ids: list) -> list:
    """根据 source_item_id 列表只查展示用字段（不含 source_json、mine_json），用于发布失败列表。返回与传入顺序一致，含 is_deleted。"""
    if not source_item_ids:
        return []
    seen = set()
    unique = []
    for s in source_item_ids:
        if s is None or not str(s).strip():
            continue
        k = str(s).strip()
        if k not in seen:
            seen.add(k)
            unique.append(k)
    if not unique:
        return []
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            placeholders = ",".join("?" * len(unique))
            sql = f'''
                SELECT id, source_shop_id, source_item_id, my_shop_id, my_item_id, title,
                       created_at, updated_at, relay_chat, COALESCE(keyword_category, ''), COALESCE(ai_rewritten, 0), COALESCE(collector_username, ''), is_deleted
                FROM collected_items
                WHERE source_item_id IN ({placeholders})
            '''
            db._execute_sql(cursor, sql, tuple(unique))
            rows = cursor.fetchall()
            sid_to_row = {str(r[2]): _list_row_dict(r, has_is_deleted=True) for r in rows}
            return [sid_to_row[k] for k in unique if k in sid_to_row]
        except Exception as e:
            logger.error(f"根据 source_item_id 查询采集记录(list)失败: {e}")
            return []


def soft_delete_collected_items(db, ids: list) -> int:
    """软删除采集记录（设置 is_deleted=1），返回成功条数。并更新 count_stats：total/pending_base/collected_fail。"""
    if not ids:
        return 0
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            placeholders = ",".join("?" * len(ids))
            # 先查出将被删的每条是否在 publish_record、是否标记失败，再执行删除
            db._execute_sql(cursor, f'''
                SELECT ci.id,
                    (SELECT 1 FROM publish_record pr WHERE pr.collect_id = ci.id LIMIT 1),
                    ci.last_publish_fail_at
                FROM collected_items ci
                WHERE ci.id IN ({placeholders}) AND ci.is_deleted = 0
            ''', tuple(ids))
            rows = cursor.fetchall()
            n_total = len(rows) if rows else 0
            n_pending = sum(1 for r in rows if not (r[1])) if rows else 0
            n_fail = sum(1 for r in rows if r[2]) if rows else 0
            db._execute_sql(cursor, f'''
                UPDATE collected_items SET is_deleted = 1, updated_at = datetime('now')
                WHERE id IN ({placeholders})
            ''', tuple(ids))
            conn.commit()
            cnt = cursor.rowcount or 0
            if cnt > 0:
                try:
                    from .db_count_stats import inc_count_stat, KEY_COLLECTED_TOTAL, KEY_COLLECTED_PENDING_BASE, KEY_COLLECTED_FAIL
                    inc_count_stat(db, KEY_COLLECTED_TOTAL, -n_total)
                    inc_count_stat(db, KEY_COLLECTED_PENDING_BASE, -n_pending)
                    inc_count_stat(db, KEY_COLLECTED_FAIL, -n_fail)
                except Exception:
                    pass
            return cnt
        except Exception as e:
            logger.error(f"软删除采集记录失败: {e}")
            return 0


def soft_delete_item1688(db, ids: list) -> int:
    """软删除 1688 采集记录（设置 is_deleted=1），返回成功条数。"""
    if not ids:
        return 0
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            placeholders = ",".join("?" * len(ids))
            db._execute_sql(cursor, f'''
                UPDATE item1688 SET is_deleted = 1, updated_at = NOW()
                WHERE id IN ({placeholders})
            ''', tuple(ids))
            conn.commit()
            cnt = cursor.rowcount or 0
            return cnt
        except Exception as e:
            logger.error(f"软删除 1688 采集记录失败: {e}")
            return 0


def set_collected_items_relay_chat(db, ids: list, enabled: bool) -> int:
    """批量设置采集记录的转聊开关。返回成功条数。"""
    if not ids:
        return 0
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            placeholders = ",".join("?" * len(ids))
            val = 1 if enabled else 0
            db._execute_sql(cursor, f'''
                UPDATE collected_items SET relay_chat = ?, updated_at = datetime('now')
                WHERE id IN ({placeholders})
            ''', (val, *ids))
            conn.commit()
            return cursor.rowcount or 0
        except Exception as e:
            logger.error(f"设置转聊失败: {e}")
            return 0


def mark_collected_items_publish_failed(db, collect_ids: list, source_item_ids: list) -> int:
    """将指定采集记录标记为「发布失败」（写入 last_publish_fail_at），重启后仍可见。返回更新条数。"""
    if not collect_ids and not source_item_ids:
        return 0
    now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            n = 0
            if collect_ids:
                placeholders = ",".join("?" * len(collect_ids))
                db._execute_sql(cursor, f'''
                    UPDATE collected_items SET last_publish_fail_at = ? WHERE id IN ({placeholders}) AND is_deleted = 0
                ''', (now_ts, *collect_ids))
                n += cursor.rowcount or 0
            if source_item_ids:
                placeholders = ",".join("?" * len(source_item_ids))
                db._execute_sql(cursor, f'''
                    UPDATE collected_items SET last_publish_fail_at = ? WHERE source_item_id IN ({placeholders}) AND is_deleted = 0
                ''', (now_ts, *source_item_ids))
                n += cursor.rowcount or 0
            conn.commit()
            if n > 0:
                try:
                    from .db_count_stats import inc_count_stat, KEY_COLLECTED_FAIL
                    inc_count_stat(db, KEY_COLLECTED_FAIL, n)
                except Exception:
                    pass
            return n
        except Exception as e:
            if getattr(e, "errno", None) == 1054 or (getattr(e, "args", None) and len(e.args) >= 1 and e.args[0] == 1054):
                return 0
            logger.error(f"标记发布失败失败: {e}")
            return 0


def clear_collected_item_publish_failed(db, collect_id: int) -> bool:
    """发布成功后清除该采集的发布失败标记（从发布失败列表移除）。并更新 count_stats collected_fail -1。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "UPDATE collected_items SET last_publish_fail_at = NULL WHERE id = ?", (collect_id,))
            conn.commit()
            n = cursor.rowcount or 0
            if n > 0:
                try:
                    from .db_count_stats import inc_count_stat, KEY_COLLECTED_FAIL
                    inc_count_stat(db, KEY_COLLECTED_FAIL, -1)
                except Exception:
                    pass
            return n > 0
        except Exception as e:
            if getattr(e, "errno", None) == 1054 or (getattr(e, "args", None) and len(e.args) >= 1 and e.args[0] == 1054):
                return False
            logger.error(f"清除发布失败标记失败: {e}")
            return False


def get_collected_fail_count(db, scope_user_ids: list = None, pending_collector_usernames: list = None) -> int:
    """闲鱼发布失败条数：collected_items 中 last_publish_fail_at 非空的记录数。
    pending_collector_usernames 非 None 时按采集人与待发一致（通常 [当前登录 username]）；与 scope_user_ids 二选一，优先 pending_collector_usernames。
    scope_user_ids 仅在不传 pending_collector_usernames 时生效（兼容旧调用）。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            where = ["is_deleted = 0", "last_publish_fail_at IS NOT NULL"]
            params = []
            if pending_collector_usernames is not None:
                if len(pending_collector_usernames) == 0:
                    where.append("1 = 0")
                else:
                    _append_collector_username_bucket(where, params, pending_collector_usernames)
            else:
                _append_scope_user_ids(where, params, scope_user_ids)
            sql = "SELECT COUNT(*) FROM collected_items WHERE " + " AND ".join(where)
            db._execute_sql(cursor, sql, tuple(params))
            row = cursor.fetchone()
            return int(row[0] or 0) if row else 0
        except Exception as e:
            logger.error(f"查询闲鱼发布失败条数失败: {e}")
            return 0


def get_publish_fail_ids_from_db(db, scope_user_ids: list = None, pending_collector_usernames: list = None) -> set:
    """从数据库读取「发布失败」id 集合。pending_collector_usernames 非 None 时按采集人过滤（与待发一致）；优先于 scope_user_ids。"""
    out = set()
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            where = ["is_deleted = 0", "last_publish_fail_at IS NOT NULL"]
            params = []
            if pending_collector_usernames is not None:
                if len(pending_collector_usernames) == 0:
                    return set()
                _append_collector_username_bucket(where, params, pending_collector_usernames)
            else:
                _append_scope_user_ids(where, params, scope_user_ids)
            sql = "SELECT id, source_item_id FROM collected_items WHERE " + " AND ".join(where)
            db._execute_sql(cursor, sql, tuple(params))
            for row in cursor.fetchall() or []:
                if row[0] is not None:
                    out.add("id=" + str(row[0]))
                if row[1] and str(row[1]).strip():
                    out.add(str(row[1]).strip())
            return out
        except Exception as e:
            if getattr(e, "errno", None) == 1054 or (getattr(e, "args", None) and len(e.args) >= 1 and e.args[0] == 1054):
                return set()
            logger.error(f"读取发布失败列表失败: {e}")
            return set()


def merge_amap_poi_cache_with_remote(db) -> tuple:
    """仅远程 MySQL，无本地 POI 合并，直接返回 (0, 0)。"""
    return (0, 0)


def _parse_poi_row(row) -> Optional[dict]:
    """解析 POI 缓存行，无效则返回 None。"""
    if not row or not row[0]:
        return None
    try:
        return json.loads(row[0])
    except Exception:
        return None


def get_all_amap_poi_cache(db) -> dict:
    """一次性从远程拉取全部 POI 缓存，供采集开始时灌入内存/本地 JSON，减少采集过程打库。返回 {keyword: result_dict}，仅含地址完整的项。"""
    out = {}
    remote_conn = getattr(db, "get_poi_remote_connection", lambda: None)()
    if not remote_conn:
        return out
    with db.lock:
        try:
            cur = remote_conn.cursor()
            cur.execute("SELECT keyword, result_json FROM amap_poi_cache")
            for row in cur.fetchall() or []:
                if not row or not row[0] or not row[1]:
                    continue
                key = (row[0] or "").strip()
                data = _parse_poi_row((row[1],))
                if not key or not data or not isinstance(data, dict):
                    continue
                if not data.get("poiId") or data.get("divisionId") in (None, "", 0) or not data.get("gps"):
                    continue
                out[key] = data
        except Exception as e:
            logger.debug(f"POI 全量拉取失败: {e}")
    return out


def get_amap_poi_cache(db, keyword: str) -> Optional[dict]:
    """高德 POI 缓存：采集时只读远程；无缓存则返回 None，由调用方调 API 获取后写回远程。"""
    if not keyword or not isinstance(keyword, str):
        return None
    key = keyword.strip()
    if not key:
        return None
    remote_conn = getattr(db, "get_poi_remote_connection", lambda: None)()
    if remote_conn:
        with db.lock:
            try:
                cur = remote_conn.cursor()
                cur.execute("SELECT result_json FROM amap_poi_cache WHERE keyword = %s", (key,))
                row = cur.fetchone()
                data = _parse_poi_row(row)
                if data and isinstance(data, dict):
                    has_poi = bool(data.get("poiId"))
                    has_div = data.get("divisionId") not in (None, "", 0)
                    has_gps = bool(data.get("gps"))
                    if has_poi and has_div and has_gps:
                        return data
                    logger.info(f"高德缓存读取 keyword={key} 远程有数据但地址不完整")
            except Exception as e:
                logger.debug(f"POI 远程读取失败 keyword={key}: {e}")
    logger.info(f"高德缓存读取 keyword={key} 无数据（远程未命中）")
    return None

def set_amap_poi_cache(db, keyword: str, result: dict) -> bool:
    """高德 POI 缓存：采集时 API 获取到后仅写远程 MySQL。"""
    if not keyword or not isinstance(keyword, str) or not result or not isinstance(result, dict):
        return False
    key = keyword.strip()
    if not key:
        return False
    payload = json.dumps(result, ensure_ascii=False)
    remote_conn = getattr(db, "get_poi_remote_connection", lambda: None)()
    if remote_conn:
        with db.lock:
            try:
                cur = remote_conn.cursor()
                cur.execute(
                    "INSERT INTO amap_poi_cache (keyword, result_json, created_at) VALUES (%s, %s, NOW()) ON DUPLICATE KEY UPDATE result_json = VALUES(result_json), created_at = NOW()",
                    (key, payload)
                )
                remote_conn.commit()
            except Exception as e:
                logger.debug(f"写入高德缓存到远程失败 keyword={key}: {e}")
    return bool(remote_conn)

def update_collected_item_my_item_id(db, row_id: int, my_item_id: str) -> bool:
    """发布成功后更新采集记录的 my_item_id。存规范形式以便与在售同步 id 对上。"""
    canonical_mid = _canonical_my_item_id_early(my_item_id or "")
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                UPDATE collected_items SET my_item_id = ?, updated_at = datetime('now')
                WHERE id = ?
            ''', (canonical_mid or "", row_id))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            _invalidate_main_conn_on_error(db, e)
            logger.error(f"更新采集记录 my_item_id 失败: {e}")
            return False

def insert_publish_record(db, collect_id: int, my_shop_id: str, my_item_id: str, shop_nickname: str = None) -> bool:
    """发布成功时写入：某店铺(uid)发布了某条采集，并记录该 uid 对应昵称，建立 uid↔昵称 关系。my_item_id 存规范形式以便与在售同步 id 对上。"""
    if not my_shop_id or not my_item_id:
        return False
    canonical_mid = _canonical_my_item_id_early(my_item_id)
    if not canonical_mid:
        return False
    nick = (shop_nickname or "").strip() if shop_nickname else ""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                INSERT INTO publish_record (collect_id, my_shop_id, my_item_id, shop_nickname, created_at)
                VALUES (?, ?, ?, ?, NOW())
                ON DUPLICATE KEY UPDATE my_item_id = VALUES(my_item_id), shop_nickname = VALUES(shop_nickname), created_at = NOW()
            ''', (collect_id, str(my_shop_id).strip(), canonical_mid, nick if nick else None))
            conn.commit()
            clear_collected_item_publish_failed(db, collect_id)
            try:
                from .db_count_stats import inc_count_stat, KEY_COLLECTED_PENDING_BASE, KEY_MY_SHOP_ITEMS
                inc_count_stat(db, KEY_COLLECTED_PENDING_BASE, -1)
                inc_count_stat(db, KEY_MY_SHOP_ITEMS, 1, str(my_shop_id).strip())
            except Exception:
                pass
            return True
        except Exception as e:
            _invalidate_main_conn_on_error(db, e)
            logger.error(f"写入 publish_record 失败: {e}")
            return False


def _mysql_flush_publish_batch_procedure_sql():
    """返回 MySQL 存储过程定义：一次性接收 JSON 数组，在库内循环解包写入。"""
    return r"""
DROP PROCEDURE IF EXISTS flush_publish_batch_json;
CREATE PROCEDURE flush_publish_batch_json(IN p_json LONGTEXT CHARACTER SET utf8mb4)
BEGIN
  DECLARE n INT DEFAULT 0;
  DECLARE i INT DEFAULT 0;
  DECLARE v_row_id BIGINT;
  DECLARE v_my_shop_id, v_new_id, v_shop_nick, v_tit, v_sid, v_ssid, v_price VARCHAR(512);
  DECLARE v_snapshot JSON;
  DECLARE v_mine LONGTEXT;
  DECLARE v_merged LONGTEXT;
  DECLARE v_has_shop TINYINT DEFAULT 0;
  DECLARE v_ai_rewritten, v_set_relay TINYINT DEFAULT 0;
  DECLARE _json_err INT DEFAULT 0;
  DECLARE CONTINUE HANDLER FOR SQLEXCEPTION SET _json_err = 1;

  SET n = JSON_LENGTH(p_json);
  WHILE i < n DO
    SET v_row_id = CAST(JSON_UNQUOTE(JSON_EXTRACT(p_json, CONCAT('$[', i, '].row_id'))) AS UNSIGNED);
    SET v_new_id = TRIM(COALESCE(JSON_UNQUOTE(JSON_EXTRACT(p_json, CONCAT('$[', i, '].new_id'))), ''));
    IF v_row_id IS NOT NULL AND v_new_id != '' THEN
      SET v_my_shop_id = TRIM(COALESCE(JSON_UNQUOTE(JSON_EXTRACT(p_json, CONCAT('$[', i, '].my_shop_id'))), ''));
      SET v_shop_nick = TRIM(COALESCE(JSON_UNQUOTE(JSON_EXTRACT(p_json, CONCAT('$[', i, '].shop_nick'))), ''));
      SET v_tit = LEFT(COALESCE(JSON_UNQUOTE(JSON_EXTRACT(p_json, CONCAT('$[', i, '].tit'))), ''), 500);
      SET v_sid = TRIM(COALESCE(JSON_UNQUOTE(JSON_EXTRACT(p_json, CONCAT('$[', i, '].source_item_id'))), ''));
      SET v_ssid = TRIM(COALESCE(JSON_UNQUOTE(JSON_EXTRACT(p_json, CONCAT('$[', i, '].source_shop_id'))), ''));
      SET v_price = LEFT(COALESCE(JSON_UNQUOTE(JSON_EXTRACT(p_json, CONCAT('$[', i, '].price'))), ''), 64);
      SET v_has_shop = IF(v_my_shop_id != '', 1, 0);
      SET v_ai_rewritten = IF(LOWER(TRIM(COALESCE(JSON_UNQUOTE(JSON_EXTRACT(p_json, CONCAT('$[', i, '].ai_rewritten'))), 'false'))) IN ('true','1'), 1, 0);
      SET v_set_relay = IF(LOWER(TRIM(COALESCE(JSON_UNQUOTE(JSON_EXTRACT(p_json, CONCAT('$[', i, '].set_relay_after'))), 'false'))) IN ('true','1'), 1, 0);

      IF v_has_shop THEN
        INSERT INTO publish_record (collect_id, my_shop_id, my_item_id, shop_nickname, created_at)
        VALUES (v_row_id, v_my_shop_id, v_new_id, NULLIF(v_shop_nick, ''), NOW())
        ON DUPLICATE KEY UPDATE my_item_id = VALUES(my_item_id), shop_nickname = VALUES(shop_nickname), created_at = NOW();
      END IF;

      UPDATE collected_items SET last_publish_fail_at = NULL WHERE id = v_row_id;
      UPDATE collected_items SET my_item_id = v_new_id, updated_at = NOW() WHERE id = v_row_id;
      UPDATE collected_items SET source_item_id = v_sid, source_shop_id = v_ssid, updated_at = NOW() WHERE id = v_row_id;

      SET v_snapshot = JSON_EXTRACT(p_json, CONCAT('$[', i, '].publish_snapshot'));
      IF v_snapshot IS NOT NULL AND JSON_TYPE(v_snapshot) != 'NULL' THEN
        SELECT COALESCE(mine_json, '{}') INTO v_mine FROM collected_items WHERE id = v_row_id LIMIT 1;
        IF NOT JSON_VALID(v_mine) THEN
          SET v_mine = '{}';
        END IF;
        SET _json_err = 0;
        SET v_merged = JSON_SET(v_mine, '$.publish_snapshot', v_snapshot);
        IF _json_err THEN
          SET v_merged = JSON_OBJECT('publish_snapshot', v_snapshot);
        END IF;
        UPDATE collected_items SET mine_json = v_merged, updated_at = NOW() WHERE id = v_row_id;
      END IF;

      IF v_ai_rewritten THEN
        UPDATE collected_items SET ai_rewritten = 1, updated_at = NOW() WHERE id = v_row_id;
      END IF;

      IF v_set_relay THEN
        UPDATE collected_items SET relay_chat = 1, updated_at = NOW() WHERE id = v_row_id;
      END IF;

      IF v_has_shop THEN
        INSERT INTO my_shop_items (my_shop_id, item_id, title, price, updated_at, published_at)
        VALUES (v_my_shop_id, v_new_id, v_tit, v_price, NOW(), NOW())
        ON DUPLICATE KEY UPDATE title = VALUES(title), price = VALUES(price), updated_at = NOW();
      END IF;
    END IF;
    SET i = i + 1;
  END WHILE;
END
"""


def _ensure_flush_publish_batch_procedure(db):
    """MySQL：若不存在则创建 flush_publish_batch_json 存储过程。"""
    if not getattr(db, "use_mysql", False):
        return False
    full_sql = _mysql_flush_publish_batch_procedure_sql().strip()
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            cursor.execute("DROP PROCEDURE IF EXISTS flush_publish_batch_json")
            idx = full_sql.upper().find("CREATE PROCEDURE")
            if idx >= 0:
                create_sql = full_sql[idx:].rstrip().rstrip(";")
                cursor.execute(create_sql)
            conn.commit()
            return True
        except Exception as e:
            logger.warning("创建存储过程 flush_publish_batch_json 失败（将回退逐条写库）: %s", e)
            try:
                conn.rollback()
            except Exception:
                pass
            return False


def _flush_publish_batch_to_db_via_json(db, success_list: list) -> int:
    """MySQL：将 success_list 序列化为 JSON，一次提交给数据库，由存储过程在库内解包写入。返回写入条数，失败返回 0。"""
    if not success_list or not getattr(db, "use_mysql", False):
        return 0
    try:
        payload = []
        for rec in success_list:
            if not isinstance(rec, dict):
                continue
            row_id = rec.get("row_id")
            new_id = _canonical_my_item_id_early((rec.get("new_id") or "").strip())
            if row_id is None or not new_id:
                continue
            item = {
                "row_id": row_id,
                "my_shop_id": (rec.get("my_shop_id") or "").strip(),
                "new_id": new_id,
                "shop_nick": (rec.get("shop_nick") or "").strip(),
                "tit": (rec.get("tit") or "")[:500],
                "source_item_id": (rec.get("source_item_id") or "").strip(),
                "source_shop_id": (rec.get("source_shop_id") or "").strip(),
                "price": str(rec.get("price") or "")[:64],
                "ai_rewritten": bool(rec.get("ai_rewritten")),
                "set_relay_after": bool(rec.get("set_relay_after")),
            }
            snap = rec.get("publish_snapshot")
            item["publish_snapshot"] = snap if isinstance(snap, dict) else None
            payload.append(item)
        if not payload:
            return 0
        json_str = json.dumps(payload, ensure_ascii=False)
        with db.lock:
            conn = db.get_connection()
            cursor = conn.cursor()
            cursor.execute("CALL flush_publish_batch_json(%s)", (json_str,))
            conn.commit()
        logger.info("发布批次已通过 JSON 一次性提交，库内解包写入 %d 条", len(payload))
        return len(payload)
    except Exception as e:
        _invalidate_main_conn_on_error(db, e)
        err = str(e) if e else repr(e)
        logger.warning("发布批次 JSON 提交失败（将回退逐条写库）: " + err)
        try:
            conn = getattr(db, "get_connection", lambda: None)()
            if conn:
                conn.rollback()
        except Exception:
            pass
        return 0


def insert_publish_success_single(db, rec: dict):
    """发一条插一条：单条发布成功后立即写入数据库，不依赖本机 JSON 缓存。rec 同 flush_publish_batch_to_db 单条结构。返回 (True, None) 成功，(False, 错误信息) 失败。"""
    if not rec or not isinstance(rec, dict):
        return (False, "rec 为空或非 dict")
    row_id = rec.get("row_id")
    my_shop_id = (rec.get("my_shop_id") or "").strip()
    new_id = _canonical_my_item_id_early((rec.get("new_id") or "").strip())
    if row_id is None or not new_id:
        return (False, "row_id 或 new_id 为空")
    use_mysql = getattr(db, "use_mysql", False)
    ts = "NOW()" if use_mysql else "datetime('now')"
    shop_nick = (rec.get("shop_nick") or "").strip() or None
    tit = (rec.get("tit") or "")[:500]
    source_item_id = (rec.get("source_item_id") or "").strip()
    source_shop_id = (rec.get("source_shop_id") or "").strip()
    publish_snapshot = rec.get("publish_snapshot") if isinstance(rec.get("publish_snapshot"), dict) else None
    price = str(rec.get("price") or "")[:64]
    ai_rewritten = bool(rec.get("ai_rewritten"))
    set_relay = bool(rec.get("set_relay_after"))
    has_shop = bool(my_shop_id)
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            if has_shop:
                if use_mysql:
                    db._execute_sql(cursor, '''
                        INSERT INTO publish_record (collect_id, my_shop_id, my_item_id, shop_nickname, created_at)
                        VALUES (?, ?, ?, ?, NOW())
                        ON DUPLICATE KEY UPDATE my_item_id = VALUES(my_item_id), shop_nickname = VALUES(shop_nickname), created_at = NOW()
                    ''', (row_id, my_shop_id, new_id, shop_nick))
                else:
                    try:
                        db._execute_sql(cursor, '''
                            INSERT OR REPLACE INTO publish_record (collect_id, my_shop_id, my_item_id, shop_nickname, created_at)
                            VALUES (?, ?, ?, ?, datetime('now'))
                        ''', (row_id, my_shop_id, new_id, shop_nick))
                    except Exception:
                        db._execute_sql(cursor, '''
                            INSERT OR REPLACE INTO publish_record (collect_id, my_shop_id, my_item_id, created_at)
                            VALUES (?, ?, ?, datetime('now'))
                        ''', (row_id, my_shop_id, new_id))
            try:
                db._execute_sql(cursor, "UPDATE collected_items SET last_publish_fail_at = NULL WHERE id = ?", (row_id,))
            except Exception:
                pass
            db._execute_sql(cursor, f'''
                UPDATE collected_items SET my_item_id = ?, updated_at = {ts}
                WHERE id = ?
            ''', (new_id, row_id))
            if source_item_id or source_shop_id:
                db._execute_sql(cursor, f'''
                    UPDATE collected_items SET source_item_id = ?, source_shop_id = ?, updated_at = {ts}
                    WHERE id = ?
                ''', (source_item_id or "", source_shop_id or "", row_id))
            if publish_snapshot:
                db._execute_sql(cursor, "SELECT mine_json FROM collected_items WHERE id = ?", (row_id,))
                row = cursor.fetchone()
                mine_obj = {}
                if row and row[0]:
                    try:
                        mine_obj = json.loads(row[0]) if isinstance(row[0], str) else (row[0] or {})
                    except (json.JSONDecodeError, TypeError):
                        mine_obj = {}
                if isinstance(mine_obj, dict):
                    mine_obj["publish_snapshot"] = publish_snapshot
                    mine_str = json.dumps(mine_obj, ensure_ascii=False)
                    db._execute_sql(cursor, f'''
                        UPDATE collected_items SET mine_json = ?, updated_at = {ts}
                        WHERE id = ?
                    ''', (mine_str, row_id))
            if ai_rewritten:
                db._execute_sql(cursor, f"UPDATE collected_items SET ai_rewritten = 1, updated_at = {ts} WHERE id = ?", (row_id,))
            if set_relay:
                db._execute_sql(cursor, f"UPDATE collected_items SET relay_chat = 1, updated_at = {ts} WHERE id = ?", (row_id,))
            if has_shop:
                if use_mysql:
                    db._execute_sql(cursor, '''
                        INSERT INTO my_shop_items (my_shop_id, item_id, title, price, updated_at, published_at)
                        VALUES (?, ?, ?, ?, NOW(), NOW())
                        ON DUPLICATE KEY UPDATE title = VALUES(title), price = VALUES(price), updated_at = NOW()
                    ''', (my_shop_id, new_id, tit, price))
                else:
                    db._execute_sql(cursor, '''
                        INSERT OR REPLACE INTO my_shop_items (my_shop_id, item_id, title, price, updated_at, published_at)
                        VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))
                    ''', (my_shop_id, new_id, tit, price))
            conn.commit()
            # 发一条插一条时也更新 count_stats，否则「待发」按钮数字不会随发布成功而减少（超管等用缓存时）
            try:
                from .db_count_stats import inc_count_stat, KEY_COLLECTED_PENDING_BASE, KEY_MY_SHOP_ITEMS
                inc_count_stat(db, KEY_COLLECTED_PENDING_BASE, -1)
                if has_shop and my_shop_id:
                    inc_count_stat(db, KEY_MY_SHOP_ITEMS, 1, str(my_shop_id).strip())
            except Exception:
                pass
            return (True, None)
        except Exception as e:
            _invalidate_main_conn_on_error(db, e)
            err_msg = "%s: %s" % (type(e).__name__, e)
            logger.error("单条发布写库失败: %s", err_msg)
            try:
                conn.rollback()
            except Exception:
                pass
            return (False, err_msg)


def flush_publish_batch_to_db(db, success_list: list) -> int:
    """发布批次结束后，将内存中的成功列表一次性写入数据库。success_list 每项为 dict：row_id, my_shop_id, new_id, shop_nick, tit, source_item_id, source_shop_id, publish_snapshot, price, ai_rewritten, set_relay_after。MySQL 优先走「一次性 JSON 提交、库内解包」；失败或非 MySQL 时逐条写库。返回写入条数。"""
    if not success_list:
        return 0
    use_mysql = getattr(db, "use_mysql", False)
    if use_mysql:
        if not getattr(db, "_flush_publish_batch_procedure_created", False):
            if _ensure_flush_publish_batch_procedure(db):
                setattr(db, "_flush_publish_batch_procedure_created", True)
        n = _flush_publish_batch_to_db_via_json(db, success_list)
        if n > 0:
            return n
        # 存储过程不存在或失败时回退逐条
    # 仅 MySQL：使用 NOW()
    ts = "NOW()"
    written = 0
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            relay_ids = []
            for rec in success_list:
                if not isinstance(rec, dict):
                    continue
                row_id = rec.get("row_id")
                my_shop_id = (rec.get("my_shop_id") or "").strip()
                new_id = _canonical_my_item_id_early((rec.get("new_id") or "").strip())
                if row_id is None or not new_id:
                    continue
                shop_nick = (rec.get("shop_nick") or "").strip() or None
                tit = (rec.get("tit") or "")[:500]
                source_item_id = (rec.get("source_item_id") or "").strip()
                source_shop_id = (rec.get("source_shop_id") or "").strip()
                publish_snapshot = rec.get("publish_snapshot") if isinstance(rec.get("publish_snapshot"), dict) else None
                price = str(rec.get("price") or "")[:64]
                ai_rewritten = bool(rec.get("ai_rewritten"))
                set_relay = bool(rec.get("set_relay_after"))
                has_shop = bool(my_shop_id)

                # publish_record（仅在有 my_shop_id 时写入）
                if has_shop:
                    if use_mysql:
                        db._execute_sql(cursor, '''
                            INSERT INTO publish_record (collect_id, my_shop_id, my_item_id, shop_nickname, created_at)
                            VALUES (?, ?, ?, ?, NOW())
                            ON DUPLICATE KEY UPDATE my_item_id = VALUES(my_item_id), shop_nickname = VALUES(shop_nickname), created_at = NOW()
                        ''', (row_id, my_shop_id, new_id, shop_nick))
                    else:
                        try:
                            db._execute_sql(cursor, '''
                                INSERT OR REPLACE INTO publish_record (collect_id, my_shop_id, my_item_id, shop_nickname, created_at)
                                VALUES (?, ?, ?, ?, datetime('now'))
                            ''', (row_id, my_shop_id, new_id, shop_nick))
                        except Exception:
                            db._execute_sql(cursor, '''
                                INSERT OR REPLACE INTO publish_record (collect_id, my_shop_id, my_item_id, created_at)
                                VALUES (?, ?, ?, datetime('now'))
                            ''', (row_id, my_shop_id, new_id))
                # 清除发布失败标记
                try:
                    db._execute_sql(cursor, "UPDATE collected_items SET last_publish_fail_at = NULL WHERE id = ?", (row_id,))
                except Exception:
                    pass
                # collected_items: my_item_id
                db._execute_sql(cursor, f'''
                    UPDATE collected_items SET my_item_id = ?, updated_at = {ts}
                    WHERE id = ?
                ''', (new_id, row_id))
                # collected_items: source_item_id, source_shop_id（有值才更新）
                if source_item_id or source_shop_id:
                    db._execute_sql(cursor, f'''
                        UPDATE collected_items SET source_item_id = ?, source_shop_id = ?, updated_at = {ts}
                        WHERE id = ?
                    ''', (source_item_id or "", source_shop_id or "", row_id))
                # collected_items: publish_snapshot -> mine_json
                if publish_snapshot:
                    db._execute_sql(cursor, "SELECT mine_json FROM collected_items WHERE id = ?", (row_id,))
                    row = cursor.fetchone()
                    mine_obj = {}
                    if row and row[0]:
                        try:
                            mine_obj = json.loads(row[0]) if isinstance(row[0], str) else (row[0] or {})
                        except (json.JSONDecodeError, TypeError):
                            mine_obj = {}
                    if isinstance(mine_obj, dict):
                        mine_obj["publish_snapshot"] = publish_snapshot
                        mine_str = json.dumps(mine_obj, ensure_ascii=False)
                        db._execute_sql(cursor, f'''
                            UPDATE collected_items SET mine_json = ?, updated_at = {ts}
                            WHERE id = ?
                        ''', (mine_str, row_id))
                if ai_rewritten:
                    db._execute_sql(cursor, f"UPDATE collected_items SET ai_rewritten = 1, updated_at = {ts} WHERE id = ?", (row_id,))
                if set_relay:
                    relay_ids.append(row_id)
                # my_shop_items（仅在有 my_shop_id 时写入）
                if has_shop:
                    if use_mysql:
                        db._execute_sql(cursor, '''
                            INSERT INTO my_shop_items (my_shop_id, item_id, title, price, updated_at, published_at)
                            VALUES (?, ?, ?, ?, NOW(), NOW())
                            ON DUPLICATE KEY UPDATE title = VALUES(title), price = VALUES(price), updated_at = NOW()
                        ''', (my_shop_id, new_id, tit, price))
                    else:
                        db._execute_sql(cursor, '''
                            INSERT OR REPLACE INTO my_shop_items (my_shop_id, item_id, title, price, updated_at, published_at)
                            VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))
                        ''', (my_shop_id, new_id, tit, price))
                written += 1
                # 每 20 条打一条进度，避免整批写库时长时间无输出被误认为卡死
                if written % 20 == 0:
                    logger.info("发布批次写库进度: 已处理 %d/%d 条", written, len(success_list))
            if relay_ids:
                ph = ",".join("?" * len(relay_ids))
                db._execute_sql(cursor, f"UPDATE collected_items SET relay_chat = 1, updated_at = {ts} WHERE id IN ({ph})", tuple(relay_ids))
            logger.info("发布批次即将提交事务，本批写入 %d 条", written)
            conn.commit()
            logger.info("发布批次已提交成功，共 %d 条", written)
        except Exception as e:
            _invalidate_main_conn_on_error(db, e)
            logger.error("批次写入发布记录失败（已回滚）: %s", e)
            try:
                conn.rollback()
            except Exception:
                pass
            return 0
    return written


def get_published_shops_by_collect_ids(db, collect_ids: list) -> dict:
    """按采集 id 列表查询「哪些店铺发布过」，返回 {collect_id: [{"shop_id": uid, "nickname": 昵称}, ...]}，昵称优先用库存。"""
    if not collect_ids:
        return {}
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            placeholders = ",".join("?" * len(collect_ids))
            try:
                db._execute_sql(cursor, f'''
                    SELECT collect_id, my_shop_id, COALESCE(shop_nickname, '') FROM publish_record
                    WHERE collect_id IN ({placeholders})
                    ORDER BY collect_id, my_shop_id
                ''', tuple(collect_ids))
                has_nick = True
            except Exception as col_err:
                if getattr(col_err, "errno", None) == 1054 or (getattr(col_err, "args", ()) and len(col_err.args) >= 1 and col_err.args[0] == 1054):
                    db._execute_sql(cursor, f'''
                        SELECT collect_id, my_shop_id FROM publish_record
                        WHERE collect_id IN ({placeholders})
                        ORDER BY collect_id, my_shop_id
                    ''', tuple(collect_ids))
                    has_nick = False
                else:
                    raise
            rows = cursor.fetchall()
            out = {}
            for r in rows:
                cid, sid = r[0], str(r[1] or "").strip()
                nick = str(r[2] or "").strip() if has_nick and len(r) > 2 else ""
                if cid not in out:
                    out[cid] = []
                if sid:
                    entry = {"shop_id": sid, "nickname": nick}
                    if not any(x.get("shop_id") == sid for x in out[cid]):
                        out[cid].append(entry)
            return out
        except Exception as e:
            logger.error(f"查询 publish_record 按 collect_id 失败: {e}")
            return {}

def update_collected_item_source_info(db, row_id: int, source_item_id: str = None, source_shop_id: str = None) -> bool:
    """发布成功时用当前 row 的源信息回写，避免因 AI 改文案等流程导致源商品ID/原店铺ID 丢失。传入非空则写入，传入空则保留库内原值不覆盖。"""
    sid = (source_item_id or "").strip()
    sshop = (source_shop_id or "").strip()
    if not sid and not sshop:
        return True
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "SELECT source_item_id, source_shop_id FROM collected_items WHERE id = ?", (row_id,))
            row = cursor.fetchone()
            cur_sid = (row[0] or "").strip() if row else ""
            cur_sshop = (row[1] or "").strip() if row else ""
            new_sid = sid if sid else cur_sid
            new_sshop = sshop if sshop else cur_sshop
            db._execute_sql(cursor, '''
                UPDATE collected_items SET source_item_id = ?, source_shop_id = ?, updated_at = datetime('now')
                WHERE id = ?
            ''', (new_sid, new_sshop, row_id))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            _invalidate_main_conn_on_error(db, e)
            logger.error(f"更新采集记录 source 信息失败: {e}")
            return False

def update_collected_item_publish_snapshot(db, row_id: int, snapshot_dict: dict) -> bool:
    """发布成功后将本店商品快照（标题、描述、价格、图片、地址等）写入 mine_json.publish_snapshot，供「删除后更新发布」从库发布，避免频繁调闲鱼详情 API。"""
    if not snapshot_dict or not isinstance(snapshot_dict, dict):
        return False
    with db.lock:
        try:
            import json
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "SELECT mine_json FROM collected_items WHERE id = ?", (row_id,))
            row = cursor.fetchone()
            mine_obj = {}
            if row and row[0]:
                try:
                    mine_obj = json.loads(row[0]) if isinstance(row[0], str) else (row[0] or {})
                except (json.JSONDecodeError, TypeError):
                    mine_obj = {}
            if not isinstance(mine_obj, dict):
                mine_obj = {}
            mine_obj["publish_snapshot"] = snapshot_dict
            mine_str = json.dumps(mine_obj, ensure_ascii=False)
            db._execute_sql(cursor, '''
                UPDATE collected_items SET mine_json = ?, updated_at = datetime('now')
                WHERE id = ?
            ''', (mine_str, row_id))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            _invalidate_main_conn_on_error(db, e)
            logger.error(f"更新采集记录 publish_snapshot 失败: {e}")
            return False


def set_collected_item_ai_rewritten(db, row_id: int) -> bool:
    """标记该采集记录已用过 AI 改文案，再次发布同 id 时跳过 AI 改写。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            if getattr(db, "use_mysql", False):
                db._execute_sql(cursor, "UPDATE collected_items SET ai_rewritten = 1, updated_at = NOW() WHERE id = ?", (row_id,))
            else:
                db._execute_sql(cursor, "UPDATE collected_items SET ai_rewritten = 1, updated_at = datetime('now') WHERE id = ?", (row_id,))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            _invalidate_main_conn_on_error(db, e)
            logger.error(f"设置 ai_rewritten 失败: {e}")
            return False


def get_all_collected_item_ids_to_skip(db) -> set:
    """获取所有应跳过的商品ID：已采集的 source_item_id + 本店已发布的 my_item_id（用于采集前去重、跳过自己店铺）"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                SELECT source_item_id FROM collected_items WHERE is_deleted = 0
                UNION
                SELECT my_item_id FROM collected_items WHERE my_item_id IS NOT NULL AND my_item_id != '' AND is_deleted = 0
                UNION
                SELECT my_item_id FROM publish_record WHERE my_item_id IS NOT NULL AND my_item_id != ''
            ''')
            rows = cursor.fetchall()
            return {str(r[0]).strip() for r in rows if r[0]}
        except Exception as e:
            logger.error(f"获取跳过ID集合失败: {e}")
            return set()

# -------------------- 采集任务队列 collect_task_queue --------------------
def insert_collect_task(db, keyword: str, max_pages: int = 1, pause_sec: int = 20, pause_sec_max: int = None, pause_every_items: int = 30, filter_condition: str = "", collector_username: str = "") -> int:
    """添加一条关键字采集任务。filter_condition 为筛选条件摘要（显示在任务列表）。collector_username 为采集人（软件登录账号）。返回任务 id。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            p_min = max(0, min(600, pause_sec))
            p_max = pause_sec_max if pause_sec_max is not None else p_min
            p_max = max(p_min, min(600, p_max))
            p_every = max(0, min(1000, pause_every_items))
            fc = (filter_condition or "")[:512]
            coll_user = (collector_username or "")[:128]
            db._execute_sql(cursor, '''
                INSERT INTO collect_task_queue (keyword, max_pages, pause_sec, pause_sec_max, pause_every_items, filter_condition, status, sort_order, collector_username)
                SELECT ?, ?, ?, ?, ?, ?, 'pending', COALESCE(MAX(sort_order), 0) + 1, ? FROM collect_task_queue
            ''', (keyword.strip()[:128], max(1, min(100, max_pages)), p_min, p_max, p_every, fc, coll_user))
            conn.commit()
            return cursor.lastrowid
        except Exception as e:
            logger.error(f"添加采集任务失败: {e}")
            raise


def insert_collect_tasks_batch(db, keywords: list, max_pages: int = 1, pause_sec: int = 20, pause_sec_max: int = None, pause_every_items: int = 30, filter_condition: str = "", collector_username: str = "") -> int:
    """批量添加关键字采集任务，同一事务内完成，返回成功插入条数。collector_username 为采集人（软件登录账号）。"""
    if not keywords:
        return 0
    p_min = max(0, min(600, pause_sec))
    p_max = pause_sec_max if pause_sec_max is not None else p_min
    p_max = max(p_min, min(600, p_max))
    p_every = max(0, min(1000, pause_every_items))
    fc = (filter_condition or "")[:512]
    pages_val = max(1, min(100, max_pages))
    coll_user = (collector_username or "")[:128]
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "SELECT COALESCE(MAX(sort_order), 0) FROM collect_task_queue")
            row = cursor.fetchone()
            base_order = (row[0] or 0) if row else 0
            sql = '''
                INSERT INTO collect_task_queue (keyword, max_pages, pause_sec, pause_sec_max, pause_every_items, filter_condition, status, sort_order, collector_username)
                VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)
            '''
            rows = [(kw.strip()[:128], pages_val, p_min, p_max, p_every, fc, base_order + 1 + i, coll_user) for i, kw in enumerate(keywords)]
            for r in rows:
                db._execute_sql(cursor, sql, r)
            conn.commit()
            return len(rows)
        except Exception as e:
            logger.error(f"批量添加采集任务失败: {e}")
            raise


def get_collect_task_queue_all(db, allowed_collector_usernames: list = None) -> list:
    """获取全部采集任务，按 sort_order 升序。返回含 pause_sec、pause_sec_max 等。
    allowed_collector_usernames: None=不按创建人过滤（超管看全部），[]=无权限，[u1,u2,...]=仅这些账号创建的任务。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            where = []
            params = []
            if allowed_collector_usernames is not None:
                if len(allowed_collector_usernames) == 0:
                    where.append("1 = 0")
                else:
                    ph = ",".join("?" * len(allowed_collector_usernames))
                    where.append(f"(COALESCE(collector_username, '') IN ({ph}))")
                    params.extend([(u or "").strip()[:128] for u in allowed_collector_usernames])
            where_sql = " WHERE " + " AND ".join(where) if where else ""
            try:
                db._execute_sql(cursor, '''
                    SELECT id, keyword, max_pages, pause_sec, pause_sec_max, pause_every_items, status, sort_order, created_at, filter_condition, COALESCE(collector_username, ''), COALESCE(edge_publish, 0)
                    FROM collect_task_queue''' + where_sql + ''' ORDER BY sort_order ASC, id ASC
                ''', tuple(params) if params else ())
            except Exception:
                db._execute_sql(cursor, '''
                    SELECT id, keyword, max_pages, pause_sec, pause_sec_max, pause_every_items, status, sort_order, created_at, filter_condition, COALESCE(collector_username, '')
                    FROM collect_task_queue''' + where_sql + ''' ORDER BY sort_order ASC, id ASC
                ''', tuple(params) if params else ())
            rows = cursor.fetchall()
            result = []
            for r in rows:
                d = {"id": r[0], "keyword": r[1], "max_pages": r[2], "pause_sec": r[3], "status": r[6], "sort_order": r[7], "created_at": r[8]}
                d["pause_sec_max"] = r[4] if len(r) > 4 and r[4] is not None else d["pause_sec"]
                d["pause_every_items"] = r[5] if len(r) > 5 and r[5] is not None else 30
                d["filter_condition"] = r[9] if len(r) > 9 and r[9] else ""
                d["collector_username"] = (r[10] or "").strip() if len(r) > 10 else ""
                d["edge_publish"] = 1 if len(r) > 11 and r[11] else 0
                result.append(d)
            return result
        except Exception as e:
            logger.error(f"查询采集任务队列失败: {e}")
            return []


def get_collect_task_queue_all_ro(db, allowed_collector_usernames: list = None) -> list:
    """只读获取全部采集任务。allowed_collector_usernames 同 get_collect_task_queue_all。"""
    if not getattr(db, "use_mysql", False):
        return get_collect_task_queue_all(db, allowed_collector_usernames=allowed_collector_usernames)
    lock_ro = getattr(db, "_lock_ro", None)
    conn_getter = getattr(db, "get_connection_ro", None)
    if not lock_ro or not conn_getter:
        return get_collect_task_queue_all(db, allowed_collector_usernames=allowed_collector_usernames)
    where = []
    params = []
    if allowed_collector_usernames is not None:
        if len(allowed_collector_usernames) == 0:
            where.append("1 = 0")
        else:
            ph = ",".join("?" * len(allowed_collector_usernames))
            where.append(f"(COALESCE(collector_username, '') IN ({ph}))")
            params.extend([(u or "").strip()[:128] for u in allowed_collector_usernames])
    where_sql = " WHERE " + " AND ".join(where) if where else ""
    with lock_ro:
        try:
            conn = conn_getter()
            cursor = conn.cursor()
            try:
                db._execute_sql(cursor, '''
                    SELECT id, keyword, max_pages, pause_sec, pause_sec_max, pause_every_items, status, sort_order, created_at, filter_condition, COALESCE(collector_username, ''), COALESCE(edge_publish, 0)
                    FROM collect_task_queue''' + where_sql + ''' ORDER BY sort_order ASC, id ASC
                ''', tuple(params) if params else ())
            except Exception:
                db._execute_sql(cursor, '''
                    SELECT id, keyword, max_pages, pause_sec, pause_sec_max, pause_every_items, status, sort_order, created_at, filter_condition, COALESCE(collector_username, '')
                    FROM collect_task_queue''' + where_sql + ''' ORDER BY sort_order ASC, id ASC
                ''', tuple(params) if params else ())
            rows = cursor.fetchall()
            result = []
            for r in rows:
                d = {"id": r[0], "keyword": r[1], "max_pages": r[2], "pause_sec": r[3], "status": r[6], "sort_order": r[7], "created_at": r[8]}
                d["pause_sec_max"] = r[4] if len(r) > 4 and r[4] is not None else d["pause_sec"]
                d["pause_every_items"] = r[5] if len(r) > 5 and r[5] is not None else 30
                d["filter_condition"] = r[9] if len(r) > 9 and r[9] else ""
                d["collector_username"] = (r[10] or "").strip() if len(r) > 10 else ""
                d["edge_publish"] = 1 if len(r) > 11 and r[11] else 0
                result.append(d)
            return result
        except Exception as e:
            logger.error(f"查询采集任务队列失败(ro): {e}")
            return []

def get_next_pending_collect_task(db, allowed_collector_usernames: list = None):
    """取出一条待执行任务（status=pending），并置为 running。allowed_collector_usernames 同 get_collect_task_queue_all，用于只执行当前用户有权的任务。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            where = ["status = 'pending'"]
            params = []
            if allowed_collector_usernames is not None:
                if len(allowed_collector_usernames) == 0:
                    where.append("1 = 0")
                else:
                    ph = ",".join("?" * len(allowed_collector_usernames))
                    where.append(f"(COALESCE(collector_username, '') IN ({ph}))")
                    params.extend([(u or "").strip()[:128] for u in allowed_collector_usernames])
            where_sql = " AND ".join(where)
            db._execute_sql(cursor, '''
                SELECT id, keyword, max_pages, pause_sec, pause_sec_max, pause_every_items FROM collect_task_queue
                WHERE ''' + where_sql + ''' ORDER BY sort_order ASC, id ASC LIMIT 1
            ''', tuple(params) if params else ())
            row = cursor.fetchone()
            if not row:
                return None
            task_id, keyword, max_pages = row[0], row[1], row[2]
            pause_sec = row[3]
            pause_sec_max = row[4] if len(row) > 4 and row[4] is not None else pause_sec
            pause_every_items = row[5] if len(row) > 5 and row[5] is not None else 30
            db._execute_sql(cursor, "UPDATE collect_task_queue SET status = 'running' WHERE id = ?", (task_id,))
            conn.commit()
            return {"id": task_id, "keyword": keyword, "max_pages": max_pages, "pause_sec": pause_sec, "pause_sec_max": pause_sec_max, "pause_every_items": pause_every_items}
        except Exception as e:
            logger.error(f"取出一条采集任务失败: {e}")
            return None

def update_collect_task_status(db, task_id: int, status: str):
    """更新任务状态：done / failed。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "UPDATE collect_task_queue SET status = ? WHERE id = ?", (status, task_id))
            conn.commit()
        except Exception as e:
            logger.error(f"更新采集任务状态失败: {e}")


def update_collect_task_set_edge_publish(db, task_id: int, edge_publish: int = 1):
    """将任务标记为边采边发任务（edge_publish=1），用于队列列表显示「发布状态」。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "UPDATE collect_task_queue SET edge_publish = ? WHERE id = ?", (edge_publish, task_id))
            conn.commit()
        except Exception as e:
            # 表可能尚无 edge_publish 列（未迁移），忽略
            logger.debug("更新 edge_publish 失败（可能无该列）: %s", e)

def delete_collect_task(db, task_id: int, allowed_collector_usernames: list = None) -> bool:
    """删除一条采集任务。allowed_collector_usernames 非空时仅允许删除该列表内创建人的任务，否则不删。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            if allowed_collector_usernames is not None:
                db._execute_sql(cursor, "SELECT COALESCE(collector_username, '') FROM collect_task_queue WHERE id = ?", (task_id,))
                row = cursor.fetchone()
                if not row:
                    return False
                creator = (row[0] or "").strip()
                if creator not in [(u or "").strip() for u in allowed_collector_usernames]:
                    return False
            db._execute_sql(cursor, "DELETE FROM collect_task_queue WHERE id = ?", (task_id,))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            logger.error(f"删除采集任务失败: {e}")
            return False

def delete_all_collect_tasks(db, allowed_collector_usernames: list = None) -> int:
    """清空采集任务队列，返回删除条数。allowed_collector_usernames 为 None 时清全部（超管），否则仅删该列表内创建人的任务。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            if allowed_collector_usernames is None:
                db._execute_sql(cursor, "DELETE FROM collect_task_queue")
            elif len(allowed_collector_usernames) == 0:
                pass
            else:
                ph = ",".join("?" * len(allowed_collector_usernames))
                db._execute_sql(cursor, "DELETE FROM collect_task_queue WHERE (COALESCE(collector_username, '') IN (" + ph + "))", tuple((u or "").strip()[:128] for u in allowed_collector_usernames))
            deleted = cursor.rowcount
            conn.commit()
            # 提交后使只读连接失效，避免同进程内用旧连接读到未提交前的快照
            if getattr(db, "invalidate_connection_ro", None):
                db.invalidate_connection_ro()
            # 校验：若表中仍有记录说明未真正持久化（如事务被回滚等）
            db._execute_sql(cursor, "SELECT COUNT(*) FROM collect_task_queue")
            remaining = (cursor.fetchone() or (0,))[0]
            if remaining > 0:
                logger.warning("清空采集任务队列后表中仍有 %s 条记录，可能未正确持久化", remaining)
            return deleted
        except Exception as e:
            logger.error(f"清空采集任务队列失败: {e}")
            return 0


# -------------------- 1688 采集任务队列 collect_1688_tasks --------------------
def insert_collect_1688_task(db, task: dict) -> int:
    """添加一条 1688 采集任务。task 含 keyword, search_url(可选), collector_username, max_pages, pause_every, pause, status, edge_publish, filter_condition, created_at。返回自增 id。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                INSERT INTO collect_1688_tasks (keyword, search_url, collector_username, max_pages, pause_every, pause, status, edge_publish, filter_condition, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                (task.get("keyword") or "").strip()[:255],
                (task.get("search_url") or "").strip() or None,
                (task.get("collector_username") or "").strip()[:128],
                max(1, min(100, int(task.get("max_pages") or 1))),
                (task.get("pause_every") or "30").strip()[:32],
                (task.get("pause") or "30-40").strip()[:32],
                (task.get("status") or "pending").strip()[:32],
                (task.get("edge_publish") or "").strip()[:255],
                (task.get("filter_condition") or "")[:4096],
                (task.get("created_at") or "").strip()[:32],
            ))
            conn.commit()
            return cursor.lastrowid
        except Exception as e:
            _invalidate_main_conn_on_error(db, e)
            logger.error(f"添加 1688 采集任务失败: {e}")
            raise


def get_collect_1688_tasks(db) -> list:
    """获取全部 1688 采集任务，按 id 升序。返回与 UI task 一致的 dict 列表（含 id, collector_username 等，用于列表显示采集人）。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                SELECT id, keyword, search_url, COALESCE(collector_username, ''), max_pages, pause_every, pause, status, COALESCE(edge_publish, ''), filter_condition, created_at
                FROM collect_1688_tasks ORDER BY id DESC
            ''')
            rows = cursor.fetchall()
            result = []
            for r in rows:
                result.append({
                    "id": r[0],
                    "keyword": r[1] or "",
                    "search_url": (r[2] or "").strip() or None,
                    "collector_username": (r[3] or "").strip(),
                    "max_pages": r[4] if r[4] is not None else 1,
                    "pause_every": r[5] or "30",
                    "pause": r[6] or "30-40",
                    "status": r[7] or "pending",
                    "edge_publish": (r[8] or "").strip(),
                    "filter_condition": (r[9] or "").strip(),
                    "created_at": (r[10] or "").strip(),
                })
            return result
        except Exception as e:
            logger.error(f"查询 1688 采集任务队列失败: {e}")
            return []


def update_collect_1688_task_status(db, task_id: int, status: str):
    """更新 1688 任务状态：done / failed / running。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "UPDATE collect_1688_tasks SET status = ? WHERE id = ?", (status.strip()[:32], task_id))
            conn.commit()
        except Exception as e:
            logger.error(f"更新 1688 采集任务状态失败: {e}")


def delete_all_collect_1688_tasks(db) -> int:
    """清空 1688 采集任务队列，返回删除条数。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "DELETE FROM collect_1688_tasks")
            deleted = cursor.rowcount
            conn.commit()
            if getattr(db, "invalidate_connection_ro", None):
                db.invalidate_connection_ro()
            return deleted
        except Exception as e:
            logger.error(f"清空 1688 采集任务队列失败: {e}")
            return 0


def _norm_my_item_id(v) -> str:
    """统一 my_item_id 键：字符串并去首尾空白，避免 API/DB 类型或空白导致查不到。"""
    if v is None:
        return ""
    return str(v).strip()


def _canonical_my_item_id(v) -> str:
    """本店商品ID 规范形式：纯数字时去掉前导零，使发布接口与在售接口返回值能对上。"""
    s = _norm_my_item_id(v)
    if not s:
        return ""
    if s.isdigit():
        return str(int(s))
    return s


def canonical_my_item_id(v) -> str:
    """对外：本店商品ID 规范形式，供写库与查表统一使用。"""
    return _canonical_my_item_id(v)


def get_source_info_by_my_item_ids(db, my_item_ids: list, my_shop_id: str = None) -> dict:
    """根据本店商品 ID 列表，查 id、source_item_id、source_shop_id 等。
    先查 item1688（1688 采集单独表），再查 collected_items / publish_record，使 1688 发布的商品来源正确显示为 1688。
    内部用规范形式（数字去前导零）查表，使发布接口与在售接口的 id 能对上。
    返回 dict: {my_item_id: {"id", "source_item_id", "source_shop_id", "created_at", "relay_chat", "keyword_category", "collector_username", "platform"}}
    platform: "xianyu" 或 "1688"
    """
    if not my_item_ids:
        return {}
    canonical_list = [_canonical_my_item_id(x) for x in my_item_ids if _canonical_my_item_id(x)]
    if not canonical_list:
        return {}
    query_ci_ids = set(canonical_list)
    for c in canonical_list:
        if c.isdigit() and len(c) <= 13:
            query_ci_ids.add(c.zfill(13))
    ci_list = list(query_ci_ids)
    out = {}
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            # 1) 先查 item1688，1688 采集发布用单独表，优先识别为 1688
            query_1688_ids = set(canonical_list)
            for c in canonical_list:
                if c.isdigit() and len(c) <= 13:
                    query_1688_ids.add(c.zfill(13))
            ids_1688_list = list(query_1688_ids)
            ph_1688 = ",".join("?" * len(ids_1688_list))
            db._execute_sql(cursor, f'''
                SELECT id, my_item_id, offer_id, vendor_id, created_at, collector_username, COALESCE(keyword, '')
                FROM item1688
                WHERE my_item_id IN ({ph_1688}) AND is_deleted = 0
            ''', tuple(ids_1688_list))
            for r in cursor.fetchall():
                if r[1]:
                    key = _canonical_my_item_id(r[1])
                    if key:
                        out[key] = {"id": r[0], "source_item_id": str(r[2] or ""), "source_shop_id": str(r[3] or ""),
                                    "created_at": str(r[4] or ""), "relay_chat": 0,
                                    "keyword_category": str(r[6] or "").strip() if len(r) > 6 else "",
                                    "collector_username": str(r[5] or "").strip() if len(r) > 5 else "",
                                    "platform": "1688"}
            # 2) 再查 collected_items（闲鱼采集）
            placeholders = ",".join("?" * len(ci_list))
            db._execute_sql(cursor, f'''
                SELECT id, my_item_id, source_item_id, source_shop_id, created_at, relay_chat, COALESCE(keyword_category, ''), COALESCE(collector_username, '')
                FROM collected_items
                WHERE my_item_id IN ({placeholders}) AND is_deleted = 0
            ''', tuple(ci_list))
            for r in cursor.fetchall():
                if r[1]:
                    key = _canonical_my_item_id(r[1])
                    if key and key not in out:
                        out[key] = {"id": r[0], "source_item_id": str(r[2] or ""), "source_shop_id": str(r[3] or ""),
                                    "created_at": str(r[4] or ""), "relay_chat": 1 if (len(r) > 5 and r[5]) else 0,
                                    "keyword_category": str(r[6] or "") if len(r) > 6 else "",
                                    "collector_username": str(r[7] or "").strip() if len(r) > 7 else "",
                                    "platform": "xianyu"}
            # 3) 未命中的再经 publish_record 反查 collect_id。collect_id 可能指向 item1688 或 collected_items，需按表区分
            missing = [c for c in canonical_list if c not in out]
            if missing:
                query_pr_ids = set(missing)
                for c in missing:
                    if c.isdigit() and len(c) <= 13:
                        query_pr_ids.add(c.zfill(13))
                pr_list = list(query_pr_ids)
                ph2 = ",".join("?" * len(pr_list))
                if my_shop_id and str(my_shop_id).strip():
                    db._execute_sql(cursor, f'''
                        SELECT my_item_id, collect_id FROM publish_record WHERE my_shop_id = ? AND my_item_id IN ({ph2})
                    ''', (str(my_shop_id).strip(), *tuple(pr_list)))
                else:
                    db._execute_sql(cursor, f'''
                        SELECT my_item_id, collect_id FROM publish_record WHERE my_item_id IN ({ph2})
                    ''', tuple(pr_list))
                pr_rows = cursor.fetchall()
                if pr_rows:
                    collect_ids = list({r[1] for r in pr_rows if r[1] is not None})
                    id_to_mid = {r[1]: _canonical_my_item_id(r[0]) for r in pr_rows if r[0] is not None and r[1] is not None}
                    # 3a) 先看 collect_id 里哪些是 item1688 的主键（1688 发布可能把 item1688.id 写入 publish_record）
                    ph_ci = ",".join("?" * len(collect_ids))
                    db._execute_sql(cursor, f'''
                        SELECT id, my_item_id, offer_id, vendor_id, created_at, collector_username, COALESCE(keyword, '')
                        FROM item1688 WHERE id IN ({ph_ci}) AND is_deleted = 0
                    ''', tuple(collect_ids))
                    rows_1688 = cursor.fetchall()
                    ids_from_1688 = set()
                    for r in rows_1688:
                        if r[0] is not None:
                            ids_from_1688.add(r[0])
                        key = _canonical_my_item_id(r[1]) if r[1] else (id_to_mid.get(r[0]) if r[0] is not None else None)
                        if key and key not in out:
                            out[key] = {"id": r[0], "source_item_id": str(r[2] or ""), "source_shop_id": str(r[3] or ""),
                                        "created_at": str(r[4] or ""), "relay_chat": 0,
                                        "keyword_category": str(r[6] or "").strip() if len(r) > 6 else "",
                                        "collector_username": str(r[5] or "").strip() if len(r) > 5 else "",
                                        "platform": "1688"}
                    ids_for_collected = [c for c in collect_ids if c not in ids_from_1688]
                    # 3b) 仅对非 item1688 的 collect_id 查 collected_items
                    if ids_for_collected:
                        ph3 = ",".join("?" * len(ids_for_collected))
                        db._execute_sql(cursor, f'''
                            SELECT id, source_item_id, source_shop_id, created_at, relay_chat, COALESCE(keyword_category, ''), COALESCE(collector_username, '')
                            FROM collected_items WHERE id IN ({ph3}) AND is_deleted = 0
                        ''', tuple(ids_for_collected))
                        for r in cursor.fetchall():
                            mid = id_to_mid.get(r[0])
                            if mid and mid not in out:
                                out[mid] = {"id": r[0], "source_item_id": str(r[1] or ""), "source_shop_id": str(r[2] or ""),
                                            "created_at": str(r[3] or ""), "relay_chat": 1 if (len(r) > 4 and r[4]) else 0,
                                            "keyword_category": str(r[5] or "") if len(r) > 5 else "",
                                            "collector_username": str(r[6] or "").strip() if len(r) > 6 else "",
                                            "platform": "xianyu"}
            return out
        except Exception as e:
            logger.error(f"根据 my_item_id 查询 source_item_id 失败: {e}")
            return {}


def get_item1688_id_set(db, id_list: list) -> set:
    """给定 id 列表，返回其中属于 item1688 表主键的 id 集合。用于根据「来自哪张表」判断来源与链接。"""
    if not id_list:
        return set()
    ids = []
    for x in id_list:
        if x is None or str(x).strip() == "":
            continue
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    if not ids:
        return set()
    ids = list(set(ids))
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            ph = ",".join("?" * len(ids))
            db._execute_sql(cursor, f"SELECT id FROM item1688 WHERE id IN ({ph}) AND is_deleted = 0", tuple(ids))
            return {r[0] for r in cursor.fetchall() if r[0] is not None}
        except Exception as e:
            logger.error(f"查询 item1688 id 集合失败: {e}")
            return set()


def get_relay_info_by_my_item_id(db, my_item_id: str) -> dict:
    """客户咨询时推送只会带本店商品 ID，用本店 id 反查上家信息。不存在推送上家 id 的情况。
    顺序：1) my_item_id + relay_chat=1  2) publish_record 反查 collect_id。查询用规范形式与写库一致。"""
    if not my_item_id:
        return {}
    key = _canonical_my_item_id_early(my_item_id)
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                SELECT my_item_id, source_shop_id, source_item_id, relay_chat, source_json, title
                FROM collected_items
                WHERE my_item_id = ? AND relay_chat = 1 AND is_deleted = 0
                LIMIT 1
            ''', (key,))
            row = cursor.fetchone()
            if not row or not (row[3] if len(row) > 3 else 0):
                db._execute_sql(cursor, "SELECT collect_id FROM publish_record WHERE my_item_id = ? LIMIT 1", (key,))
                pr = cursor.fetchone()
                if pr and pr[0]:
                    db._execute_sql(cursor, '''
                        SELECT my_item_id, source_shop_id, source_item_id, relay_chat, source_json, title
                        FROM collected_items WHERE id = ? AND relay_chat = 1 AND is_deleted = 0 LIMIT 1
                    ''', (pr[0],))
                    row = cursor.fetchone()
            if not row or not (row[3] if len(row) > 3 else 0):
                # 明确打出不转聊原因，便于排查
                db._execute_sql(cursor, "SELECT id, relay_chat FROM collected_items WHERE my_item_id = ? AND is_deleted = 0 LIMIT 1", (key,))
                diag = cursor.fetchone()
                if diag:
                    cid, rchat = diag[0], (diag[1] if len(diag) > 1 else 0)
                    logger.warning(
                        f"[闲鱼-转聊] 不转聊原因：采集 id={cid} 的 my_item_id={key} 存在，但 relay_chat={rchat}（未开启转聊）。"
                        " 请在「已发布」勾选该商品并点「设置转聊」"
                    )
                else:
                    db._execute_sql(cursor, "SELECT collect_id FROM publish_record WHERE my_item_id = ? LIMIT 1", (key,))
                    pr2 = cursor.fetchone()
                    if pr2 and pr2[0]:
                        db._execute_sql(cursor, "SELECT id, relay_chat FROM collected_items WHERE id = ? AND is_deleted = 0 LIMIT 1", (pr2[0],))
                        row2 = cursor.fetchone()
                        if row2:
                            logger.warning(
                                f"[闲鱼-转聊] 不转聊原因：publish_record 已关联本店 id={key} 到采集 id={row2[0]}，但该采集 relay_chat={row2[1] if len(row2) > 1 else 0}（未开启转聊）。"
                                " 请在「已发布」勾选该商品并点「设置转聊」"
                            )
                        else:
                            logger.warning(f"[闲鱼-转聊] 不转聊原因：publish_record 有 my_item_id={key} 指向 collect_id={pr2[0]}，但该采集已删除或不存在")
                    else:
                        logger.warning(
                            f"[闲鱼-转聊] 不转聊原因：未找到本店商品 id={key} 的采集或发布记录（collected_items 无 my_item_id={key}，publish_record 也无）。"
                            " 请确认该商品是从「待发布」发布或已在「已发布」里关联采集后设置转聊"
                        )
                return {}
            row_my_item_id = str(row[0] or "").strip() if row[0] else ""
            source_shop_id = str(row[1] or "")
            source_item_id = str(row[2] or "")
            seller_nick = ""
            source_title = ""
            try:
                sj = row[4]
                if sj and isinstance(sj, str):
                    import json
                    obj = json.loads(sj)
                    seller_nick = str((obj.get("seller_nick") or obj.get("sellerNick") or "") or "").strip()
                    source_title = str((obj.get("title") or "") or "").strip()[:15]
            except Exception:
                pass
            display_name = seller_nick if seller_nick else source_shop_id
            title = str(row[5] or "")[:15] if len(row) > 5 and row[5] else ""
            return {
                "my_item_id": row_my_item_id,
                "source_shop_id": source_shop_id,
                "source_item_id": source_item_id,
                "relay_chat": 1,
                "seller_nick": seller_nick,
                "display_name": display_name,
                "title_truncated": title,
                "source_title_truncated": source_title,
            }
        except Exception as e:
            logger.error(f"get_relay_info_by_my_item_id 失败: {e}")
            return {}

def get_item_title_by_item_id(db, item_id: str, max_len: int = 15) -> str:
    """根据商品 ID 获取我们自己的商品标题，不限转聊。优先 collected_items，其次 item_info。"""
    if not item_id:
        return ""
    key = str(item_id).strip()
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "SELECT title FROM collected_items WHERE my_item_id = ? AND is_deleted = 0 LIMIT 1", (key,))
            row = cursor.fetchone()
            if row and row[0]:
                return (str(row[0]) or "")[:max_len]
            db._execute_sql(cursor, "SELECT collect_id FROM publish_record WHERE my_item_id = ? LIMIT 1", (key,))
            pr = cursor.fetchone()
            if pr and pr[0]:
                db._execute_sql(cursor, "SELECT title FROM collected_items WHERE id = ? AND is_deleted = 0 LIMIT 1", (pr[0],))
                row = cursor.fetchone()
                if row and row[0]:
                    return (str(row[0]) or "")[:max_len]
            db._execute_sql(cursor, "SELECT item_title FROM item_info WHERE item_id = ? LIMIT 1", (key,))
            row = cursor.fetchone()
            if row and row[0]:
                return (str(row[0]) or "")[:max_len]
        except Exception as e:
            logger.debug(f"get_item_title_by_item_id 失败: {e}")
    return ""

def get_title_and_relay_by_item_id(db, item_id: str, max_len: int = 20) -> dict:
    """用卡片中的商品 id 统一查库：先查 item1688（1688 发布），再查 collected_items「我们自己的商品 id」「上家商品 id」。
    任一命中则返回同一结构，供前端显示标题与上家链接。返回 dict 含 title_truncated、source_shop_id、source_item_id、display_name、platform。"""
    if not item_id:
        return {}
    key = _canonical_my_item_id(str(item_id).strip())
    if not key:
        return {}
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            # 第一步：按 my_item_id 查 item1688（1688 采集发布）
            for q in (key, key.zfill(13) if key.isdigit() and len(key) <= 13 else None):
                if not q:
                    continue
                db._execute_sql(cursor, '''
                    SELECT id, my_item_id, offer_id, vendor_id, title
                    FROM item1688 WHERE my_item_id = ? AND is_deleted = 0 LIMIT 1
                ''', (q,))
                row = cursor.fetchone()
                if row:
                    title = (row[4] or "")[:max_len] if len(row) > 4 and row[4] else ""
                    return {
                        "title_truncated": title,
                        "source_title_truncated": title,
                        "source_shop_id": str(row[3] or ""),
                        "source_item_id": str(row[2] or ""),
                        "display_name": "1688",
                        "relay_chat": 0,
                        "collected_item_id": row[0],
                        "my_item_id": key,
                        "platform": "1688",
                    }
            # 第二步：按我们自己的商品 id 查 collected_items
            db._execute_sql(cursor, '''
                SELECT id, source_shop_id, source_item_id, relay_chat, source_json, title
                FROM collected_items
                WHERE my_item_id = ? AND is_deleted = 0 LIMIT 1
            ''', (key,))
            row = cursor.fetchone()
            if row:
                row_id = row[0]
                source_shop_id = str(row[1] or "")
                source_item_id = str(row[2] or "")
                relay_chat = row[3]
                seller_nick = ""
                source_title = ""
                try:
                    if row[4] and isinstance(row[4], str):
                        obj = json.loads(row[4])
                        seller_nick = str((obj.get("seller_nick") or obj.get("sellerNick") or "") or "").strip()
                        source_title = str((obj.get("title") or "") or "").strip()[:max_len]
                except Exception:
                    pass
                # 有昵称才填 display_name，无昵称留空由前端显示 uid
                display_name = (seller_nick or "").strip() if relay_chat else ""
                title = str(row[5] or "")[:max_len] if row[5] else ""
                return {
                    "title_truncated": title,
                    "source_title_truncated": source_title,
                    "source_shop_id": source_shop_id,
                    "source_item_id": source_item_id,
                    "display_name": display_name,
                    "relay_chat": 1 if relay_chat else 0,
                    "collected_item_id": row_id,
                    "my_item_id": key,
                    "platform": "xianyu",
                }
            # 第三步：按上家商品 id 查 collected_items
            db._execute_sql(cursor, '''
                SELECT id, source_shop_id, source_item_id, relay_chat, source_json, title, my_item_id
                FROM collected_items
                WHERE source_item_id = ? AND is_deleted = 0 LIMIT 1
            ''', (key,))
            row = cursor.fetchone()
            if row:
                row_id = row[0]
                source_shop_id = str(row[1] or "")
                source_item_id = str(row[2] or "")
                relay_chat = row[3]
                row_my_item_id = (row[6] or "").strip() if len(row) > 6 else ""
                title = ""
                seller_nick = ""
                try:
                    if row[4] and isinstance(row[4], str):
                        obj = json.loads(row[4])
                        title = str((obj.get("title") or "") or "").strip()[:max_len]
                        seller_nick = str((obj.get("seller_nick") or obj.get("sellerNick") or "") or "").strip()
                except Exception:
                    pass
                # 没有上家标题时用本店对应标题显示（上家 id 与我们的商品 id 对应同一条采集记录）
                if not title and row[5]:
                    title = str(row[5] or "")[:max_len]
                # 卡片用上家 id 能查到且显示转聊开启，但转聊只按本店 id 查：若该行 my_item_id 为空，用 publish_record 回写，保证「设置转聊/已发布」未回写时也能转聊
                if not row_my_item_id and row_id:
                    db._execute_sql(cursor, "SELECT my_item_id FROM publish_record WHERE collect_id = ? LIMIT 1", (row_id,))
                    pr = cursor.fetchone()
                    if pr and (pr[0] or "").strip():
                        row_my_item_id = str(pr[0] or "").strip()
                        db._execute_sql(cursor, "UPDATE collected_items SET my_item_id = ?, updated_at = datetime('now') WHERE id = ?", (row_my_item_id, row_id))
                        conn.commit()
                        logger.info("[闲鱼-转聊] 卡片按上家id查到时补写 my_item_id=%s（采集 id=%s），保证本店消息能命中转聊", row_my_item_id, row_id)
                # 有昵称才填 display_name，无昵称留空由前端显示 uid
                display_name = (seller_nick or "").strip()
                return {
                    "title_truncated": title,
                    "source_title_truncated": title,
                    "source_shop_id": source_shop_id,
                    "source_item_id": source_item_id,
                    "display_name": display_name,
                    "relay_chat": 1 if relay_chat else 0,
                    "collected_item_id": row_id,
                    "my_item_id": row_my_item_id or "",
                    "platform": "xianyu",
                }
        except Exception as e:
            logger.error(f"get_title_and_relay_by_item_id 失败: {e}")
    return {}


def get_titles_and_relay_by_item_ids(db, item_ids: List[str], max_len: int = 20, my_shop_id: str = None) -> Dict[str, dict]:
    """批量版 get_title_and_relay_by_item_id，用于 listUserMessages 等多条会话时一次查库、减少 N 次查询。返回 item_id -> 同单条结构。含 platform（xianyu/1688），1688 时 source_item_id 为 offer_id。
    与已发列表一致：对未命中的本店商品ID 使用 get_source_info_by_my_item_ids(db, remaining, my_shop_id) 反查，便于 publish_record 按店铺过滤。"""
    if not item_ids:
        return {}
    keys = list(dict.fromkeys(str(i).strip() for i in item_ids if (i or "").strip() and not str(i).strip().startswith("auto_")))
    if not keys:
        return {}
    query_keys = set()
    for c in keys:
        k = _canonical_my_item_id(c)
        if k:
            query_keys.add(k)
        if k and k.isdigit() and len(k) <= 13:
            query_keys.add(k.zfill(13))
    ci_list = list(query_keys)
    out = {}
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            # 1) 先查 item1688（1688 采集发布），使聊天页能显示上家商品 id 并打开 1688 链接
            if ci_list:
                ph_1688 = ",".join("?" * len(ci_list))
                db._execute_sql(cursor, f'''
                    SELECT id, my_item_id, offer_id, vendor_id, title
                    FROM item1688
                    WHERE my_item_id IN ({ph_1688}) AND is_deleted = 0
                ''', tuple(ci_list))
                for row in cursor.fetchall() or []:
                    if row[1]:
                        key = _canonical_my_item_id(row[1])
                        if key:
                            title = (row[4] or "")[:max_len] if len(row) > 4 and row[4] else ""
                            out[key] = {
                                "title_truncated": title,
                                "source_title_truncated": title,
                                "source_shop_id": str(row[3] or ""),
                                "source_item_id": str(row[2] or ""),
                                "display_name": "1688",
                                "relay_chat": 0,
                                "collected_item_id": row[0],
                                "my_item_id": key,
                                "platform": "1688",
                            }
            # 2) 再按 my_item_id 批量查 collected_items（闲鱼采集）
            remaining = [k for k in keys if _canonical_my_item_id(k) not in out]
            if not remaining:
                return out
            placeholders = ",".join("?" * len(remaining))
            db._execute_sql(cursor, '''
                SELECT id, source_shop_id, source_item_id, relay_chat, source_json, title, my_item_id
                FROM collected_items
                WHERE my_item_id IN (''' + placeholders + ''') AND is_deleted = 0
            ''', remaining)
            for row in cursor.fetchall() or []:
                my_id = (row[6] or "").strip() if len(row) > 6 else ""
                if not my_id:
                    continue
                row_id, source_shop_id, source_item_id = row[0], str(row[1] or ""), str(row[2] or "")
                relay_chat = row[3]
                seller_nick, source_title, title = "", "", str(row[5] or "")[:max_len] if row[5] else ""
                try:
                    if row[4] and isinstance(row[4], str):
                        obj = json.loads(row[4])
                        seller_nick = str((obj.get("seller_nick") or obj.get("sellerNick") or "") or "").strip()
                        source_title = str((obj.get("title") or "") or "").strip()[:max_len]
                except Exception:
                    pass
                display_name = (seller_nick or "").strip() if relay_chat else ""
                out[my_id] = {
                    "title_truncated": title,
                    "source_title_truncated": source_title,
                    "source_shop_id": source_shop_id,
                    "source_item_id": source_item_id,
                    "display_name": display_name,
                    "relay_chat": 1 if relay_chat else 0,
                    "collected_item_id": row_id,
                    "my_item_id": my_id,
                    "platform": "xianyu",
                }
            remaining = [k for k in keys if _canonical_my_item_id(k) not in out]
            if not remaining:
                return out
            placeholders2 = ",".join("?" * len(remaining))
            db._execute_sql(cursor, '''
                SELECT id, source_shop_id, source_item_id, relay_chat, source_json, title, my_item_id
                FROM collected_items
                WHERE source_item_id IN (''' + placeholders2 + ''') AND is_deleted = 0
            ''', remaining)
            for row in cursor.fetchall() or []:
                src_id = str(row[2] or "").strip()
                if not src_id or src_id in out:
                    continue
                row_id = row[0]
                source_shop_id, source_item_id = str(row[1] or ""), str(row[2] or "")
                relay_chat = row[3]
                row_my_item_id = (row[6] or "").strip() if len(row) > 6 else ""
                title, seller_nick = "", ""
                try:
                    if row[4] and isinstance(row[4], str):
                        obj = json.loads(row[4])
                        title = str((obj.get("title") or "") or "").strip()[:max_len]
                        seller_nick = str((obj.get("seller_nick") or obj.get("sellerNick") or "") or "").strip()
                except Exception:
                    pass
                if not title and row[5]:
                    title = str(row[5] or "")[:max_len]
                if not row_my_item_id and row_id:
                    db._execute_sql(cursor, "SELECT my_item_id FROM publish_record WHERE collect_id = ? LIMIT 1", (row_id,))
                    pr = cursor.fetchone()
                    if pr and (pr[0] or "").strip():
                        row_my_item_id = str(pr[0] or "").strip()
                        db._execute_sql(cursor, "UPDATE collected_items SET my_item_id = ?, updated_at = datetime('now') WHERE id = ?", (row_my_item_id, row_id))
                        conn.commit()
                display_name = (seller_nick or "").strip()
                out[src_id] = {
                    "title_truncated": title,
                    "source_title_truncated": title,
                    "source_shop_id": source_shop_id,
                    "source_item_id": source_item_id,
                    "display_name": display_name,
                    "relay_chat": 1 if relay_chat else 0,
                    "collected_item_id": row_id,
                    "my_item_id": row_my_item_id or "",
                    "platform": "xianyu",
                }
            # 4) 与已发列表一致：用 get_source_info_by_my_item_ids 反查（含 publish_record + collected_items/item1688），再补 title/display_name
            remaining = [k for k in keys if _canonical_my_item_id(k) not in out]
            if not remaining:
                return out
            source_map = get_source_info_by_my_item_ids(db, remaining, my_shop_id=(my_shop_id or "").strip() or None)
            if not source_map:
                return out
            # 按来源表批量取 title / source_json，再写入 out
            ids_xianyu = [info["id"] for info in source_map.values() if info.get("platform") == "xianyu"]
            ids_1688 = [info["id"] for info in source_map.values() if info.get("platform") == "1688"]
            title_by_id = {}
            seller_nick_by_id = {}
            if ids_xianyu:
                ph_ci = ",".join("?" * len(ids_xianyu))
                db._execute_sql(cursor, '''
                    SELECT id, title, source_json FROM collected_items WHERE id IN (''' + ph_ci + ''') AND is_deleted = 0
                ''', tuple(ids_xianyu))
                for row in cursor.fetchall() or []:
                    row_id, title, src_json = row[0], str(row[1] or "")[:max_len] if row[1] else "", row[2]
                    title_by_id[row_id] = title
                    sn = ""
                    try:
                        if src_json and isinstance(src_json, str):
                            obj = json.loads(src_json)
                            sn = str((obj.get("seller_nick") or obj.get("sellerNick") or "") or "").strip()
                    except Exception:
                        pass
                    seller_nick_by_id[row_id] = sn
            if ids_1688:
                ph_1688 = ",".join("?" * len(ids_1688))
                db._execute_sql(cursor, '''
                    SELECT id, COALESCE(title, '') FROM item1688 WHERE id IN (''' + ph_1688 + ''') AND is_deleted = 0
                ''', tuple(ids_1688))
                for row in cursor.fetchall() or []:
                    title_by_id[row[0]] = str(row[1] or "")[:max_len]
            for mid, info in source_map.items():
                cid = info.get("id")
                title = title_by_id.get(cid, "")
                relay_chat = 1 if info.get("relay_chat") else 0
                display_name = (seller_nick_by_id.get(cid) or "").strip() if relay_chat else (str(info.get("collector_username") or "").strip())
                if info.get("platform") == "1688" and not display_name:
                    display_name = "1688"
                out[mid] = {
                    "title_truncated": title,
                    "source_title_truncated": title,
                    "source_shop_id": str(info.get("source_shop_id") or ""),
                    "source_item_id": str(info.get("source_item_id") or ""),
                    "display_name": display_name,
                    "relay_chat": relay_chat,
                    "collected_item_id": cid,
                    "my_item_id": mid,
                    "platform": info.get("platform") or "xianyu",
                }
        except Exception as e:
            logger.error(f"get_titles_and_relay_by_item_ids 失败: {e}")
    return out


def get_my_item_id_by_source(db, source_shop_id: str, source_item_id: str) -> str:
    """根据上家店铺ID和商品ID反查我们的商品ID。用于上家回复时定位转发目标。多条时取第一条。"""
    if not source_shop_id or not source_item_id:
        return ""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                SELECT my_item_id FROM collected_items
                WHERE source_shop_id = ? AND source_item_id = ? AND relay_chat = 1 AND is_deleted = 0
                LIMIT 1
            ''', (str(source_shop_id).strip(), str(source_item_id).strip()))
            row = cursor.fetchone()
            return str(row[0] or "") if row and row[0] else ""
        except Exception as e:
            logger.error(f"反查 my_item_id 失败: {e}")
            return ""

def _ensure_my_shop_last_sync_table(db, cursor) -> None:
    """确保 my_shop_last_sync 表存在（存最后一次同步的 item_id 列表，显示以该次为准）。"""
    use_mysql = getattr(db, "use_mysql", False)
    if use_mysql:
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS my_shop_last_sync (
                my_shop_id VARCHAR(255) NOT NULL PRIMARY KEY,
                item_ids_json MEDIUMTEXT,
                synced_at DATETIME DEFAULT CURRENT_TIMESTAMP
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        ''')
    else:
        db._execute_sql(cursor, '''
            CREATE TABLE IF NOT EXISTS my_shop_last_sync (
                my_shop_id TEXT NOT NULL PRIMARY KEY,
                item_ids_json TEXT,
                synced_at TEXT
            )
        ''')


def save_last_sync_item_ids(db, my_shop_id: str, item_ids: list) -> None:
    """记录该店铺最后一次同步的 item_id 列表，显示已发时仅显示该列表内的商品。"""
    if not my_shop_id:
        return
    sid = str(my_shop_id).strip()
    js = json.dumps(item_ids or [], ensure_ascii=False)
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            _ensure_my_shop_last_sync_table(db, cursor)
            use_mysql = getattr(db, "use_mysql", False)
            if use_mysql:
                db._execute_sql(cursor, '''
                    INSERT INTO my_shop_last_sync (my_shop_id, item_ids_json, synced_at)
                    VALUES (?, ?, NOW())
                    ON DUPLICATE KEY UPDATE item_ids_json = VALUES(item_ids_json), synced_at = NOW()
                ''', (sid, js))
            else:
                db._execute_sql(cursor, '''
                    INSERT OR REPLACE INTO my_shop_last_sync (my_shop_id, item_ids_json, synced_at)
                    VALUES (?, ?, datetime('now'))
                ''', (sid, js))
            conn.commit()
        except Exception as e:
            logger.error(f"保存最后同步列表失败: {e}")


def get_last_sync_item_ids(db, my_shop_id: str) -> tuple:
    """取该店铺最后一次同步的 item_id 列表。返回 (ids_list, has_record)：无记录时 ([], False)，有记录时 (列表, True)。"""
    if not my_shop_id:
        return ([], False)
    sid = str(my_shop_id).strip()
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            try:
                db._execute_sql(cursor, "SELECT item_ids_json FROM my_shop_last_sync WHERE my_shop_id = ?", (sid,))
                row = cursor.fetchone()
            except Exception:
                _ensure_my_shop_last_sync_table(db, cursor)
                conn.commit()
                return ([], False)
            if not row:
                return ([], False)
            raw = row[0]
            ids = json.loads(raw) if isinstance(raw, str) else (raw or [])
            if not isinstance(ids, list):
                ids = []
            return (ids, True)
        except Exception as e:
            logger.debug(f"读取最后同步列表失败: {e}")
            return ([], False)


def save_my_shop_items_from_api(db, my_shop_id: str, items: list, full_replace: bool = True) -> None:
    """同步：对本次接口返回的项做写入/更新。full_replace=True 时先删除该店铺下不在本次结果中的记录（同步回来多少就显示多少，不同步的从库中移除）；full_replace=False 时仅合并不删（如分页截断）。"""
    if not my_shop_id:
        return
    sid = str(my_shop_id).strip()
    synced_ids = []
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            use_mysql = getattr(db, "use_mysql", False)
            for it in (items or []):
                item_id = _canonical_my_item_id_early(str(it.get("itemId") or "").strip())
                if not item_id:
                    continue
                synced_ids.append(item_id)
                title = str(it.get("title") or "")[:500]
                price = str(it.get("price") or "")[:64]
                if use_mysql:
                    db._execute_sql(cursor, '''
                        INSERT INTO my_shop_items (my_shop_id, item_id, title, price, updated_at)
                        VALUES (?, ?, ?, ?, NOW())
                        ON DUPLICATE KEY UPDATE title = VALUES(title), price = VALUES(price), updated_at = NOW()
                    ''', (sid, item_id, title, price))
                else:
                    db._execute_sql(cursor, '''
                        INSERT OR REPLACE INTO my_shop_items (my_shop_id, item_id, title, price, updated_at)
                        VALUES (?, ?, ?, ?, datetime('now'))
                    ''', (sid, item_id, title, price))
            # full_replace=True：删除该店铺下不在本次同步结果中的记录，使已发列表与同步结果一致
            if full_replace:
                if not synced_ids:
                    db._execute_sql(cursor, "DELETE FROM my_shop_items WHERE my_shop_id = ?", (sid,))
                else:
                    placeholders = ",".join("?" * len(synced_ids))
                    db._execute_sql(cursor, f"DELETE FROM my_shop_items WHERE my_shop_id = ? AND item_id NOT IN ({placeholders})", (sid, *synced_ids))
            _ensure_my_shop_last_sync_table(db, cursor)
            js = json.dumps(synced_ids, ensure_ascii=False)
            if use_mysql:
                db._execute_sql(cursor, '''
                    INSERT INTO my_shop_last_sync (my_shop_id, item_ids_json, synced_at)
                    VALUES (?, ?, NOW())
                    ON DUPLICATE KEY UPDATE item_ids_json = VALUES(item_ids_json), synced_at = NOW()
                ''', (sid, js))
            else:
                db._execute_sql(cursor, '''
                    INSERT OR REPLACE INTO my_shop_last_sync (my_shop_id, item_ids_json, synced_at)
                    VALUES (?, ?, datetime('now'))
                ''', (sid, js))
            conn.commit()
            try:
                from .db_count_stats import set_count_stat, KEY_MY_SHOP_ITEMS
                db._execute_sql(cursor, "SELECT COUNT(*) FROM my_shop_items WHERE my_shop_id = ?", (sid,))
                row = cursor.fetchone()
                total = int(row[0] or 0) if row else 0
                set_count_stat(db, KEY_MY_SHOP_ITEMS, total, sid)
            except Exception:
                pass
        except Exception as e:
            logger.error(f"保存本店在售商品失败: {e}")
            raise

def insert_one_my_shop_item(db, my_shop_id: str, item_id: str, title: str, price: str) -> None:
    """发布成功后直接插入一条本店商品，使已发布列表无需拉取 api 即可显示新商品。UNIQUE(my_shop_id, item_id) 冲突时更新。"""
    if not my_shop_id or not item_id:
        return
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            if getattr(db, "use_mysql", False):
                db._execute_sql(cursor, '''
                    INSERT INTO my_shop_items (my_shop_id, item_id, title, price, updated_at, published_at)
                    VALUES (?, ?, ?, ?, NOW(), NOW())
                    ON DUPLICATE KEY UPDATE title = VALUES(title), price = VALUES(price), updated_at = NOW()
                ''', (str(my_shop_id).strip(), str(item_id).strip(), str(title or "")[:500], str(price or "")[:64]))
            else:
                db._execute_sql(cursor, '''
                    INSERT OR REPLACE INTO my_shop_items (my_shop_id, item_id, title, price, updated_at, published_at)
                    VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))
                ''', (str(my_shop_id).strip(), str(item_id).strip(), str(title or "")[:500], str(price or "")[:64]))
            conn.commit()
            # MySQL INSERT ON DUPLICATE: rowcount=1 为新增，2 为更新；仅新增时 +1
            if cursor.rowcount == 1:
                try:
                    from .db_count_stats import inc_count_stat, KEY_MY_SHOP_ITEMS
                    inc_count_stat(db, KEY_MY_SHOP_ITEMS, 1, str(my_shop_id).strip())
                except Exception:
                    pass
        except Exception as e:
            logger.error(f"插入本店商品 my_shop_items 失败: {e}")

def get_my_shop_item_updated_at_map(db, my_shop_id: str, item_ids: list) -> dict:
    """按本店店铺ID和本店商品ID列表，批量查 my_shop_items.updated_at。返回 {item_id: updated_at_str}，与已发布列表发布时间同源。"""
    if not my_shop_id or not item_ids:
        return {}
    sid = str(my_shop_id).strip()
    ids = [str(i).strip() for i in item_ids if str(i).strip()]
    if not ids:
        return {}
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            placeholders = ",".join(["?"] * len(ids))
            db._execute_sql(cursor, '''
                SELECT item_id, updated_at FROM my_shop_items
                WHERE my_shop_id = ? AND item_id IN (''' + placeholders + ''')
            ''', (sid, *ids))
            rows = cursor.fetchall()
            return {str(r[0] or ""): str(r[1] or "") for r in rows if r[0]}
        except Exception as e:
            logger.error(f"批量查 my_shop_items updated_at 失败: {e}")
            return {}


def get_my_shop_items(db, my_shop_id: str, limit: int = 500, offset: int = 0) -> list:
    """已发布从数据库分页读取：始终按该店铺 my_shop_items 全表分页，与「最后同步」无关。返回 [{"id", "itemId", "title", "price", "updated_at", "published_at"}, ...]。发布时间列优先用 published_at（本工具点击发布时写入），无则用 updated_at。"""
    if not my_shop_id:
        return []
    sid = str(my_shop_id).strip()
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                SELECT id, item_id, title, price, updated_at, published_at FROM my_shop_items
                WHERE my_shop_id = ? ORDER BY id DESC LIMIT ? OFFSET ?
            ''', (sid, limit, offset))
            rows = cursor.fetchall()
            result = []
            for r in rows:
                item = {"id": r[0], "itemId": str(r[1] or ""), "title": str(r[2] or ""), "price": str(r[3] or ""), "updated_at": str(r[4] or "")}
                item["published_at"] = str(r[5] or "").strip() if len(r) > 5 and r[5] else ""
                result.append(item)
            return result
        except Exception as e:
            logger.error(f"查询本店在售商品失败: {e}")
            return []


def _ts_to_sql_datetime(ts) -> str:
    """将闲鱼 API 时间戳（毫秒或秒）转为 SQL 可用的 'YYYY-MM-DD HH:MM:SS' 字符串（UTC 存库，展示时再转北京时间）。"""
    if ts is None:
        return None
    try:
        if isinstance(ts, (int, float)) and ts > 0:
            t = float(ts) / 1000.0 if ts > 1e12 else float(ts)
            from datetime import datetime, timezone
            dt = datetime.utcfromtimestamp(t)
            return dt.strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError, OSError):
        pass
    return None


def upsert_my_shop_items_from_analytics(db, my_shop_id: str, items: list) -> None:
    """用数据分析在售/已下架结果 upsert my_shop_items，便于发布时间列从 updated_at 显示。用 item 的 createTime/publishTime 作为 updated_at。"""
    if not my_shop_id or not items:
        return
    sid = str(my_shop_id).strip()
    use_mysql = getattr(db, "use_mysql", False)
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            for it in items:
                item_id = str(it.get("itemId") or "").strip()
                if not item_id:
                    continue
                title = str(it.get("title") or "")[:500]
                price = str(it.get("price") or it.get("originalPrice") or "")[:64]
                pub_ts = it.get("createTime") or it.get("publishTime")
                updated_at = _ts_to_sql_datetime(pub_ts) if pub_ts else None
                if use_mysql:
                    if updated_at:
                        db._execute_sql(cursor, '''
                            INSERT INTO my_shop_items (my_shop_id, item_id, title, price, updated_at)
                            VALUES (?, ?, ?, ?, ?)
                            ON DUPLICATE KEY UPDATE title = VALUES(title), price = VALUES(price), updated_at = VALUES(updated_at)
                        ''', (sid, item_id, title, price, updated_at))
                    else:
                        db._execute_sql(cursor, '''
                            INSERT INTO my_shop_items (my_shop_id, item_id, title, price, updated_at)
                            VALUES (?, ?, ?, ?, NOW())
                            ON DUPLICATE KEY UPDATE title = VALUES(title), price = VALUES(price)
                        ''', (sid, item_id, title, price))
                else:
                    if updated_at:
                        db._execute_sql(cursor, '''
                            INSERT OR REPLACE INTO my_shop_items (my_shop_id, item_id, title, price, updated_at)
                            VALUES (?, ?, ?, ?, ?)
                        ''', (sid, item_id, title, price, updated_at))
                    else:
                        db._execute_sql(cursor, '''
                            INSERT OR REPLACE INTO my_shop_items (my_shop_id, item_id, title, price, updated_at)
                            VALUES (?, ?, ?, ?, datetime('now'))
                        ''', (sid, item_id, title, price))
            conn.commit()
        except Exception as e:
            logger.error(f"从数据分析 upsert my_shop_items 失败: {e}")


def save_analytics_snapshot(db, my_shop_id: str, analysis_type: str, items: list) -> None:
    """保存在售/已下架拉取的分析数据快照，记录分析时间便于与次日对比。analysis_type 为 'onsale' 或 'pulloff'。"""
    if not my_shop_id or analysis_type not in ("onsale", "pulloff"):
        return
    from datetime import datetime, timezone
    import json
    upsert_my_shop_items_from_analytics(db, my_shop_id, items)
    analysis_time_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    items_json = json.dumps(items or [], ensure_ascii=False)
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                INSERT INTO analytics_snapshots (my_shop_id, analysis_type, analysis_time_utc, items_json)
                VALUES (?, ?, ?, ?)
            ''', (str(my_shop_id).strip(), analysis_type, analysis_time_utc, items_json))
            conn.commit()
        except Exception as e:
            logger.error(f"保存数据分析快照失败: {e}")


def get_latest_analytics_snapshot(db, my_shop_id: str, analysis_type: str):
    """读取当前店铺最近一次在售/已下架快照。返回 (items_list, analysis_time_utc_str) 或 ([], None)。"""
    if not my_shop_id or analysis_type not in ("onsale", "pulloff"):
        return ([], None)
    import json
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                SELECT items_json, analysis_time_utc FROM analytics_snapshots
                WHERE my_shop_id = ? AND analysis_type = ?
                ORDER BY analysis_time_utc DESC LIMIT 1
            ''', (str(my_shop_id).strip(), analysis_type))
            row = cursor.fetchone()
            if not row or not row[0]:
                return ([], None)
            items = json.loads(row[0]) if isinstance(row[0], str) else (row[0] or [])
            time_str = str(row[1] or "") if row[1] else None
            return (items if isinstance(items, list) else [], time_str)
        except Exception as e:
            logger.error(f"读取数据分析快照失败: {e}")
            return ([], None)


def get_my_shop_items_count(db, my_shop_id: str) -> int:
    """已发数量：始终按该店铺 my_shop_items 表实时 COUNT，并回写缓存，保证角标与列表一致。"""
    if not my_shop_id:
        return 0
    sid = str(my_shop_id).strip()
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "SELECT COUNT(*) FROM my_shop_items WHERE my_shop_id = ?", (sid,))
            row = cursor.fetchone()
            out = int(row[0] or 0) if row else 0
            try:
                from .db_count_stats import set_count_stat, KEY_MY_SHOP_ITEMS
                set_count_stat(db, KEY_MY_SHOP_ITEMS, out, sid)
            except Exception:
                pass
            return out
        except Exception as e:
            logger.error(f"查询本店商品条数失败: {e}")
            return 0

def get_collected_published_count(db, my_shop_id: str) -> int:
    """该店铺在 publish_record 中的发布条数，用于提示「从采集恢复」为何为 0。"""
    if not my_shop_id:
        return 0
    my_shop_id = str(my_shop_id).strip()
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                SELECT COUNT(*) FROM publish_record WHERE my_shop_id = ?
            ''', (my_shop_id,))
            row = cursor.fetchone()
            return int(row[0] or 0) if row else 0
        except Exception as e:
            logger.debug(f"查询已发布记录数失败: {e}")
            return 0

def recover_my_shop_items_from_collected(db, my_shop_id: str, limit: int = 10000) -> int:
    """从 publish_record 中取当前店铺的发布记录，将缺失的补写回 my_shop_items（标题从 collected_items 取）。返回恢复条数。"""
    if not my_shop_id:
        return 0
    my_shop_id = str(my_shop_id).strip()
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                SELECT pr.collect_id, pr.my_item_id, c.title
                FROM publish_record pr
                JOIN collected_items c ON c.id = pr.collect_id AND c.is_deleted = 0
                WHERE pr.my_shop_id = ?
                LIMIT ?
            ''', (my_shop_id, limit))
            rows = cursor.fetchall()
            if not rows:
                return 0
            db._execute_sql(cursor, '''
                SELECT item_id FROM my_shop_items WHERE my_shop_id = ?
            ''', (my_shop_id,))
            existing = {str(r[0] or "").strip() for r in cursor.fetchall()}
            recovered = 0
            for r in rows:
                item_id = str(r[1] or "").strip()
                if not item_id or item_id in existing:
                    continue
                title = str(r[2] or "")[:500]
                if getattr(db, "use_mysql", False):
                    db._execute_sql(cursor, '''
                        INSERT INTO my_shop_items (my_shop_id, item_id, title, price, updated_at)
                        VALUES (?, ?, ?, '', NOW())
                        ON DUPLICATE KEY UPDATE title = VALUES(title), updated_at = NOW()
                    ''', (my_shop_id, item_id, title))
                else:
                    db._execute_sql(cursor, '''
                        INSERT OR REPLACE INTO my_shop_items (my_shop_id, item_id, title, price, updated_at)
                        VALUES (?, ?, ?, '', datetime('now'))
                    ''', (my_shop_id, item_id, title))
                recovered += 1
                existing.add(item_id)
            conn.commit()
            if recovered > 0:
                try:
                    from .db_count_stats import inc_count_stat, KEY_MY_SHOP_ITEMS
                    inc_count_stat(db, KEY_MY_SHOP_ITEMS, recovered, my_shop_id)
                except Exception:
                    pass
            return recovered
        except Exception as e:
            logger.error(f"从采集记录恢复 my_shop_items 失败: {e}")
            return 0

def get_last_my_shop_id_from_my_shop_items(db) -> str:
    """从 my_shop_items 表取一个最近有数据的店铺ID（用于已发布打开时无 Cookie 的兜底）。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                SELECT my_shop_id FROM my_shop_items ORDER BY updated_at DESC LIMIT 1
            ''')
            row = cursor.fetchone()
            return str(row[0] or "").strip() if row and row[0] else ""
        except Exception as e:
            logger.debug(f"查询最近店铺ID失败: {e}")
            return ""

def delete_my_shop_items_by_item_ids(db, my_shop_id: str, item_ids: list) -> int:
    """从 my_shop_items 中删除指定店铺下的指定 item_id 记录（联动删除：闲鱼 API 删除成功后同步本地）。返回删除条数。"""
    if not my_shop_id or not item_ids:
        return 0
    item_ids = [str(x).strip() for x in item_ids if str(x).strip()]
    if not item_ids:
        return 0
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            placeholders = ",".join("?" * len(item_ids))
            sql = f"DELETE FROM my_shop_items WHERE my_shop_id = ? AND item_id IN ({placeholders})"
            params = (str(my_shop_id).strip(),) + tuple(item_ids)
            db._execute_sql(cursor, sql, params)
            deleted = cursor.rowcount if cursor.rowcount is not None else 0
            conn.commit()
            if deleted and deleted > 0:
                try:
                    from .db_count_stats import inc_count_stat, KEY_MY_SHOP_ITEMS
                    inc_count_stat(db, KEY_MY_SHOP_ITEMS, -deleted, str(my_shop_id).strip())
                except Exception:
                    pass
            return deleted
        except Exception as e:
            logger.error(f"联动删除 my_shop_items 失败: {e}")
            return 0

def save_relay_session(db, my_item_id: str, customer_id: str, customer_chat_id: str) -> None:
    """保存转聊会话到 DB，供上家回复时若内存无会话则使用。"""
    if not my_item_id or not customer_id:
        return
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            params = (str(my_item_id).strip(), str(customer_id).strip(), str(customer_chat_id or "").strip(), time.time())
            if getattr(db, "use_mysql", False):
                db._execute_sql(cursor, '''
                    INSERT INTO relay_session_cache (my_item_id, customer_id, customer_chat_id, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON DUPLICATE KEY UPDATE customer_id = VALUES(customer_id), customer_chat_id = VALUES(customer_chat_id), updated_at = VALUES(updated_at)
                ''', params)
            else:
                db._execute_sql(cursor, '''
                    INSERT INTO relay_session_cache (my_item_id, customer_id, customer_chat_id, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(my_item_id) DO UPDATE SET
                        customer_id = excluded.customer_id,
                        customer_chat_id = excluded.customer_chat_id,
                        updated_at = excluded.updated_at
                ''', params)
            conn.commit()
        except Exception as e:
            logger.error(f"保存 relay_session_cache 失败: {e}")

def get_relay_session(db, my_item_id: str):
    """按 my_item_id 查最近一次客户会话，返回 {"customer_id": str, "customer_chat_id": str} 或 None。"""
    if not my_item_id:
        return None
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                SELECT customer_id, customer_chat_id FROM relay_session_cache
                WHERE my_item_id = ? AND updated_at > ?
            ''', (str(my_item_id).strip(), time.time() - 30 * 60))  # 30 分钟内有效
            row = cursor.fetchone()
            if row and row[0]:
                return {"customer_id": row[0], "customer_chat_id": row[1] or ""}
            return None
        except Exception as e:
            logger.error(f"查询 relay_session_cache 失败: {e}")
            return None


def save_relay_binding(db, customer_uid: str, my_item_id: str, source_item_id: str, source_shop_id: str, customer_chat_id: str = "") -> None:
    """保存/更新捆绑：买家+我们商品+上家商品+上家 uid。相同捆绑只保留一条，重复写入时仅更新 customer_chat_id 与 updated_at（保证 cid 有效）。"""
    if not customer_uid or not my_item_id or not source_item_id or not source_shop_id:
        return
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            params = (
                str(customer_uid).strip(),
                str(my_item_id).strip(),
                str(source_item_id).strip(),
                str(source_shop_id).strip(),
                str(customer_chat_id or "").strip(),
                time.time(),
            )
            if getattr(db, "use_mysql", False):
                db._execute_sql(cursor, '''
                    INSERT INTO relay_binding (customer_uid, my_item_id, source_item_id, source_shop_id, customer_chat_id, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON DUPLICATE KEY UPDATE customer_chat_id = VALUES(customer_chat_id), updated_at = VALUES(updated_at)
                ''', params)
            else:
                db._execute_sql(cursor, '''
                    INSERT INTO relay_binding (customer_uid, my_item_id, source_item_id, source_shop_id, customer_chat_id, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(customer_uid, my_item_id, source_item_id, source_shop_id) DO UPDATE SET
                        customer_chat_id = excluded.customer_chat_id,
                        updated_at = excluded.updated_at
                ''', params)
            conn.commit()
        except Exception as e:
            logger.error(f"保存 relay_binding 失败: {e}")
            raise


def get_relay_binding_by_source(db, source_shop_id: str, source_item_id: str):
    """按上家 uid + 上家商品 id 查捆绑，返回 {"customer_uid": str, "my_item_id": str, "customer_chat_id": str} 或 None。"""
    if not source_shop_id or not source_item_id:
        return None
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                SELECT customer_uid, my_item_id, customer_chat_id FROM relay_binding
                WHERE source_shop_id = ? AND source_item_id = ?
                LIMIT 1
            ''', (str(source_shop_id).strip(), str(source_item_id).strip()))
            row = cursor.fetchone()
            if row and row[0]:
                return {"customer_uid": row[0], "my_item_id": row[1] or "", "customer_chat_id": row[2] or ""}
            return None
        except Exception as e:
            logger.error(f"查询 relay_binding 失败: {e}")
            return None


# ---------- 自定义分类（商品管理「自定义分类」列） ----------
def get_custom_category(db, scope: str, scope_key: str) -> str:
    """查询一条记录的自定义分类。scope=collected 时 scope_key=采集id；scope=shop_item 时 scope_key=my_shop_id|item_id。"""
    if not scope or not scope_key:
        return ""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "SELECT category_name FROM item_custom_category WHERE scope = ? AND scope_key = ? LIMIT 1", (scope.strip(), str(scope_key).strip()))
            row = cursor.fetchone()
            return (row[0] or "").strip() if row else ""
        except Exception as e:
            logger.debug(f"get_custom_category 失败: {e}")
            return ""


def set_custom_category(db, scope: str, scope_key: str, category_name: str) -> None:
    """设置一条记录的自定义分类。空名称则删除记录。"""
    scope = (scope or "").strip()
    scope_key = (scope_key or "").strip()
    if not scope or not scope_key:
        return
    name = (category_name or "").strip()
    with db.lock:
        conn = None
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            if not name:
                db._execute_sql(cursor, "DELETE FROM item_custom_category WHERE scope = ? AND scope_key = ?", (scope, scope_key))
            else:
                db._execute_sql(cursor, '''
                    INSERT INTO item_custom_category (scope, scope_key, category_name) VALUES (?, ?, ?)
                    ON DUPLICATE KEY UPDATE category_name = VALUES(category_name)
                ''', (scope, scope_key, name[:128]))
            conn.commit()
        except Exception as e:
            logger.error(f"set_custom_category 失败: {e}")
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass


def get_custom_category_tree(db) -> List[dict]:
    """返回分类树：每项 {id, parent_id, name, sort_order}，parent_id=0 为一级，否则为二级。"""
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "SELECT id, parent_id, name, sort_order FROM custom_category_tree ORDER BY parent_id ASC, sort_order ASC, id ASC")
            rows = cursor.fetchall() or []
            return [{"id": int(r[0]), "parent_id": int(r[1] or 0), "name": (r[2] or "").strip(), "sort_order": int(r[3] or 0)} for r in rows if r]
        except Exception as e:
            logger.debug(f"get_custom_category_tree 失败: {e}")
            return []


def create_custom_category(db, parent_id: int, name: str) -> int:
    """创建一级（parent_id=0）或二级分类。返回新 id。"""
    name = (name or "").strip()[:128]
    if not name:
        return 0
    with db.lock:
        conn = None
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM custom_category_tree WHERE parent_id = ?", (max(0, parent_id),))
            r = cursor.fetchone()
            sort_order = int(r[0] or 0) if r else 0
            db._execute_sql(cursor, "INSERT INTO custom_category_tree (parent_id, name, sort_order) VALUES (?, ?, ?)", (max(0, parent_id), name, sort_order))
            conn.commit()
            db._execute_sql(cursor, "SELECT LAST_INSERT_ID()")
            row = cursor.fetchone()
            return int(row[0] or 0) if row else 0
        except Exception as e:
            logger.error(f"create_custom_category 失败: {e}")
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            return 0


def delete_custom_category(db, category_id: int) -> bool:
    """删除分类（二级先删；删一级时其下二级一并删除）。"""
    if not category_id:
        return False
    with db.lock:
        conn = None
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "DELETE FROM custom_category_tree WHERE parent_id = ?", (category_id,))
            db._execute_sql(cursor, "DELETE FROM custom_category_tree WHERE id = ?", (category_id,))
            conn.commit()
            return True
        except Exception as e:
            logger.error(f"delete_custom_category 失败: {e}")
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            return False


def rename_custom_category(db, category_id: int, new_name: str) -> bool:
    """重命名分类。"""
    new_name = (new_name or "").strip()[:128]
    if not new_name or not category_id:
        return False
    with db.lock:
        conn = None
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, "UPDATE custom_category_tree SET name = ? WHERE id = ?", (new_name, category_id))
            conn.commit()
            return True
        except Exception as e:
            logger.error(f"rename_custom_category 失败: {e}")
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            return False


def get_custom_category_names(db) -> List[str]:
    """返回分类树展平后的显示名列表（一级 或 一级/二级），供右键菜单选择。"""
    tree = get_custom_category_tree(db)
    if not tree:
        # 兼容：无树时仍从已使用过的分类名取
        with db.lock:
            try:
                conn = db.get_connection()
                cursor = conn.cursor()
                db._execute_sql(cursor, "SELECT DISTINCT category_name FROM item_custom_category WHERE category_name IS NOT NULL AND category_name != '' ORDER BY category_name")
                return [(str(r[0] or "").strip()) for r in cursor.fetchall() if r and (r[0] or "").strip()]
            except Exception as e:
                logger.debug(f"get_custom_category_names 失败: {e}")
                return []
    by_id = {n["id"]: n for n in tree}
    names = []
    for n in tree:
        if n["parent_id"] == 0:
            names.append(n["name"])
            for c in tree:
                if c["parent_id"] == n["id"]:
                    names.append(n["name"] + "/" + c["name"])
    return names


def get_custom_categories_batch(db, scope: str, scope_keys: List[str]) -> Dict[str, str]:
    """批量查询自定义分类，返回 scope_key -> category_name。"""
    if not scope or not scope_keys:
        return {}
    keys = [str(k).strip() for k in scope_keys if (k or "").strip()]
    if not keys:
        return {}
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            placeholders = ",".join("?" for _ in keys)
            db._execute_sql(cursor, f"SELECT scope_key, category_name FROM item_custom_category WHERE scope = ? AND scope_key IN ({placeholders})", (scope.strip(), *keys))
            return {(str(r[0] or "").strip()): (str(r[1] or "").strip()) for r in cursor.fetchall() if r and (r[0] or "").strip()}
        except Exception as e:
            logger.debug(f"get_custom_categories_batch 失败: {e}")
            return {}

