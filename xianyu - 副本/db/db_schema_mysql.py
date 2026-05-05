# MySQL 建表与初始数据，由 db_manager 在 DB_USE_MYSQL=1 时调用
# 按需迁移：1) 先查 schema_version，已>=当前版本则整段跳过；2) 每步幂等：列/索引先查再加，MODIFY 先查列类型再改，避免大表重复 DDL 卡住
# 数据库迁移：只存一条「数据库已执行版本」；软件版本号用全局设置里的 app_current_version。软件版本 > 已执行版本则迁库，完成后把已执行版本写成软件版本，下次启动不再自检。
import hashlib
from loguru import logger

# 当前迁移版本号，新增表/列/索引时改为更大数字，并在本文件末尾写入该版本
SCHEMA_VERSION = 10

# 迁库逻辑：仅以全局设置保存的「当前软件版本」本地文件（local_app_version.txt）为准；本地 > 已执行则迁库，迁完后写已执行=本地。
APP_VERSION_KEY = "app_current_version"
DB_SCHEMA_VERSION_APPLIED_KEY = "db_schema_version_applied"


def _parse_version(s):
    """将版本字符串转为可比较的元组，与 db_app_versions 一致：支持 '1.0.1'、'1.0.0-beta'，每段只取数字。"""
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


def _applied_version_ge_software(applied: str, software_version: str) -> bool:
    """数据库已执行版本 >= 软件版本 则返回 True（可跳过检查）。"""
    return _parse_version(applied) >= _parse_version(software_version)


def ensure_last_publish_fail_at_column(db):
    """每次启动都执行：若 collected_items 没有 last_publish_fail_at 列则添加（仅 MySQL）。"""
    if not getattr(db, "use_mysql", False):
        return
    cur = db.conn.cursor()
    try:
        cur.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'collected_items' AND column_name = 'last_publish_fail_at' LIMIT 1"
        )
        if cur.fetchone() is not None:
            return
        logger.info("collected_items: 正在添加 last_publish_fail_at 列（表较大时可能需 1～5 分钟，请耐心等待）…")
        cur.execute("ALTER TABLE collected_items ADD COLUMN last_publish_fail_at DATETIME NULL")
        db.conn.commit()
        logger.info("collected_items 表已添加 last_publish_fail_at 列")
    except Exception as e:
        logger.error("collected_items: 添加 last_publish_fail_at 列失败: %s。请手动执行: ALTER TABLE collected_items ADD COLUMN last_publish_fail_at DATETIME NULL;", e)
    finally:
        cur.close()


def ensure_item1688_last_publish_fail_at_column(db):
    """若 item1688 没有 last_publish_fail_at 列则添加（仅 MySQL）。用于商品管理发布失败持久化。"""
    if not getattr(db, "use_mysql", False):
        return
    cur = db.conn.cursor()
    try:
        cur.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'item1688' AND column_name = 'last_publish_fail_at' LIMIT 1"
        )
        if cur.fetchone() is not None:
            return
        logger.info("item1688: 正在添加 last_publish_fail_at 列…")
        cur.execute("ALTER TABLE item1688 ADD COLUMN last_publish_fail_at DATETIME NULL")
        db.conn.commit()
        logger.info("item1688 表已添加 last_publish_fail_at 列")
    except Exception as e:
        logger.error("item1688: 添加 last_publish_fail_at 列失败: %s", e)
    finally:
        cur.close()


def ensure_collector_username_columns(db):
    """每次启动都执行：若 collected_items、collect_task_queue 没有 collector_username 列则添加（仅 MySQL）。用于保存采集人（软件登录账号）。"""
    if not getattr(db, "use_mysql", False):
        return
    cur = db.conn.cursor()
    try:
        for table in ("collected_items", "collect_task_queue"):
            try:
                cur.execute(
                    "SELECT 1 FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = %s AND column_name = 'collector_username' LIMIT 1",
                    (table,)
                )
                if cur.fetchone() is None:
                    logger.info("%s: 正在添加 collector_username 列…", table)
                    cur.execute("ALTER TABLE " + table + " ADD COLUMN collector_username VARCHAR(128) NULL DEFAULT ''")
                    db.conn.commit()
                    logger.info("%s 表已添加 collector_username 列", table)
            except Exception as e:
                logger.warning("%s 添加 collector_username 列失败: %s", table, e)
    finally:
        cur.close()


def ensure_edge_publish_column(db):
    """若 collect_task_queue 没有 edge_publish 列则添加（仅 MySQL）。边采边发任务标记为 1，用于队列列表显示「发布状态」。"""
    if not getattr(db, "use_mysql", False):
        return
    cur = db.conn.cursor()
    try:
        cur.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'collect_task_queue' AND column_name = 'edge_publish' LIMIT 1"
        )
        if cur.fetchone() is None:
            logger.info("collect_task_queue: 正在添加 edge_publish 列…")
            cur.execute("ALTER TABLE collect_task_queue ADD COLUMN edge_publish TINYINT NOT NULL DEFAULT 0")
            db.conn.commit()
            logger.info("collect_task_queue 表已添加 edge_publish 列")
    except Exception as e:
        logger.warning("collect_task_queue 添加 edge_publish 列失败: %s", e)
    finally:
        cur.close()


def ensure_collected_items_created_at_id_index(db):
    """若 collected_items 没有 (created_at, id) 索引则添加（仅 MySQL）。用于分页 ORDER BY created_at DESC, id DESC 加速。"""
    if not getattr(db, "use_mysql", False):
        return
    cur = db.conn.cursor()
    try:
        cur.execute(
            "SELECT 1 FROM information_schema.statistics WHERE table_schema = DATABASE() AND table_name = 'collected_items' AND index_name = 'idx_collected_items_created_at_id' LIMIT 1"
        )
        if cur.fetchone() is None:
            logger.info("collected_items: 正在添加 idx_collected_items_created_at_id 索引（表较大时可能需 1～3 分钟）…")
            cur.execute("CREATE INDEX idx_collected_items_created_at_id ON collected_items(created_at, id)")
            db.conn.commit()
            logger.info("collected_items 表已添加 created_at+id 索引")
    except Exception as e:
        logger.warning("collected_items 添加 created_at+id 索引失败: %s", e)
    finally:
        cur.close()


def ensure_collected_items_fail_index(db):
    """若 collected_items 没有 (is_deleted, last_publish_fail_at) 索引则添加（仅 MySQL）。用于「发布失败」列表查询加速，避免全表扫描。"""
    if not getattr(db, "use_mysql", False):
        return
    cur = db.conn.cursor()
    try:
        cur.execute(
            "SELECT 1 FROM information_schema.statistics WHERE table_schema = DATABASE() AND table_name = 'collected_items' AND index_name = 'idx_collected_items_fail' LIMIT 1"
        )
        if cur.fetchone() is None:
            logger.info("collected_items: 正在添加 idx_collected_items_fail 索引（发布失败列表加速，表较大时可能需 1～3 分钟）…")
            cur.execute("CREATE INDEX idx_collected_items_fail ON collected_items(is_deleted, last_publish_fail_at)")
            db.conn.commit()
            logger.info("collected_items 表已添加 is_deleted+last_publish_fail_at 索引")
    except Exception as e:
        logger.warning("collected_items 添加发布失败列表索引失败: %s", e)
    finally:
        cur.close()


def ensure_collected_items_pending_collector_index(db):
    """若 collected_items 没有待发列表组合索引则添加（仅 MySQL）。
    覆盖：is_deleted=0、user_id、collector_username IN (...)、ORDER BY created_at DESC, id DESC；
    与 NOT EXISTS publish_record 配合，大表（数十万行）下显著减轻待发/COUNT 卡顿。
    """
    if not getattr(db, "use_mysql", False):
        return
    cur = db.conn.cursor()
    try:
        cur.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'collected_items' AND column_name = 'collector_username' LIMIT 1"
        )
        if cur.fetchone() is None:
            return
        cur.execute(
            "SELECT 1 FROM information_schema.statistics WHERE table_schema = DATABASE() AND table_name = 'collected_items' AND index_name = 'idx_collected_items_pending_collector' LIMIT 1"
        )
        if cur.fetchone() is None:
            logger.info(
                "collected_items: 正在添加 idx_collected_items_pending_collector 索引（待发按采集人+user_id，表很大时可能需数分钟）…"
            )
            cur.execute(
                "CREATE INDEX idx_collected_items_pending_collector ON collected_items(is_deleted, user_id, collector_username(64), created_at, id)"
            )
            db.conn.commit()
            logger.info("collected_items 表已添加待发列表组合索引 idx_collected_items_pending_collector")
    except Exception as e:
        logger.warning("collected_items 添加待发列表索引失败: %s", e)
    finally:
        cur.close()


def ensure_collected_items_pending_bucket_index(db):
    """待发按采集人分桶：is_deleted + collector_username + 排序列，匹配 collector_username IN (?) 且非 COALESCE 包列；与 NOT EXISTS publish_record 组合时缩小扫描范围。"""
    if not getattr(db, "use_mysql", False):
        return
    cur = db.conn.cursor()
    try:
        cur.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'collected_items' AND column_name = 'collector_username' LIMIT 1"
        )
        if cur.fetchone() is None:
            return
        cur.execute(
            "SELECT 1 FROM information_schema.statistics WHERE table_schema = DATABASE() AND table_name = 'collected_items' AND index_name = 'idx_collected_items_pending_bucket' LIMIT 1"
        )
        if cur.fetchone() is None:
            logger.info(
                "collected_items: 正在添加 idx_collected_items_pending_bucket（待发按采集人分桶，大表可能需数分钟）…"
            )
            cur.execute(
                "CREATE INDEX idx_collected_items_pending_bucket ON collected_items(is_deleted, collector_username(64), created_at, id)"
            )
            db.conn.commit()
            logger.info("collected_items 表已添加 idx_collected_items_pending_bucket")
    except Exception as e:
        logger.warning("collected_items 添加 idx_collected_items_pending_bucket 失败: %s", e)
    finally:
        cur.close()


def ensure_my_shop_items_published_at_column(db):
    """若 my_shop_items 没有 published_at 列则添加（仅 MySQL）。发布时间：仅在本工具点击「发布」时写入，同步商品不覆盖。"""
    if not getattr(db, "use_mysql", False):
        return
    cur = db.conn.cursor()
    try:
        cur.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'my_shop_items' AND column_name = 'published_at' LIMIT 1"
        )
        if cur.fetchone() is None:
            logger.info("my_shop_items: 正在添加 published_at 列…")
            cur.execute("ALTER TABLE my_shop_items ADD COLUMN published_at DATETIME NULL")
            db.conn.commit()
            logger.info("my_shop_items 表已添加 published_at 列")
    except Exception as e:
        logger.warning("my_shop_items 添加 published_at 列失败: %s", e)
    finally:
        cur.close()


def ensure_users_real_name_phone_columns(db):
    """每次启动都执行：若 users 没有 real_name、phone 列则添加（仅 MySQL）。"""
    if not getattr(db, "use_mysql", False):
        return
    cur = db.conn.cursor()
    for col_name, col_type in [("real_name", "VARCHAR(128) NULL DEFAULT ''"), ("phone", "VARCHAR(32) NULL DEFAULT ''")]:
        try:
            cur.execute(
                "SELECT 1 FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'users' AND column_name = %s LIMIT 1",
                (col_name,)
            )
            if cur.fetchone() is None:
                logger.info("users: 正在添加 %s 列…", col_name)
                cur.execute("ALTER TABLE users ADD COLUMN " + col_name + " " + col_type)
                db.conn.commit()
                logger.info("users 表已添加 %s 列", col_name)
        except Exception as e:
            logger.warning("users 添加 %s 列失败: %s", col_name, e)
    cur.close()


def ensure_custom_category_tree_table(db):
    """每次启动都执行：若 custom_category_tree 表不存在则创建（仅 MySQL）。"""
    if not getattr(db, "use_mysql", False) or not getattr(db, "conn", None):
        return
    cursor = db.conn.cursor()
    try:
        cursor.execute(
            "SELECT 1 FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = 'custom_category_tree' LIMIT 1"
        )
        if cursor.fetchone() is not None:
            return
        logger.info("custom_category_tree: 正在创建表…")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS custom_category_tree (
                id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                parent_id INT UNSIGNED NOT NULL DEFAULT 0,
                name VARCHAR(128) NOT NULL,
                sort_order INT NOT NULL DEFAULT 0,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                KEY idx_parent (parent_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)
        db.conn.commit()
        logger.info("custom_category_tree 表已创建")
    except Exception as e:
        logger.warning("custom_category_tree 表创建失败: %s", e)
    finally:
        cursor.close()


def ensure_relay_binding_table(db):
    """每次启动都执行：若 relay_binding 表不存在则创建（仅 MySQL）。用于转聊捆绑：上家uid+上家商品id -> 买家+本店商品+cid。"""
    if not getattr(db, "use_mysql", False) or not getattr(db, "conn", None):
        return
    cursor = db.conn.cursor()
    try:
        cursor.execute(
            "SELECT 1 FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = 'relay_binding' LIMIT 1"
        )
        if cursor.fetchone() is not None:
            return
        logger.info("relay_binding: 正在创建表…")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS relay_binding (
                customer_uid VARCHAR(191) NOT NULL,
                my_item_id VARCHAR(191) NOT NULL,
                source_item_id VARCHAR(191) NOT NULL,
                source_shop_id VARCHAR(191) NOT NULL,
                customer_chat_id VARCHAR(255) NOT NULL DEFAULT '',
                updated_at DOUBLE NOT NULL,
                PRIMARY KEY (customer_uid, my_item_id, source_item_id, source_shop_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)
        cursor.execute("CREATE INDEX idx_relay_binding_source ON relay_binding(source_shop_id(64), source_item_id(64))")
        db.conn.commit()
        logger.info("relay_binding 表已创建")
    except Exception as e:
        logger.warning("relay_binding 表创建失败: %s", e)
    finally:
        cursor.close()


def ensure_item1688_pending_claims_table(db):
    """每次启动都执行：若 item1688_pending_claims 表不存在则创建（仅 MySQL）。用于 1688 待发认领：多人采集去重时加入当前账号待发列表。"""
    if not getattr(db, "use_mysql", False) or not getattr(db, "conn", None):
        return
    cursor = db.conn.cursor()
    try:
        cursor.execute(
            "SELECT 1 FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = 'item1688_pending_claims' LIMIT 1"
        )
        if cursor.fetchone() is not None:
            return
        logger.info("item1688_pending_claims: 正在创建表…")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS item1688_pending_claims (
                item1688_id INT UNSIGNED NOT NULL,
                collector_username VARCHAR(128) NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (item1688_id, collector_username)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)
        db.conn.commit()
        logger.info("item1688_pending_claims 表已创建")
    except Exception as e:
        logger.warning("item1688_pending_claims 表创建失败: %s", e)
    finally:
        cursor.close()


def ensure_ai_customer_category_seed(db):
    """若 custom_category_tree 为空则插入示例分类：家具（住宅家具、办公家具）、汽车相关（汽车配件、汽车内饰）。"""
    if not getattr(db, "use_mysql", False) or not getattr(db, "conn", None):
        return
    cursor = db.conn.cursor()
    try:
        cursor.execute("SELECT COUNT(*) FROM custom_category_tree")
        if (cursor.fetchone() or (0,))[0] > 0:
            return
        logger.info("custom_category_tree 为空，正在插入示例分类（家具、汽车相关）…")
        cursor.execute(
            "INSERT INTO custom_category_tree (parent_id, name, sort_order) VALUES (0, %s, 0)",
            ("家具",)
        )
        cursor.execute("SELECT LAST_INSERT_ID()")
        id1 = (cursor.fetchone() or (0,))[0]
        cursor.execute(
            "INSERT INTO custom_category_tree (parent_id, name, sort_order) VALUES (%s, %s, 0), (%s, %s, 1)",
            (id1, "住宅家具", id1, "办公家具")
        )
        cursor.execute(
            "INSERT INTO custom_category_tree (parent_id, name, sort_order) VALUES (0, %s, 1)",
            ("汽车相关",)
        )
        cursor.execute("SELECT LAST_INSERT_ID()")
        id2 = (cursor.fetchone() or (0,))[0]
        cursor.execute(
            "INSERT INTO custom_category_tree (parent_id, name, sort_order) VALUES (%s, %s, 0), (%s, %s, 1)",
            (id2, "汽车配件", id2, "汽车内饰")
        )
        db.conn.commit()
        logger.info("示例分类已插入")
    except Exception as e:
        logger.warning("ensure_ai_customer_category_seed 失败: %s", e)
        if db.conn:
            try:
                db.conn.rollback()
            except Exception:
                pass
    finally:
        cursor.close()


def ensure_shops_unb_unique(db):
    """每次启动都执行：先删重复 unb（保留 id 最大的一条），再添加 unb 唯一约束。"""
    if not getattr(db, "use_mysql", False):
        return
    cur = db.conn.cursor()
    try:
        cur.execute(
            "SELECT 1 FROM information_schema.statistics WHERE table_schema = DATABASE() AND table_name = 'shops' AND index_name = 'uq_shops_unb' LIMIT 1"
        )
        if cur.fetchone() is not None:
            return
        # 先删除重复 unb，保留 id 最大的那条
        cur.execute("""
            DELETE s1 FROM shops s1
            INNER JOIN shops s2 ON s1.unb = s2.unb AND s1.id < s2.id
        """)
        deleted = cur.rowcount
        if deleted > 0:
            db.conn.commit()
            logger.info("shops: 已删除 %d 条重复 unb 记录", deleted)
        cur.execute("ALTER TABLE shops ADD UNIQUE KEY uq_shops_unb (unb(255))")
        db.conn.commit()
        logger.info("shops 表 unb 唯一约束已添加")
    except Exception as e:
        logger.warning("shops 添加 unb 唯一约束失败: %s", e)
    finally:
        cur.close()


def ensure_im_customers_page_head_columns(db):
    """每次启动都执行：若 im_customers 没有 user.page.head 建档列则逐个添加（仅 MySQL）。"""
    if not getattr(db, "use_mysql", False):
        return
    _page_head_columns = [
        ("encrypted_user_id", "VARCHAR(256)"),
        ("ip_location", "VARCHAR(128)"),
        ("introduction", "TEXT"),
        ("followers", "VARCHAR(32)"),
        ("following", "VARCHAR(32)"),
        ("follow_status", "VARCHAR(16)"),
        ("attention_privacy_protected", "VARCHAR(16)"),
        ("page_head_json", "MEDIUMTEXT"),
    ]
    cur = db.conn.cursor()
    try:
        for col_name, col_type in _page_head_columns:
            try:
                cur.execute(
                    "SELECT 1 FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'im_customers' AND column_name = %s LIMIT 1",
                    (col_name,)
                )
                if cur.fetchone() is None:
                    logger.info("im_customers: 添加 %s 列…", col_name)
                    cur.execute("ALTER TABLE im_customers ADD COLUMN " + col_name + " " + col_type)
                    db.conn.commit()
                    logger.info("im_customers 已添加 %s 列", col_name)
            except Exception as e:
                logger.warning("im_customers 添加 %s 列失败: %s", col_name, e)
    finally:
        cur.close()


def _read_applied_version_only(db):
    """从 system_settings 只读取数据库已执行版本（db_schema_version_applied），用于迁库判断。"""
    try:
        cur = db.conn.cursor()
        cur.execute(
            "SELECT value FROM system_settings WHERE `key` = %s LIMIT 1",
            (DB_SCHEMA_VERSION_APPLIED_KEY,),
        )
        row = cur.fetchone()
        cur.close()
        return (row[0] or "").strip() or "0" if row else "0"
    except Exception:
        return "0"


def _save_db_schema_version_applied(db, version: str):
    """迁移/ensure 完成后写入本机已执行到的数据库版本。"""
    try:
        db.set_system_setting(DB_SCHEMA_VERSION_APPLIED_KEY, version, "本机已执行到的数据库版本")
    except Exception as e:
        logger.warning("写入 db_schema_version_applied 失败: %s", e)


def _get_local_version_for_migration():
    """迁库用本地版本：仅读全局设置保存的 local_app_version.txt，无文件或空则返回空字符串（不做任何兜底）。"""
    try:
        from version import get_local_app_version
        return (get_local_app_version() or "").strip()
    except Exception:
        return ""


def run_migrations_mysql(db):
    """执行 MySQL 建表与初始数据。仅以「当前软件版本」本地文件为准：本地>已执行则迁库，迁完写已执行=本地。"""
    ensure_relay_binding_table(db)  # 每次启动都确保 relay_binding 存在（转聊捆绑表），避免老库未执行建表块导致表缺失
    ensure_item1688_pending_claims_table(db)  # 每次启动都确保 item1688_pending_claims 存在（1688 待发认领），避免老库缺表
    ensure_my_shop_items_published_at_column(db)  # 每次启动都确保 my_shop_items 有 published_at（发布时间），老库可能缺此列
    ensure_collected_items_created_at_id_index(db)  # 每次启动都确保 collected_items 有 (created_at,id) 索引，分页查询加速
    ensure_collected_items_fail_index(db)  # 每次启动都确保 collected_items 有 (is_deleted,last_publish_fail_at) 索引，「发布失败」列表查询加速
    ensure_collected_items_pending_collector_index(db)  # 待发按 user_id+采集人+时间排序，大表必备
    ensure_collected_items_pending_bucket_index(db)  # 待发仅按采集人分桶（与 scope 解耦），配合列上 IN 可走索引
    cursor = db.conn.cursor()
    local_ver = _get_local_version_for_migration()
    if db.use_mysql:
        applied = _read_applied_version_only(db)
        if _parse_version(local_ver) < _parse_version(applied):
            cursor.close()
            logger.info("版本比对：本地={} < 已执行={}，跳过迁库，启动不校验版本", local_ver, applied)
            return
        if _parse_version(local_ver) == _parse_version(applied):
            cursor.close()
            logger.info("版本比对：本地={}，已执行={}，一致，无需迁库，跳过 schema 检查", local_ver, applied)
            return
        logger.info("版本比对：本地={} > 已执行={}，触发迁库，开始 schema 检查", local_ver, applied)
        sql = db._normalize_sql("SELECT version FROM schema_version LIMIT 1").replace("?", "%s")
        try:
            db._execute_sql(cursor, sql)
            row = cursor.fetchone()
            if row is not None and int(row[0] or 0) >= SCHEMA_VERSION:
                ensure_last_publish_fail_at_column(db)
                ensure_item1688_last_publish_fail_at_column(db)
                ensure_collector_username_columns(db)
                ensure_edge_publish_column(db)
                ensure_my_shop_items_published_at_column(db)
                ensure_users_real_name_phone_columns(db)
                ensure_im_customers_page_head_columns(db)
                ensure_shops_unb_unique(db)
                ensure_custom_category_tree_table(db)
                ensure_relay_binding_table(db)
                ensure_ai_customer_category_seed(db)
                _save_db_schema_version_applied(db, local_ver)
                cursor.close()
                logger.info("表结构已为最新（schema_version={}），未执行建表；已将数据库已执行版本更新为 {}，迁库完成", SCHEMA_VERSION, local_ver)
                return
        except Exception:
            pass
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS schema_version (version INT NOT NULL DEFAULT 0) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
        )
        db.conn.commit()
        cursor.execute("SELECT version FROM schema_version LIMIT 1")
        row = cursor.fetchone()
        if row is not None and int(row[0] or 0) >= SCHEMA_VERSION:
            ensure_last_publish_fail_at_column(db)
            ensure_item1688_last_publish_fail_at_column(db)
            ensure_collector_username_columns(db)
            ensure_edge_publish_column(db)
            ensure_my_shop_items_published_at_column(db)
            ensure_users_real_name_phone_columns(db)
            ensure_im_customers_page_head_columns(db)
            ensure_shops_unb_unique(db)
            ensure_custom_category_tree_table(db)
            ensure_relay_binding_table(db)
            ensure_ai_customer_category_seed(db)
            _save_db_schema_version_applied(db, local_ver)
            cursor.close()
            logger.info("表结构已为最新（schema_version={}），未执行建表；已将数据库已执行版本更新为 {}，迁库完成", SCHEMA_VERSION, local_ver)
            return

    logger.info("开始执行建表/迁表（表结构未达 schema_version={}）…", SCHEMA_VERSION)
    cursor = db.conn.cursor()

    def exec_sql(sql, params=None):
        if params:
            db._execute_sql(cursor, sql, params)
        else:
            db._execute_sql(cursor, sql)

    def ensure_index(table_name, index_name, create_sql):
        """若索引已存在则跳过，避免大表上重复建索引卡住。"""
        if not db.use_mysql:
            exec_sql(create_sql)
            return
        try:
            cursor.execute(
                "SELECT 1 FROM information_schema.statistics WHERE table_schema = DATABASE() AND table_name = %s AND index_name = %s LIMIT 1",
                (table_name, index_name),
            )
            if cursor.fetchone() is not None:
                return
        except Exception:
            pass
        exec_sql(create_sql)

    def need_modify_to_mediumtext(table_name, *column_names):
        """若任一列当前不是 mediumtext 则返回 True，需要执行 MODIFY；否则跳过避免大表卡住。"""
        if not db.use_mysql or not column_names:
            return True
        try:
            placeholders = ",".join(["%s"] * len(column_names))
            cursor.execute(
                "SELECT column_name, LOWER(data_type) FROM information_schema.columns "
                "WHERE table_schema = DATABASE() AND table_name = %s AND column_name IN (" + placeholders + ")",
                (table_name, *column_names),
            )
            rowmap = {r[0]: r[1] for r in (cursor.fetchall() or [])}
            for col in column_names:
                if rowmap.get(col) != "mediumtext":
                    return True
            return False
        except Exception:
            return True

    # users（角色：super_admin=超管, agent=代理商, user=注册用户；parent_user_id=上级用户，超管无上级，代理商上级为超管，注册用户上级为代理商）
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS users (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        username VARCHAR(64) NOT NULL UNIQUE,
        email VARCHAR(255) NOT NULL UNIQUE,
        password_hash VARCHAR(255) NOT NULL,
        is_active TINYINT(1) DEFAULT 1,
        role VARCHAR(32) NOT NULL DEFAULT 'user',
        parent_user_id INT UNSIGNED NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        FOREIGN KEY (parent_user_id) REFERENCES users(id) ON DELETE SET NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    try:
        cursor.execute("ALTER TABLE users ADD COLUMN role VARCHAR(32) NOT NULL DEFAULT 'user'")
        logger.info('users 表添加 role 列')
    except Exception:
        pass
    try:
        cursor.execute('ALTER TABLE users ADD COLUMN parent_user_id INT UNSIGNED NULL')
        logger.info('users 表添加 parent_user_id 列')
    except Exception:
        pass
    try:
        cursor.execute("ALTER TABLE users ADD COLUMN real_name VARCHAR(128) NULL DEFAULT ''")
        logger.info('users 表添加 real_name 列')
    except Exception:
        pass
    try:
        cursor.execute("ALTER TABLE users ADD COLUMN phone VARCHAR(32) NULL DEFAULT ''")
        logger.info('users 表添加 phone 列')
    except Exception:
        pass

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS email_verifications (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        email VARCHAR(255) NOT NULL,
        code VARCHAR(32) NOT NULL,
        expires_at DATETIME NOT NULL,
        used TINYINT(1) DEFAULT 0,
        type VARCHAR(32) DEFAULT 'register',
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS captcha_codes (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        session_id VARCHAR(255) NOT NULL,
        code VARCHAR(32) NOT NULL,
        expires_at DATETIME NOT NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS cookies (
        id VARCHAR(255) PRIMARY KEY,
        value TEXT NOT NULL,
        user_id INT UNSIGNED NOT NULL,
        auto_confirm INT DEFAULT 1,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS keywords (
        cookie_id VARCHAR(255),
        keyword VARCHAR(255),
        reply TEXT,
        item_id VARCHAR(255),
        PRIMARY KEY (cookie_id, keyword(191)),
        FOREIGN KEY (cookie_id) REFERENCES cookies(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS cookie_status (
        cookie_id VARCHAR(255) PRIMARY KEY,
        enabled TINYINT(1) DEFAULT 1,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        FOREIGN KEY (cookie_id) REFERENCES cookies(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS ai_reply_settings (
        cookie_id VARCHAR(255) PRIMARY KEY,
        ai_enabled TINYINT(1) DEFAULT 0,
        model_name VARCHAR(64) DEFAULT 'qwen-plus',
        api_key TEXT,
        base_url VARCHAR(512) DEFAULT 'https://dashscope.aliyuncs.com/compatible-mode/v1',
        max_discount_percent INT DEFAULT 10,
        max_discount_amount INT DEFAULT 100,
        max_bargain_rounds INT DEFAULT 3,
        custom_prompts TEXT,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        FOREIGN KEY (cookie_id) REFERENCES cookies(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS ai_conversations (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        cookie_id VARCHAR(255) NOT NULL,
        chat_id VARCHAR(255) NOT NULL,
        user_id VARCHAR(255) NOT NULL,
        item_id VARCHAR(255) NOT NULL,
        role VARCHAR(32) NOT NULL,
        content TEXT NOT NULL,
        intent VARCHAR(64),
        bargain_count INT DEFAULT 0,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (cookie_id) REFERENCES cookies(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS ai_item_cache (
        item_id VARCHAR(255) PRIMARY KEY,
        data TEXT NOT NULL,
        price DOUBLE,
        description TEXT,
        last_updated DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS cards (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        name VARCHAR(255) NOT NULL,
        type VARCHAR(32) NOT NULL,
        api_config TEXT,
        text_content TEXT,
        data_content TEXT,
        description TEXT,
        enabled TINYINT(1) DEFAULT 1,
        delay_seconds INT DEFAULT 0,
        is_multi_spec TINYINT(1) DEFAULT 0,
        spec_name VARCHAR(255),
        spec_value TEXT,
        user_id INT UNSIGNED NOT NULL DEFAULT 1,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS item_info (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        cookie_id VARCHAR(255) NOT NULL,
        item_id VARCHAR(255) NOT NULL,
        item_title VARCHAR(512),
        item_description TEXT,
        item_category VARCHAR(255),
        item_price VARCHAR(64),
        item_detail TEXT,
        is_multi_spec TINYINT(1) DEFAULT 0,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        UNIQUE KEY uq_cookie_item (cookie_id, item_id(191)),
        FOREIGN KEY (cookie_id) REFERENCES cookies(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS delivery_rules (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        keyword VARCHAR(255) NOT NULL,
        card_id INT UNSIGNED NOT NULL,
        delivery_count INT DEFAULT 1,
        enabled TINYINT(1) DEFAULT 1,
        description TEXT,
        delivery_times INT DEFAULT 0,
        user_id INT UNSIGNED,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        FOREIGN KEY (card_id) REFERENCES cards(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS default_replies (
        cookie_id VARCHAR(255) PRIMARY KEY,
        enabled TINYINT(1) DEFAULT 0,
        reply_content TEXT,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        FOREIGN KEY (cookie_id) REFERENCES cookies(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS notification_channels (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        name VARCHAR(255) NOT NULL,
        type VARCHAR(32) NOT NULL,
        config TEXT NOT NULL,
        enabled TINYINT(1) DEFAULT 1,
        user_id INT UNSIGNED,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS message_notifications (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        cookie_id VARCHAR(255) NOT NULL,
        channel_id INT UNSIGNED NOT NULL,
        enabled TINYINT(1) DEFAULT 1,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        UNIQUE KEY uq_cookie_channel (cookie_id, channel_id),
        FOREIGN KEY (cookie_id) REFERENCES cookies(id) ON DELETE CASCADE,
        FOREIGN KEY (channel_id) REFERENCES notification_channels(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS system_settings (
        `key` VARCHAR(255) PRIMARY KEY,
        value TEXT NOT NULL,
        description TEXT,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS user_settings (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        user_id INT UNSIGNED NOT NULL,
        `key` VARCHAR(255) NOT NULL,
        value TEXT NOT NULL,
        description TEXT,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        UNIQUE KEY uq_user_key (user_id, `key`(191)),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS shops (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        user_id INT UNSIGNED NOT NULL,
        unb VARCHAR(255) NOT NULL,
        nickname VARCHAR(255),
        avatar_url VARCHAR(512),
        remark TEXT,
        is_default INT NOT NULL DEFAULT 0,
        cookie_id VARCHAR(255),
        shop_no INT,
        sync_key VARCHAR(64) NOT NULL DEFAULT 'tab_0',
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        UNIQUE KEY uq_user_sync (user_id, sync_key(64)),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (cookie_id) REFERENCES cookies(id) ON DELETE SET NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    exec_sql('CREATE INDEX IF NOT EXISTS idx_shops_user_id ON shops(user_id)')
    exec_sql('CREATE INDEX IF NOT EXISTS idx_shops_cookie_id ON shops(cookie_id)')
    try:
        cursor.execute('ALTER TABLE shops ADD COLUMN device_id INT UNSIGNED NULL')
        logger.info('shops 表添加 device_id 列')
    except Exception:
        pass
    try:
        exec_sql('CREATE INDEX IF NOT EXISTS idx_shops_device_id ON shops(device_id)')
    except Exception:
        pass

    # 设备表：程序启动上报设备名，管理员分配给某用户后该用户可见
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS devices (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        device_name VARCHAR(255) NOT NULL,
        device_identifier VARCHAR(255) NOT NULL,
        user_id INT UNSIGNED NULL,
        status VARCHAR(32) NOT NULL DEFAULT 'unassigned',
        remark VARCHAR(512),
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        UNIQUE KEY uq_device_identifier (device_identifier(191)),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    exec_sql('CREATE INDEX IF NOT EXISTS idx_devices_user_id ON devices(user_id)')
    exec_sql('CREATE INDEX IF NOT EXISTS idx_devices_status ON devices(status(32))')

    logger.info("MySQL 迁移: collected_items 开始…")
    logger.info("collected_items: 执行 CREATE TABLE IF NOT EXISTS …")
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS collected_items (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        source_shop_id VARCHAR(255) NOT NULL,
        source_item_id VARCHAR(255) NOT NULL,
        my_shop_id VARCHAR(255) NOT NULL,
        my_item_id VARCHAR(255),
        title VARCHAR(512) NOT NULL,
        shelf_status INT NOT NULL DEFAULT 1,
        source_json TEXT,
        mine_json TEXT,
        user_id INT UNSIGNED,
        relay_chat INT NOT NULL DEFAULT 0,
        keyword_category VARCHAR(255) DEFAULT '',
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        is_deleted INT NOT NULL DEFAULT 0,
        ai_rewritten TINYINT(1) NOT NULL DEFAULT 0,
        last_publish_fail_at DATETIME NULL,
        FOREIGN KEY (user_id) REFERENCES users(id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    logger.info("collected_items: 检查/添加 ai_rewritten 列 …")
    if db.use_mysql:
        try:
            cursor.execute(
                "SELECT 1 FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'collected_items' AND column_name = 'ai_rewritten' LIMIT 1"
            )
            if cursor.fetchone() is None:
                cursor.execute('ALTER TABLE collected_items ADD COLUMN ai_rewritten TINYINT(1) NOT NULL DEFAULT 0')
                logger.info('collected_items 表添加 ai_rewritten 列')
        except Exception:
            pass
        if need_modify_to_mediumtext("collected_items", "source_json", "mine_json"):
            logger.info("collected_items: MODIFY source_json/mine_json …")
            try:
                cursor.execute('ALTER TABLE collected_items MODIFY source_json MEDIUMTEXT, MODIFY mine_json MEDIUMTEXT')
                logger.info('collected_items 表 source_json/mine_json 已扩为 MEDIUMTEXT')
            except Exception:
                pass
        else:
            logger.info("collected_items: source_json/mine_json 已是 MEDIUMTEXT，跳过 MODIFY")
        logger.info("collected_items: 检查/添加 last_publish_fail_at 列 …")
        try:
            cursor.execute(
                "SELECT 1 FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'collected_items' AND column_name = 'last_publish_fail_at' LIMIT 1"
            )
            row = cursor.fetchone()
            logger.info("collected_items: last_publish_fail_at 列已存在=%s", row is not None)
            if row is None:
                logger.info("collected_items: 正在添加 last_publish_fail_at 列（表较大时可能需 1～5 分钟，请耐心等待）…")
                try:
                    cursor.execute('ALTER TABLE collected_items ADD COLUMN last_publish_fail_at DATETIME NULL')
                    db.conn.commit()
                    logger.info('collected_items 表已添加 last_publish_fail_at 列')
                except Exception as e:
                    logger.error("collected_items: 添加 last_publish_fail_at 列失败: %s。请手动执行: ALTER TABLE collected_items ADD COLUMN last_publish_fail_at DATETIME NULL;", e)
        except Exception:
            pass
    else:
        try:
            cursor.execute('ALTER TABLE collected_items ADD COLUMN ai_rewritten TINYINT(1) NOT NULL DEFAULT 0')
            logger.info('collected_items 表添加 ai_rewritten 列')
        except Exception:
            pass
        try:
            cursor.execute('ALTER TABLE collected_items MODIFY source_json MEDIUMTEXT, MODIFY mine_json MEDIUMTEXT')
            logger.info('collected_items 表 source_json/mine_json 已扩为 MEDIUMTEXT')
        except Exception:
            pass
        try:
            cursor.execute('ALTER TABLE collected_items ADD COLUMN last_publish_fail_at DATETIME NULL')
            logger.info('collected_items 表添加 last_publish_fail_at 列（发布失败持久化）')
        except Exception:
            pass
    logger.info("collected_items: 索引 idx_collected_items_my_shop_id …")
    ensure_index("collected_items", "idx_collected_items_my_shop_id", "CREATE INDEX idx_collected_items_my_shop_id ON collected_items(my_shop_id(64))")
    logger.info("collected_items: 索引 idx_collected_items_source_shop_id …")
    ensure_index("collected_items", "idx_collected_items_source_shop_id", "CREATE INDEX idx_collected_items_source_shop_id ON collected_items(source_shop_id(64))")
    logger.info("collected_items: 索引 idx_collected_items_source_item_id …")
    ensure_index("collected_items", "idx_collected_items_source_item_id", "CREATE INDEX idx_collected_items_source_item_id ON collected_items(source_item_id(64))")
    logger.info("collected_items: 索引 idx_collected_items_my_item_id …")
    ensure_index("collected_items", "idx_collected_items_my_item_id", "CREATE INDEX idx_collected_items_my_item_id ON collected_items(my_item_id(64))")
    logger.info("collected_items: 索引 idx_collected_items_title …")
    ensure_index("collected_items", "idx_collected_items_title", "CREATE INDEX idx_collected_items_title ON collected_items(title(191))")
    logger.info("collected_items: 索引 idx_collected_items_user_deleted …")
    ensure_index("collected_items", "idx_collected_items_user_deleted", "CREATE INDEX idx_collected_items_user_deleted ON collected_items(user_id, is_deleted)")
    logger.info("collected_items: 索引 idx_collected_items_created_at_id（分页 ORDER BY created_at DESC, id DESC 用）…")
    ensure_index("collected_items", "idx_collected_items_created_at_id", "CREATE INDEX idx_collected_items_created_at_id ON collected_items(created_at, id)")
    logger.info("MySQL 迁移: collected_items 就绪")

    # 1688 采集商品表（支持跨项目共享）
    logger.info("MySQL 迁移: item1688 开始…")
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS item1688 (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        offer_id VARCHAR(64) NOT NULL,
        vendor_id VARCHAR(128),
        vendor_name VARCHAR(255),
        keyword VARCHAR(255),
        search_url TEXT,
        collector_username VARCHAR(128),
        user_id INT UNSIGNED,
        title VARCHAR(512) NOT NULL,
        price VARCHAR(64),
        location VARCHAR(128),
        category_id VARCHAR(64),
        top_category_id VARCHAR(64),
        main_image_url TEXT,
        image_urls_json TEXT,
        video_urls_json TEXT,
        sku_map_json MEDIUMTEXT,
        product_attributes_json TEXT,
        detail_desc TEXT,
        target_my_shop_id VARCHAR(255),
        my_item_id VARCHAR(255),
        publish_status TINYINT DEFAULT 0,
        source_json MEDIUMTEXT,
        sync_version INT DEFAULT 1,
        last_sync_at DATETIME,
        is_shared TINYINT(1) DEFAULT 1,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        is_deleted TINYINT(1) DEFAULT 0,
        last_publish_fail_at DATETIME NULL,
        UNIQUE KEY uq_item1688_offer_id (offer_id),
        INDEX idx_item1688_keyword (keyword(64)),
        INDEX idx_item1688_collector (collector_username),
        INDEX idx_item1688_category (category_id),
        INDEX idx_item1688_publish_status (publish_status),
        INDEX idx_item1688_sync (sync_version, last_sync_at),
        FOREIGN KEY (user_id) REFERENCES users(id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    logger.info("MySQL 迁移: item1688 就绪")

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS my_shop_items (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        my_shop_id VARCHAR(255) NOT NULL,
        item_id VARCHAR(255) NOT NULL,
        title VARCHAR(512),
        price VARCHAR(64),
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        published_at DATETIME NULL,
        UNIQUE KEY uq_shop_item (my_shop_id(64), item_id(191))
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    exec_sql('CREATE INDEX IF NOT EXISTS idx_my_shop_items_my_shop_id ON my_shop_items(my_shop_id(64))')
    logger.info("MySQL 迁移: my_shop_items / publish_record …")

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS publish_record (
        collect_id INT UNSIGNED NOT NULL,
        my_shop_id VARCHAR(255) NOT NULL,
        my_item_id VARCHAR(255) NOT NULL,
        shop_nickname VARCHAR(255),
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (collect_id, my_shop_id(64)),
        FOREIGN KEY (collect_id) REFERENCES collected_items(id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    exec_sql('CREATE INDEX IF NOT EXISTS idx_publish_record_my_shop_id ON publish_record(my_shop_id(64))')
    exec_sql('CREATE INDEX IF NOT EXISTS idx_publish_record_my_item_id ON publish_record(my_item_id(64))')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS my_shop_last_sync (
        my_shop_id VARCHAR(255) NOT NULL PRIMARY KEY,
        item_ids_json MEDIUMTEXT,
        synced_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS push_messages (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        received_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        raw_message MEDIUMTEXT,
        parsed_message MEDIUMTEXT,
        biz_type VARCHAR(64) NOT NULL,
        raw_id INT UNSIGNED,
        cookie_id VARCHAR(255),
        FOREIGN KEY (raw_id) REFERENCES push_messages(id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    if need_modify_to_mediumtext("push_messages", "raw_message", "parsed_message"):
        try:
            cursor.execute('ALTER TABLE push_messages MODIFY raw_message MEDIUMTEXT, MODIFY parsed_message MEDIUMTEXT')
            logger.info('push_messages 表 raw_message/parsed_message 已扩为 MEDIUMTEXT')
        except Exception:
            pass
    exec_sql('CREATE INDEX IF NOT EXISTS idx_push_messages_biz_type ON push_messages(biz_type(32))')
    exec_sql('CREATE INDEX IF NOT EXISTS idx_push_messages_received_at ON push_messages(received_at)')
    exec_sql('CREATE INDEX IF NOT EXISTS idx_push_messages_raw_id ON push_messages(raw_id)')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS relay_session_cache (
        my_item_id VARCHAR(255) PRIMARY KEY,
        customer_id VARCHAR(255) NOT NULL,
        customer_chat_id VARCHAR(255) NOT NULL,
        updated_at DOUBLE NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    exec_sql('CREATE INDEX IF NOT EXISTS idx_relay_session_cache_updated ON relay_session_cache(updated_at)')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS relay_binding (
        customer_uid VARCHAR(191) NOT NULL,
        my_item_id VARCHAR(191) NOT NULL,
        source_item_id VARCHAR(191) NOT NULL,
        source_shop_id VARCHAR(191) NOT NULL,
        customer_chat_id VARCHAR(255) NOT NULL DEFAULT '',
        updated_at DOUBLE NOT NULL,
        PRIMARY KEY (customer_uid, my_item_id, source_item_id, source_shop_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    exec_sql('CREATE INDEX IF NOT EXISTS idx_relay_binding_source ON relay_binding(source_shop_id(64), source_item_id(64))')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS amap_poi_cache (
        keyword VARCHAR(255) PRIMARY KEY,
        result_json TEXT NOT NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS collect_task_queue (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        keyword VARCHAR(255) NOT NULL,
        max_pages INT NOT NULL DEFAULT 1,
        pause_sec INT NOT NULL DEFAULT 20,
        pause_sec_max INT,
        pause_every_items INT DEFAULT 30,
        filter_condition TEXT,
        status VARCHAR(32) NOT NULL DEFAULT 'pending',
        sort_order INT NOT NULL DEFAULT 0,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    exec_sql('CREATE INDEX IF NOT EXISTS idx_collect_task_queue_status ON collect_task_queue(status(32))')

    # 1688 采集任务队列（持久化，重启后恢复；列表显示采集人）
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS collect_1688_tasks (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        keyword VARCHAR(255) NOT NULL,
        search_url TEXT,
        collector_username VARCHAR(128) NOT NULL DEFAULT '',
        max_pages INT NOT NULL DEFAULT 1,
        pause_every VARCHAR(32) NOT NULL DEFAULT '30',
        pause VARCHAR(32) NOT NULL DEFAULT '30-40',
        status VARCHAR(32) NOT NULL DEFAULT 'pending',
        edge_publish VARCHAR(255) NOT NULL DEFAULT '',
        filter_condition TEXT,
        created_at VARCHAR(32) NOT NULL DEFAULT ''
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    ensure_index('collect_1688_tasks', 'idx_collect_1688_tasks_status', 'CREATE INDEX idx_collect_1688_tasks_status ON collect_1688_tasks(status(32))')

    # 1688 待发认领：B 账号采集时发现 A 已采过（去重），不重复入库，但把该条加入 B 的待发列表
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS item1688_pending_claims (
        item1688_id INT UNSIGNED NOT NULL,
        collector_username VARCHAR(128) NOT NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (item1688_id, collector_username)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    # 卖出订单缓存：按 user_key（cookie unb）分桶，仅点击「同步订单」时从 API 拉取并写入
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS sell_orders (
        user_key VARCHAR(255) NOT NULL,
        order_id VARCHAR(64) NOT NULL,
        trade_time_str VARCHAR(64),
        item_id VARCHAR(64),
        shop_name VARCHAR(255),
        title VARCHAR(512),
        source_item_id VARCHAR(64),
        amount VARCHAR(32),
        pay_status_str VARCHAR(128),
        receiver_address VARCHAR(512),
        receiver_phone VARCHAR(64),
        receiver_name VARCHAR(128),
        order_json TEXT,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        PRIMARY KEY (user_key(64), order_id(64))
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    exec_sql('CREATE INDEX IF NOT EXISTS idx_sell_orders_user_key ON sell_orders(user_key(64))')

    # 已买商品缓存：按 user_key（cookie unb）分桶，仅点击「同步」时从 mtop.idle.web.trade.bought.list 拉取并写入
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS bought_orders (
        user_key VARCHAR(255) NOT NULL,
        order_id VARCHAR(64) NOT NULL,
        trade_time_str VARCHAR(64),
        item_id VARCHAR(64),
        shop_name VARCHAR(255),
        title VARCHAR(512),
        source_item_id VARCHAR(64),
        amount VARCHAR(32),
        pay_status_str VARCHAR(128),
        receiver_address VARCHAR(512),
        receiver_phone VARCHAR(64),
        receiver_name VARCHAR(128),
        order_json TEXT,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        PRIMARY KEY (user_key(64), order_id(64))
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    exec_sql('CREATE INDEX IF NOT EXISTS idx_bought_orders_user_key ON bought_orders(user_key(64))')

    # 默认系统设置
    exec_sql(
        "INSERT IGNORE INTO system_settings (`key`, value, description) VALUES ('theme_color', 'blue', '主题颜色')"
    )

    # 默认 admin 用户（占位符用 ?，_execute_sql 会转为 %s），角色为 super_admin
    exec_sql('SELECT COUNT(*) FROM users WHERE username = ?', ('admin',))
    if cursor.fetchone()[0] == 0:
        default_password_hash = hashlib.sha256('admin123'.encode()).hexdigest()
        exec_sql(
            'INSERT INTO users (username, email, password_hash, role, parent_user_id) VALUES (?, ?, ?, ?, ?)',
            ('admin', 'admin@localhost', default_password_hash, 'super_admin', None),
        )
        logger.info('创建默认 admin 用户（super_admin），密码: admin123')
    try:
        cursor.execute("UPDATE users SET role = 'super_admin' WHERE username = 'admin' AND (role IS NULL OR role = '' OR role = 'user')")
        if cursor.rowcount > 0:
            logger.info('已将已有 admin 用户设为 super_admin')
    except Exception:
        pass

    # 计数缓存表：存全部/待发/失败/已发(按店铺) 等，避免每次 COUNT(*) 大表
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS count_stats (
        stat_key VARCHAR(64) NOT NULL,
        scope VARCHAR(128) NOT NULL DEFAULT '',
        stat_value INT NOT NULL DEFAULT 0,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        PRIMARY KEY (stat_key(64), scope(128))
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    logger.info('MySQL 迁移: count_stats 表已就绪')

    # 登录态：当前设备对应的登录用户（原 current_user.json 进库）
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS user_sessions (
        device_identifier VARCHAR(64) NOT NULL PRIMARY KEY,
        user_id INT UNSIGNED NOT NULL,
        username VARCHAR(64) NOT NULL,
        role VARCHAR(32),
        parent_user_id INT UNSIGNED NULL,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    logger.info('MySQL 迁移: user_sessions 表已就绪')

    # 发布失败原因：fail_key 为 "id=123" 或 source_item_id，与 last_publish_fail_at 配套
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS publish_fail_reasons (
        fail_key VARCHAR(255) NOT NULL PRIMARY KEY,
        reason TEXT NOT NULL,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    logger.info('MySQL 迁移: publish_fail_reasons 表已就绪')

    # 自定义分类：商品管理「自定义分类」列，scope=collected 时 scope_key=采集id；scope=shop_item 时 scope_key=my_shop_id|item_id
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS item_custom_category (
        scope VARCHAR(32) NOT NULL,
        scope_key VARCHAR(255) NOT NULL,
        category_name VARCHAR(128) NOT NULL DEFAULT '',
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        PRIMARY KEY (scope(32), scope_key(191))
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    logger.info('MySQL 迁移: item_custom_category 表已就绪')

    # 自定义分类树：一级/二级分类定义，供「管理分类」对话框创建/删除/改名
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS custom_category_tree (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        parent_id INT UNSIGNED NOT NULL DEFAULT 0,
        name VARCHAR(128) NOT NULL,
        sort_order INT NOT NULL DEFAULT 0,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        KEY idx_parent (parent_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    logger.info('MySQL 迁移: custom_category_tree 表已就绪')

    # 详情拉取记录：每拉取一次记一条，用于算真实浏览量
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS detail_pull_records (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        item_id VARCHAR(128) NOT NULL,
        pulled_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        KEY idx_dpr_item_id (item_id(64))
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    logger.info('MySQL 迁移: detail_pull_records 表已就绪')

    # 商品详情缓存：浏览量/已售/想要/收藏/数量（原 item_detail_cache.json 进库）
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS item_detail_cache (
        item_id VARCHAR(128) NOT NULL PRIMARY KEY,
        browse_cnt INT,
        sold_cnt INT,
        want_cnt INT,
        collect_cnt INT,
        quantity INT,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    logger.info('MySQL 迁移: item_detail_cache 表已就绪')

    # IM：uid 与用户标签绑定（原 uid_bindings.json 进库），按 user_id 隔离
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS im_uid_bindings (
        user_id INT UNSIGNED NOT NULL,
        uid VARCHAR(128) NOT NULL,
        label VARCHAR(64) NOT NULL DEFAULT '',
        custom_name VARCHAR(128),
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, uid(64)),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    ensure_index("im_uid_bindings", "idx_im_uid_bindings_user_id", "CREATE INDEX idx_im_uid_bindings_user_id ON im_uid_bindings(user_id)")
    logger.info('MySQL 迁移: im_uid_bindings 表已就绪')

    # IM：各标签页用户昵称/头像缓存（原 user_N/user_info.json 进库）
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS im_user_cache (
        user_id INT UNSIGNED NOT NULL,
        sync_key VARCHAR(64) NOT NULL DEFAULT 'tab_0',
        uid VARCHAR(128),
        nickname VARCHAR(255),
        avatar_url VARCHAR(512),
        extra_json TEXT,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, sync_key(64)),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    logger.info('MySQL 迁移: im_user_cache 表已就绪')

    # IM 客户主表：聚合、分类、昵称、头像、对方 IP、来源；customer_extra_json 存推送中其余客户信息供自建 IM 还原
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS im_customers (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        user_id INT UNSIGNED NOT NULL,
        customer_uid VARCHAR(128) NOT NULL,
        nickname VARCHAR(255),
        avatar_url VARCHAR(512),
        last_ip VARCHAR(64),
        source VARCHAR(128),
        tags VARCHAR(512),
        customer_extra_json TEXT,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        UNIQUE KEY uq_user_customer (user_id, customer_uid(64)),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    ensure_index("im_customers", "idx_im_customers_user_id", "CREATE INDEX idx_im_customers_user_id ON im_customers(user_id)")
    ensure_index("im_customers", "idx_im_customers_updated_at", "CREATE INDEX idx_im_customers_updated_at ON im_customers(updated_at)")
    logger.info('MySQL 迁移: im_customers 表已就绪')

    # im_customers 客户扩展信息列（供自建 IM 还原用户信息）
    if db.use_mysql:
        try:
            cursor.execute(
                "SELECT 1 FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'im_customers' AND column_name = 'customer_extra_json' LIMIT 1"
            )
            if cursor.fetchone() is None:
                logger.info("im_customers: 添加 customer_extra_json 列…")
                cursor.execute("ALTER TABLE im_customers ADD COLUMN customer_extra_json TEXT")
                db.conn.commit()
                logger.info("im_customers 已添加 customer_extra_json 列")
        except Exception as e:
            logger.warning("im_customers 添加 customer_extra_json 列失败: %s", e)

    # im_customers user.page.head 建档列（mtop.idle.web.user.page.head 完整建档）
    _page_head_columns = [
        ("encrypted_user_id", "VARCHAR(256)"),
        ("ip_location", "VARCHAR(128)"),
        ("introduction", "TEXT"),
        ("followers", "VARCHAR(32)"),
        ("following", "VARCHAR(32)"),
        ("follow_status", "VARCHAR(16)"),
        ("attention_privacy_protected", "VARCHAR(16)"),
        ("page_head_json", "MEDIUMTEXT"),
    ]
    if db.use_mysql:
        for col_name, col_type in _page_head_columns:
            try:
                cursor.execute(
                    "SELECT 1 FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'im_customers' AND column_name = %s LIMIT 1",
                    (col_name,)
                )
                if cursor.fetchone() is None:
                    logger.info("im_customers: 添加 %s 列…", col_name)
                    cursor.execute("ALTER TABLE im_customers ADD COLUMN " + col_name + " " + col_type)
                    db.conn.commit()
                    logger.info("im_customers 已添加 %s 列", col_name)
            except Exception as e:
                logger.warning("im_customers 添加 %s 列失败: %s", col_name, e)

    # IM 会话表：与某客户在某店铺下的对话（cid/item_id/reminder_url 供后续主动回话用）
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS im_sessions (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        user_id INT UNSIGNED NOT NULL,
        customer_id INT UNSIGNED NOT NULL,
        cookie_id VARCHAR(255) NOT NULL DEFAULT '',
        my_shop_id VARCHAR(128) NOT NULL DEFAULT '',
        cid VARCHAR(128) NOT NULL DEFAULT '',
        item_id VARCHAR(64) NOT NULL DEFAULT '',
        reminder_url VARCHAR(512) NOT NULL DEFAULT '',
        last_message_at DATETIME,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        UNIQUE KEY uq_user_customer_shop (user_id, customer_id, my_shop_id(64)),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (customer_id) REFERENCES im_customers(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    ensure_index("im_sessions", "idx_im_sessions_user_id", "CREATE INDEX idx_im_sessions_user_id ON im_sessions(user_id)")
    ensure_index("im_sessions", "idx_im_sessions_customer_id", "CREATE INDEX idx_im_sessions_customer_id ON im_sessions(customer_id)")
    ensure_index("im_sessions", "idx_im_sessions_last_message_at", "CREATE INDEX idx_im_sessions_last_message_at ON im_sessions(last_message_at)")
    logger.info('MySQL 迁移: im_sessions 表已就绪')

    # im_sessions 回话条件列（cid/item_id/reminder_url）：老库加列
    if db.use_mysql:
        for col, defn in [
            ("cid", "ADD COLUMN cid VARCHAR(128) NOT NULL DEFAULT '' AFTER my_shop_id"),
            ("item_id", "ADD COLUMN item_id VARCHAR(64) NOT NULL DEFAULT '' AFTER cid"),
            ("reminder_url", "ADD COLUMN reminder_url VARCHAR(512) NOT NULL DEFAULT '' AFTER item_id"),
        ]:
            try:
                cursor.execute(
                    "SELECT 1 FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'im_sessions' AND column_name = %s LIMIT 1",
                    (col,)
                )
                if cursor.fetchone() is None:
                    logger.info("im_sessions: 添加 %s 列…", col)
                    cursor.execute("ALTER TABLE im_sessions " + defn)
                    db.conn.commit()
                    logger.info("im_sessions 已添加 %s 列", col)
            except Exception as e:
                logger.warning("im_sessions 添加 %s 列失败: %s", col, e)

    # IM 消息表：聊天来回记录（对方发的 + 我们发的）
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS im_messages (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        session_id INT UNSIGNED NOT NULL,
        direction TINYINT NOT NULL DEFAULT 0,
        content TEXT,
        msg_type VARCHAR(32) DEFAULT 'text',
        remote_msg_id VARCHAR(128),
        client_ip VARCHAR(64),
        read_by_self TINYINT NOT NULL DEFAULT 0,
        read_by_peer TINYINT NOT NULL DEFAULT 0,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (session_id) REFERENCES im_sessions(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    ensure_index("im_messages", "idx_im_messages_session_id", "CREATE INDEX idx_im_messages_session_id ON im_messages(session_id)")
    ensure_index("im_messages", "idx_im_messages_created_at", "CREATE INDEX idx_im_messages_created_at ON im_messages(created_at)")
    ensure_index("im_messages", "idx_im_messages_remote_msg_id", "CREATE INDEX idx_im_messages_remote_msg_id ON im_messages(session_id, remote_msg_id(64))")
    logger.info('MySQL 迁移: im_messages 表已就绪')

    # im_messages 已读列（v6）：老库加列
    if db.use_mysql:
        try:
            cursor.execute(
                "SELECT 1 FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'im_messages' AND column_name = 'read_by_self' LIMIT 1"
            )
            if cursor.fetchone() is None:
                logger.info("im_messages: 添加 read_by_self, read_by_peer 列…")
                cursor.execute("ALTER TABLE im_messages ADD COLUMN read_by_self TINYINT NOT NULL DEFAULT 0")
                cursor.execute("ALTER TABLE im_messages ADD COLUMN read_by_peer TINYINT NOT NULL DEFAULT 0")
                db.conn.commit()
                logger.info("im_messages 已添加已读列")
        except Exception as e:
            logger.warning("im_messages 添加已读列失败: %s", e)

    # shops 表 unb 全局唯一（v6）：同 unb 只能一条，后写入覆盖
    if db.use_mysql:
        try:
            cursor.execute(
                "SELECT 1 FROM information_schema.statistics WHERE table_schema = DATABASE() AND table_name = 'shops' AND index_name = 'uq_shops_unb' LIMIT 1"
            )
            if cursor.fetchone() is None:
                logger.info("shops: 添加 unb 唯一约束…")
                cursor.execute("ALTER TABLE shops ADD UNIQUE KEY uq_shops_unb (unb(255))")
                db.conn.commit()
                logger.info("shops 表 unb 唯一约束已添加")
        except Exception as e:
            logger.warning("shops 添加 unb 唯一约束失败（请先删除重复 unb 记录）: %s", e)

    # 数据分析在售/已下架快照表（v7）：按店铺、分析类型、分析时间存储，便于次日对比
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS analytics_snapshots (
            id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            my_shop_id VARCHAR(64) NOT NULL,
            analysis_type VARCHAR(20) NOT NULL,
            analysis_time_utc DATETIME NOT NULL,
            items_json LONGTEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_analytics_shop_type_time (my_shop_id(64), analysis_type(20), analysis_time_utc)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    db.conn.commit()
    logger.info('MySQL 迁移: analytics_snapshots 表已就绪')

    # 应用版本发布表（v8）：版本列表，每版本可设强制升级或仅提示下载
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS app_versions (
            id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            version VARCHAR(32) NOT NULL,
            download_url VARCHAR(1024) NOT NULL DEFAULT '',
            force_upgrade TINYINT(1) NOT NULL DEFAULT 0,
            description VARCHAR(255) NULL DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE KEY uq_version (version)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    db.conn.commit()
    logger.info('MySQL 迁移: app_versions 表已就绪')

    # AI 客服知识库与产品库（v9）：整体/分类/商品提示词、分类知识条目、分类-商品关联
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS ai_kb_global_prompt (
            id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            user_id INT UNSIGNED NOT NULL,
            cookie_id VARCHAR(255) NOT NULL DEFAULT '',
            prompt_text MEDIUMTEXT NOT NULL DEFAULT '',
            version INT UNSIGNED NOT NULL DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            UNIQUE KEY uq_user_cookie (user_id, cookie_id(64))
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    db.conn.commit()
    logger.info('MySQL 迁移: ai_kb_global_prompt 表已就绪')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS ai_kb_category_prompt (
            id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            user_id INT UNSIGNED NOT NULL,
            category_id INT UNSIGNED NOT NULL,
            prompt_text MEDIUMTEXT NOT NULL DEFAULT '',
            version INT UNSIGNED NOT NULL DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            UNIQUE KEY uq_user_category (user_id, category_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    db.conn.commit()
    logger.info('MySQL 迁移: ai_kb_category_prompt 表已就绪')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS ai_kb_entries (
            id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            user_id INT UNSIGNED NOT NULL,
            category_id INT UNSIGNED NOT NULL,
            title VARCHAR(255) NOT NULL DEFAULT '',
            content MEDIUMTEXT NOT NULL DEFAULT '',
            keywords VARCHAR(512) NULL DEFAULT NULL,
            sort_order INT NOT NULL DEFAULT 0,
            source_type VARCHAR(32) NOT NULL DEFAULT 'manual',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            KEY idx_user_category (user_id, category_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    db.conn.commit()
    logger.info('MySQL 迁移: ai_kb_entries 表已就绪')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS ai_kb_item_prompt (
            id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            user_id INT UNSIGNED NOT NULL,
            cookie_id VARCHAR(255) NOT NULL,
            item_id VARCHAR(128) NOT NULL,
            prompt_text MEDIUMTEXT NOT NULL DEFAULT '',
            version INT UNSIGNED NOT NULL DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            UNIQUE KEY uq_user_cookie_item (user_id, cookie_id(64), item_id(64))
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    db.conn.commit()
    logger.info('MySQL 迁移: ai_kb_item_prompt 表已就绪')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS ai_category_item (
            id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            user_id INT UNSIGNED NOT NULL,
            category_id INT UNSIGNED NOT NULL,
            cookie_id VARCHAR(255) NOT NULL,
            item_id VARCHAR(128) NOT NULL,
            sort_order INT NOT NULL DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE KEY uq_user_category_cookie_item (user_id, category_id, cookie_id(64), item_id(64))
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    db.conn.commit()
    logger.info('MySQL 迁移: ai_category_item 表已就绪')

    if db.use_mysql:
        cursor.execute("DELETE FROM schema_version")
        cursor.execute("INSERT INTO schema_version (version) VALUES (%s)", (SCHEMA_VERSION,))
    db.conn.commit()
    cursor.close()
    logger.info('MySQL 建表与初始数据完成')
    if db.use_mysql:
        _ver = _get_local_version_for_migration()
        _save_db_schema_version_applied(db, _ver)
        logger.info("迁库完成，数据库已执行版本已更新为 {}", _ver)
    ensure_ai_customer_category_seed(db)
