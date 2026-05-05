# -*- coding: utf-8 -*-
"""
数据看板（dashboard）MySQL 缓存层。

职责：
  1. 建表（7 张）：活跃店铺、同步日志、任务队列、orders、sales、stocks、funnel_daily
  2. 任务队列：入队 / 抢锁 / 完成 / 失败重试（含多客户端协同）
  3. 数据 UPSERT：orders/sales/stocks/funnel_daily
  4. 查询：供看板 handler 使用
  5. 清理：90 天滚动 + 7 天未访问停拉

使用连接池：复用 wb_db.get_pooled_conn()。
"""
from __future__ import annotations

import datetime
import json
import os
import threading
import uuid
from typing import Any

try:
    import wb_db as _wb_db
except ImportError:
    from wb import wb_db as _wb_db


# ===== 常量 =====

TBL_SHOPS_ACTIVE = "wb_dashboard_shops_active"
TBL_FETCH_LOG = "wb_dashboard_fetch_log"
TBL_TASK_QUEUE = "wb_dashboard_task_queue"
TBL_ORDERS = "wb_dashboard_orders"
TBL_SALES = "wb_dashboard_sales"
TBL_STOCKS = "wb_dashboard_stocks"
TBL_FUNNEL_DAILY = "wb_dashboard_funnel_daily"

ENDPOINTS = ("orders", "sales", "stocks", "funnel_daily")

RETENTION_DAYS = 90
ACTIVE_SHOP_EXPIRY_DAYS = 7

# 4 定点（小时, 分钟）
SCHEDULED_SLOTS = [(6, 0), (12, 0), (18, 0), (23, 30)]

TASK_PRIORITY_MANUAL = 1
TASK_PRIORITY_NORMAL = 2
TASK_PRIORITY_BACKFILL = 3

TASK_STATE_PENDING = 0
TASK_STATE_RUNNING = 1
TASK_STATE_DONE = 2
TASK_STATE_FAILED = 3  # 永久失败（达最大重试次数后）

LOCK_STALE_MIN = 5  # worker 抢锁后 5 分钟未完成视为崩溃，可被别人抢


# ===== Schema =====

_SCHEMA_STATEMENTS = [
    f"""
    CREATE TABLE IF NOT EXISTS `{TBL_SHOPS_ACTIVE}` (
      `seller_sid` VARCHAR(64) NOT NULL,
      `user_id` BIGINT NOT NULL,
      `last_access_at` DATETIME NOT NULL,
      `backfill_pending` TINYINT NOT NULL DEFAULT 1,
      `shop_unavailable` TINYINT NOT NULL DEFAULT 0,
      `unavailable_reason` VARCHAR(255) DEFAULT NULL,
      `created_at` DATETIME NOT NULL,
      `updated_at` DATETIME NOT NULL,
      PRIMARY KEY (`seller_sid`, `user_id`),
      KEY `idx_last_access` (`last_access_at`),
      KEY `idx_sid` (`seller_sid`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='看板：活跃店铺注册表';
    """,
    f"""
    CREATE TABLE IF NOT EXISTS `{TBL_FETCH_LOG}` (
      `seller_sid` VARCHAR(64) NOT NULL,
      `endpoint` VARCHAR(32) NOT NULL,
      `last_success_at` DATETIME DEFAULT NULL,
      `last_change_cursor` VARCHAR(64) DEFAULT NULL,
      `last_error` TEXT,
      `last_attempt_at` DATETIME DEFAULT NULL,
      `retry_count` INT NOT NULL DEFAULT 0,
      `locked_by` VARCHAR(64) DEFAULT NULL,
      `locked_at` DATETIME DEFAULT NULL,
      `updated_at` DATETIME NOT NULL,
      PRIMARY KEY (`seller_sid`, `endpoint`),
      KEY `idx_sid` (`seller_sid`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='看板：每店每端点的同步日志';
    """,
    f"""
    CREATE TABLE IF NOT EXISTS `{TBL_TASK_QUEUE}` (
      `id` BIGINT AUTO_INCREMENT PRIMARY KEY,
      `seller_sid` VARCHAR(64) NOT NULL,
      `endpoint` VARCHAR(32) NOT NULL,
      `payload` TEXT,
      `priority` TINYINT NOT NULL DEFAULT 2,
      `scheduled_at` DATETIME NOT NULL,
      `locked_by` VARCHAR(64) DEFAULT NULL,
      `locked_at` DATETIME DEFAULT NULL,
      `state` TINYINT NOT NULL DEFAULT 0,
      `retry_count` INT NOT NULL DEFAULT 0,
      `last_error` TEXT,
      `created_at` DATETIME NOT NULL,
      `completed_at` DATETIME DEFAULT NULL,
      `dedup_key` VARCHAR(160) DEFAULT NULL,
      KEY `idx_pick` (`state`, `scheduled_at`, `priority`),
      KEY `idx_sid_ep` (`seller_sid`, `endpoint`, `state`),
      UNIQUE KEY `uq_dedup` (`dedup_key`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='看板：任务队列（定时+手动+回填，dedup_key 多客户端去重）';
    """,
    f"""
    CREATE TABLE IF NOT EXISTS `{TBL_ORDERS}` (
      `seller_sid` VARCHAR(64) NOT NULL,
      `srid` VARCHAR(96) NOT NULL,
      `date` DATE NOT NULL,
      `order_at` DATETIME DEFAULT NULL,
      `last_change_at` DATETIME DEFAULT NULL,
      `nm_id` BIGINT DEFAULT NULL,
      `brand` VARCHAR(255) DEFAULT NULL,
      `subject` VARCHAR(255) DEFAULT NULL,
      `supplier_article` VARCHAR(128) DEFAULT NULL,
      `barcode` VARCHAR(64) DEFAULT NULL,
      `price_with_disc` DECIMAL(14,2) DEFAULT NULL,
      `finished_price` DECIMAL(14,2) DEFAULT NULL,
      `total_price` DECIMAL(14,2) DEFAULT NULL,
      `discount_percent` INT DEFAULT NULL,
      `is_cancel` TINYINT NOT NULL DEFAULT 0,
      `warehouse_name` VARCHAR(255) DEFAULT NULL,
      `oblast_okrug_name` VARCHAR(255) DEFAULT NULL,
      `country_name` VARCHAR(128) DEFAULT NULL,
      `category` VARCHAR(128) DEFAULT NULL,
      `synced_at` DATETIME NOT NULL,
      PRIMARY KEY (`seller_sid`, `srid`),
      KEY `idx_date` (`seller_sid`, `date`),
      KEY `idx_nm` (`seller_sid`, `nm_id`, `date`),
      KEY `idx_change` (`seller_sid`, `last_change_at`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='看板：订单流水（90 天滚动）';
    """,
    f"""
    CREATE TABLE IF NOT EXISTS `{TBL_SALES}` (
      `seller_sid` VARCHAR(64) NOT NULL,
      `sale_id` VARCHAR(64) NOT NULL,
      `date` DATE NOT NULL,
      `sale_at` DATETIME DEFAULT NULL,
      `last_change_at` DATETIME DEFAULT NULL,
      `nm_id` BIGINT DEFAULT NULL,
      `brand` VARCHAR(255) DEFAULT NULL,
      `subject` VARCHAR(255) DEFAULT NULL,
      `supplier_article` VARCHAR(128) DEFAULT NULL,
      `barcode` VARCHAR(64) DEFAULT NULL,
      `for_pay` DECIMAL(14,2) DEFAULT NULL,
      `price_with_disc` DECIMAL(14,2) DEFAULT NULL,
      `finished_price` DECIMAL(14,2) DEFAULT NULL,
      `is_storno` TINYINT NOT NULL DEFAULT 0,
      `is_return` TINYINT NOT NULL DEFAULT 0,
      `warehouse_name` VARCHAR(255) DEFAULT NULL,
      `oblast_okrug_name` VARCHAR(255) DEFAULT NULL,
      `country_name` VARCHAR(128) DEFAULT NULL,
      `synced_at` DATETIME NOT NULL,
      PRIMARY KEY (`seller_sid`, `sale_id`),
      KEY `idx_date` (`seller_sid`, `date`),
      KEY `idx_nm` (`seller_sid`, `nm_id`, `date`),
      KEY `idx_change` (`seller_sid`, `last_change_at`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='看板：销售流水（90 天滚动）';
    """,
    f"""
    CREATE TABLE IF NOT EXISTS `{TBL_STOCKS}` (
      `seller_sid` VARCHAR(64) NOT NULL,
      `nm_id` BIGINT NOT NULL,
      `warehouse_name` VARCHAR(255) NOT NULL,
      `barcode` VARCHAR(64) NOT NULL DEFAULT '',
      `brand` VARCHAR(255) DEFAULT NULL,
      `subject` VARCHAR(255) DEFAULT NULL,
      `tech_size` VARCHAR(64) DEFAULT NULL,
      `category` VARCHAR(128) DEFAULT NULL,
      `supplier_article` VARCHAR(128) DEFAULT NULL,
      `quantity` INT DEFAULT NULL,
      `in_way_to_client` INT DEFAULT NULL,
      `in_way_from_client` INT DEFAULT NULL,
      `quantity_full` INT DEFAULT NULL,
      `price` DECIMAL(14,2) DEFAULT NULL,
      `discount` DECIMAL(14,2) DEFAULT NULL,
      `last_change_at` DATETIME DEFAULT NULL,
      `synced_at` DATETIME NOT NULL,
      PRIMARY KEY (`seller_sid`, `nm_id`, `warehouse_name`, `barcode`),
      KEY `idx_sid` (`seller_sid`, `synced_at`),
      KEY `idx_wh` (`seller_sid`, `warehouse_name`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='看板：库存快照（覆盖式）';
    """,
    f"""
    CREATE TABLE IF NOT EXISTS `{TBL_FUNNEL_DAILY}` (
      `seller_sid` VARCHAR(64) NOT NULL,
      `date` DATE NOT NULL,
      `nm_id` BIGINT NOT NULL,
      `imt_id` BIGINT DEFAULT NULL,
      `subject_id` BIGINT DEFAULT NULL,
      `subject_name` VARCHAR(255) DEFAULT NULL,
      `brand` VARCHAR(255) DEFAULT NULL,
      `title` VARCHAR(500) DEFAULT NULL,
      `open_count` BIGINT NOT NULL DEFAULT 0,
      `cart_count` BIGINT NOT NULL DEFAULT 0,
      `order_count` BIGINT NOT NULL DEFAULT 0,
      `order_sum` DECIMAL(18,2) NOT NULL DEFAULT 0,
      `buyout_count` BIGINT NOT NULL DEFAULT 0,
      `buyout_sum` DECIMAL(18,2) NOT NULL DEFAULT 0,
      `cancel_count` BIGINT NOT NULL DEFAULT 0,
      `cancel_sum` DECIMAL(18,2) NOT NULL DEFAULT 0,
      `add_to_wishlist` BIGINT NOT NULL DEFAULT 0,
      `avg_price` DECIMAL(14,2) NOT NULL DEFAULT 0,
      `synced_at` DATETIME NOT NULL,
      PRIMARY KEY (`seller_sid`, `date`, `nm_id`),
      KEY `idx_date` (`seller_sid`, `date`),
      KEY `idx_subj` (`seller_sid`, `subject_id`, `date`),
      KEY `idx_brand` (`seller_sid`, `brand`(64), `date`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='看板：每日 funnel KPI（90 天滚动）';
    """,
]


_schema_ready = False
_schema_lock = threading.Lock()


def _get_conn():
    return _wb_db.get_pooled_conn()


def _migrate_task_queue_dedup_key(conn) -> None:
    """把已存在的 task_queue 表迁到含 dedup_key 列 + 唯一索引。幂等。"""
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT 1 FROM information_schema.columns
                WHERE table_schema=DATABASE() AND table_name=%s AND column_name='dedup_key'
                """,
                (TBL_TASK_QUEUE,),
            )
            has_col = cur.fetchone() is not None
            if not has_col:
                cur.execute(
                    f"ALTER TABLE `{TBL_TASK_QUEUE}` ADD COLUMN `dedup_key` VARCHAR(160) DEFAULT NULL"
                )
                print(f"[wb_dashboard_db] ALTER {TBL_TASK_QUEUE} ADD dedup_key", flush=True)
            cur.execute(
                """
                SELECT 1 FROM information_schema.statistics
                WHERE table_schema=DATABASE() AND table_name=%s AND index_name='uq_dedup' LIMIT 1
                """,
                (TBL_TASK_QUEUE,),
            )
            has_idx = cur.fetchone() is not None
            if not has_idx:
                # 旧表里可能已有 dedup_key=NULL 的重复行——MySQL UNIQUE 允许多个 NULL，所以安全
                cur.execute(
                    f"ALTER TABLE `{TBL_TASK_QUEUE}` ADD UNIQUE KEY `uq_dedup` (`dedup_key`)"
                )
                print(f"[wb_dashboard_db] ALTER {TBL_TASK_QUEUE} ADD UNIQUE uq_dedup", flush=True)
        conn.commit()
    except Exception as e:
        print(f"[wb_dashboard_db] _migrate_task_queue_dedup_key: {e}", flush=True)


def ensure_schema() -> bool:
    """进程生命周期内只建一次。失败不抛，打印日志返回 False。"""
    global _schema_ready
    if _schema_ready:
        return True
    with _schema_lock:
        if _schema_ready:
            return True
        conn = _get_conn()
        if not conn:
            print("[wb_dashboard_db] ensure_schema: 无法获取 MySQL 连接（未配置？）", flush=True)
            return False
        try:
            with conn.cursor() as cur:
                for stmt in _SCHEMA_STATEMENTS:
                    s = stmt.strip()
                    if s:
                        cur.execute(s)
            conn.commit()
            # 旧表迁移：补 dedup_key + uq_dedup
            _migrate_task_queue_dedup_key(conn)
            _schema_ready = True
            print("[wb_dashboard_db] ensure_schema: 7 张表就绪 (dedup_key 已就位)", flush=True)
            return True
        except Exception as e:
            print(f"[wb_dashboard_db] ensure_schema 失败: {e}", flush=True)
            return False
        finally:
            try:
                conn.close()
            except Exception:
                pass


# ===== Client ID（多客户端协同用） =====

_CLIENT_ID_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "client_id.txt")
_client_id_cache: str | None = None


def get_client_id() -> str:
    """本客户端唯一 UUID。首次生成写入 wb/client_id.txt，以后复用。"""
    global _client_id_cache
    if _client_id_cache:
        return _client_id_cache
    try:
        if os.path.isfile(_CLIENT_ID_FILE):
            with open(_CLIENT_ID_FILE, "r", encoding="utf-8") as f:
                v = f.read().strip()
            if v:
                _client_id_cache = v
                return v
    except Exception:
        pass
    v = str(uuid.uuid4())
    try:
        with open(_CLIENT_ID_FILE, "w", encoding="utf-8") as f:
            f.write(v)
    except Exception:
        pass
    _client_id_cache = v
    return v


def _now() -> datetime.datetime:
    return datetime.datetime.now()


# ===== 活跃店铺 =====

def register_active_shop(seller_sid: str, user_id: int) -> bool:
    """用户打开看板时调用：upsert 本店铺为活跃，并确保 fetch_log 4 行存在。"""
    sid = (seller_sid or "").strip()
    if not sid or not user_id:
        return False
    if not ensure_schema():
        return False
    conn = _get_conn()
    if not conn:
        return False
    try:
        now = _now()
        with conn.cursor() as cur:
            # 冷启动：若该 sid 从未记录过，backfill_pending=1；否则保持原值
            cur.execute(
                f"SELECT 1 FROM `{TBL_SHOPS_ACTIVE}` WHERE `seller_sid`=%s LIMIT 1",
                (sid,),
            )
            is_new_sid = cur.fetchone() is None
            cur.execute(
                f"""
                INSERT INTO `{TBL_SHOPS_ACTIVE}`
                  (`seller_sid`,`user_id`,`last_access_at`,`backfill_pending`,
                   `shop_unavailable`,`unavailable_reason`,`created_at`,`updated_at`)
                VALUES (%s,%s,%s,%s,0,NULL,%s,%s)
                ON DUPLICATE KEY UPDATE
                  `last_access_at`=VALUES(`last_access_at`),
                  `shop_unavailable`=0,
                  `unavailable_reason`=NULL,
                  `updated_at`=VALUES(`updated_at`)
                """,
                (sid, int(user_id), now, 1 if is_new_sid else 0, now, now),
            )
            # 确保 4 个端点的 fetch_log 行存在（UPSERT 0 值）
            for ep in ENDPOINTS:
                cur.execute(
                    f"""
                    INSERT IGNORE INTO `{TBL_FETCH_LOG}`
                      (`seller_sid`,`endpoint`,`updated_at`)
                    VALUES (%s,%s,%s)
                    """,
                    (sid, ep, now),
                )
        conn.commit()
        return True
    except Exception as e:
        print(f"[wb_dashboard_db] register_active_shop: {e}", flush=True)
        return False
    finally:
        try:
            conn.close()
        except Exception:
            pass


def register_all_user_shops(user_id: int, include_all: bool = False) -> int:
    """
    批量登记该用户绑定的所有店铺为活跃（不触发 backfill，仅为 scheduler 后续 4 定点服务）。
    返回新登记的店铺数（不含早已存在的）。
    只把有 wb_api_token 的店铺纳入。
    include_all=True：超管模式，取 wb_user_shops 全部店铺（不限 user_id）。
    """
    if not include_all and not user_id:
        return 0
    if not ensure_schema():
        return 0
    conn = _get_conn()
    if not conn:
        return 0
    try:
        now = _now()
        new_count = 0
        with conn.cursor() as cur:
            if include_all:
                cur.execute(
                    """
                    SELECT DISTINCT `seller_sid`, MIN(`user_id`) AS uid
                    FROM `wb_user_shops`
                    WHERE CHAR_LENGTH(TRIM(`wb_api_token`))>0
                    GROUP BY `seller_sid`
                    """
                )
                rows = [(r[0], int(r[1])) for r in cur.fetchall() or [] if r and r[0]]
                sids = rows  # list of (sid, uid)
            else:
                cur.execute(
                    """
                    SELECT `seller_sid` FROM `wb_user_shops`
                    WHERE `user_id`=%s AND CHAR_LENGTH(TRIM(`wb_api_token`))>0
                    """,
                    (int(user_id),),
                )
                sids = [(r[0], int(user_id)) for r in cur.fetchall() or [] if r and r[0]]
        if not sids:
            return 0
        for sid, owner_uid in sids:
            sid = str(sid).strip()
            if not sid:
                continue
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT 1 FROM `{TBL_SHOPS_ACTIVE}` WHERE `seller_sid`=%s LIMIT 1",
                    (sid,),
                )
                existed = cur.fetchone() is not None
                cur.execute(
                    f"""
                    INSERT INTO `{TBL_SHOPS_ACTIVE}`
                      (`seller_sid`,`user_id`,`last_access_at`,`backfill_pending`,
                       `shop_unavailable`,`unavailable_reason`,`created_at`,`updated_at`)
                    VALUES (%s,%s,%s,0,0,NULL,%s,%s)
                    ON DUPLICATE KEY UPDATE
                      `last_access_at`=VALUES(`last_access_at`),
                      `updated_at`=VALUES(`updated_at`)
                    """,
                    (sid, int(owner_uid), now, now, now),
                )
                if not existed:
                    new_count += 1
                for ep in ENDPOINTS:
                    cur.execute(
                        f"""
                        INSERT IGNORE INTO `{TBL_FETCH_LOG}`
                          (`seller_sid`,`endpoint`,`updated_at`)
                        VALUES (%s,%s,%s)
                        """,
                        (sid, ep, now),
                    )
        conn.commit()
        return new_count
    except Exception as e:
        print(f"[wb_dashboard_db] register_all_user_shops: {e}", flush=True)
        return 0
    finally:
        try:
            conn.close()
        except Exception:
            pass


def global_stats() -> dict:
    """返回全局数字：活跃店铺数、待执行任务数、不可用店铺数。"""
    if not ensure_schema():
        return {}
    conn = _get_conn()
    if not conn:
        return {}
    out: dict = {}
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT COUNT(DISTINCT s.seller_sid)
                FROM `wb_user_shops` s
                LEFT JOIN `{TBL_SHOPS_ACTIVE}` a ON a.seller_sid = s.seller_sid
                WHERE CHAR_LENGTH(TRIM(s.wb_api_token)) > 0
                  AND COALESCE(a.shop_unavailable, 0) = 0
                """
            )
            out["active_shops"] = int((cur.fetchone() or [0])[0] or 0)
            cur.execute(
                f"""
                SELECT COUNT(*) FROM `{TBL_TASK_QUEUE}`
                WHERE `state` IN ({TASK_STATE_PENDING}, {TASK_STATE_RUNNING})
                """
            )
            out["pending_tasks"] = int((cur.fetchone() or [0])[0] or 0)
            cur.execute(
                f"""
                SELECT COUNT(*) FROM `{TBL_TASK_QUEUE}` WHERE `state`={TASK_STATE_RUNNING}
                """
            )
            out["running_tasks"] = int((cur.fetchone() or [0])[0] or 0)
            cur.execute(
                f"""
                SELECT COUNT(DISTINCT seller_sid) FROM `{TBL_SHOPS_ACTIVE}`
                WHERE `shop_unavailable` = 1
                """
            )
            out["unavailable_shops"] = int((cur.fetchone() or [0])[0] or 0)
            cur.execute(
                f"""
                SELECT COUNT(*) FROM `{TBL_TASK_QUEUE}` WHERE `state`={TASK_STATE_FAILED}
                  AND `completed_at` > NOW() - INTERVAL 24 HOUR
                """
            )
            out["failed_recent"] = int((cur.fetchone() or [0])[0] or 0)
        return out
    except Exception as e:
        print(f"[wb_dashboard_db] global_stats: {e}", flush=True)
        return {}
    finally:
        try:
            conn.close()
        except Exception:
            pass


def list_active_shops(max_idle_days: int = ACTIVE_SHOP_EXPIRY_DAYS) -> list[dict]:
    """
    【系统级】返回 wb_user_shops 里所有带 Token、未标不可用的店铺 [{seller_sid, user_id, backfill_pending}]。
    不再按 "last_access_at < N 天" 过滤——只要 Token 还在系统中，就持续同步。
    用 LEFT JOIN wb_dashboard_shops_active 带出 backfill_pending / shop_unavailable。
    max_idle_days 参数保留以向后兼容，已不使用。
    """
    if not ensure_schema():
        return []
    conn = _get_conn()
    if not conn:
        return []
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT
                  s.seller_sid,
                  MIN(s.user_id) AS user_id,
                  COALESCE(MAX(a.backfill_pending), 0) AS backfill_pending,
                  COALESCE(MAX(a.shop_unavailable), 0) AS shop_unavailable
                FROM `wb_user_shops` s
                LEFT JOIN `{TBL_SHOPS_ACTIVE}` a ON a.seller_sid = s.seller_sid
                WHERE CHAR_LENGTH(TRIM(s.wb_api_token)) > 0
                GROUP BY s.seller_sid
                HAVING COALESCE(MAX(a.shop_unavailable), 0) = 0
                """
            )
            rows = cur.fetchall() or []
        return [
            {
                "seller_sid": r[0],
                "user_id": int(r[1] or 0),
                "backfill_pending": int(r[2] or 0),
            }
            for r in rows
        ]
    except Exception as e:
        print(f"[wb_dashboard_db] list_active_shops: {e}", flush=True)
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def clear_backfill_pending(seller_sid: str) -> None:
    conn = _get_conn()
    if not conn:
        return
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE `{TBL_SHOPS_ACTIVE}` SET `backfill_pending`=0, `updated_at`=%s WHERE `seller_sid`=%s",
                (_now(), (seller_sid or "").strip()),
            )
        conn.commit()
    except Exception as e:
        print(f"[wb_dashboard_db] clear_backfill_pending: {e}", flush=True)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def is_shop_unavailable(seller_sid: str) -> bool:
    sid = (seller_sid or "").strip()
    if not sid:
        return False
    conn = _get_conn()
    if not conn:
        return False
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT MAX(`shop_unavailable`) FROM `{TBL_SHOPS_ACTIVE}` WHERE `seller_sid`=%s",
                (sid,),
            )
            row = cur.fetchone()
        return bool(row and (row[0] or 0) == 1)
    except Exception:
        return False
    finally:
        try:
            conn.close()
        except Exception:
            pass


def mark_shop_unavailable(seller_sid: str, reason: str) -> None:
    conn = _get_conn()
    if not conn:
        return
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE `{TBL_SHOPS_ACTIVE}`
                SET `shop_unavailable`=1, `unavailable_reason`=%s, `updated_at`=%s
                WHERE `seller_sid`=%s
                """,
                ((reason or "")[:255], _now(), (seller_sid or "").strip()),
            )
        conn.commit()
    except Exception as e:
        print(f"[wb_dashboard_db] mark_shop_unavailable: {e}", flush=True)
    finally:
        try:
            conn.close()
        except Exception:
            pass


# ===== fetch_log =====

def get_fetch_log(seller_sid: str, endpoint: str) -> dict | None:
    conn = _get_conn()
    if not conn:
        return None
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `last_success_at`,`last_change_cursor`,`last_error`,
                       `last_attempt_at`,`retry_count`,`locked_by`,`locked_at`
                FROM `{TBL_FETCH_LOG}`
                WHERE `seller_sid`=%s AND `endpoint`=%s
                """,
                ((seller_sid or "").strip(), (endpoint or "").strip()),
            )
            row = cur.fetchone()
        if not row:
            return None
        return {
            "last_success_at": row[0],
            "last_change_cursor": row[1],
            "last_error": row[2],
            "last_attempt_at": row[3],
            "retry_count": int(row[4] or 0),
            "locked_by": row[5],
            "locked_at": row[6],
        }
    except Exception as e:
        print(f"[wb_dashboard_db] get_fetch_log: {e}", flush=True)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_all_fetch_log(seller_sid: str) -> dict[str, dict]:
    """返回 {endpoint: {last_success_at, last_error, ...}}，供前端展示'更新于 X'。"""
    conn = _get_conn()
    if not conn:
        return {}
    out: dict[str, dict] = {}
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `endpoint`,`last_success_at`,`last_error`,`last_attempt_at`,`retry_count`
                FROM `{TBL_FETCH_LOG}`
                WHERE `seller_sid`=%s
                """,
                ((seller_sid or "").strip(),),
            )
            for row in cur.fetchall() or []:
                out[row[0]] = {
                    "last_success_at": row[1].isoformat(sep=" ") if row[1] else None,
                    "last_error": row[2],
                    "last_attempt_at": row[3].isoformat(sep=" ") if row[3] else None,
                    "retry_count": int(row[4] or 0),
                }
        return out
    except Exception as e:
        print(f"[wb_dashboard_db] get_all_fetch_log: {e}", flush=True)
        return {}
    finally:
        try:
            conn.close()
        except Exception:
            pass


def update_fetch_log_success(
    seller_sid: str, endpoint: str, cursor: str | None
) -> None:
    conn = _get_conn()
    if not conn:
        return
    try:
        now = _now()
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO `{TBL_FETCH_LOG}`
                  (`seller_sid`,`endpoint`,`last_success_at`,`last_change_cursor`,
                   `last_error`,`last_attempt_at`,`retry_count`,`updated_at`)
                VALUES (%s,%s,%s,%s,NULL,%s,0,%s)
                ON DUPLICATE KEY UPDATE
                  `last_success_at`=VALUES(`last_success_at`),
                  `last_change_cursor`=VALUES(`last_change_cursor`),
                  `last_error`=NULL,
                  `last_attempt_at`=VALUES(`last_attempt_at`),
                  `retry_count`=0,
                  `updated_at`=VALUES(`updated_at`)
                """,
                (
                    (seller_sid or "").strip(),
                    (endpoint or "").strip(),
                    now,
                    (cursor or None),
                    now,
                    now,
                ),
            )
        conn.commit()
    except Exception as e:
        print(f"[wb_dashboard_db] update_fetch_log_success: {e}", flush=True)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def update_fetch_log_error(seller_sid: str, endpoint: str, err: str) -> None:
    conn = _get_conn()
    if not conn:
        return
    try:
        now = _now()
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO `{TBL_FETCH_LOG}`
                  (`seller_sid`,`endpoint`,`last_error`,`last_attempt_at`,`retry_count`,`updated_at`)
                VALUES (%s,%s,%s,%s,1,%s)
                ON DUPLICATE KEY UPDATE
                  `last_error`=VALUES(`last_error`),
                  `last_attempt_at`=VALUES(`last_attempt_at`),
                  `retry_count`=`retry_count`+1,
                  `updated_at`=VALUES(`updated_at`)
                """,
                (
                    (seller_sid or "").strip(),
                    (endpoint or "").strip(),
                    (err or "")[:2000],
                    now,
                    now,
                ),
            )
        conn.commit()
    except Exception as e:
        print(f"[wb_dashboard_db] update_fetch_log_error: {e}", flush=True)
    finally:
        try:
            conn.close()
        except Exception:
            pass


# ===== 任务队列 =====

def enqueue_task(
    seller_sid: str,
    endpoint: str,
    priority: int,
    scheduled_at: datetime.datetime,
    payload: dict | None = None,
    dedup_window_min: int = 10,
    dedup_key: str | None = None,
) -> int | None:
    """
    入队。两种去重策略：
      1) 提供 dedup_key：使用 UNIQUE INDEX 原子去重（多客户端并发安全）
         —— 同 dedup_key 已存在时返回 None，不会重复入队。
      2) 未提供 dedup_key：回退到 SELECT-then-INSERT（有竞态，但兼容旧调用）。
    返回 task_id 或 None（被去重）。
    """
    if not ensure_schema():
        return None
    conn = _get_conn()
    if not conn:
        return None
    sid = (seller_sid or "").strip()
    ep = (endpoint or "").strip()
    payload_txt = json.dumps(payload or {}, ensure_ascii=False) if payload else None
    try:
        if dedup_key:
            # 路径 1：原子 INSERT IGNORE，靠 UNIQUE KEY uq_dedup 去重
            #   - 即使 N 个客户端同一秒打 INSERT，只有一个 rowcount==1 成功
            #   - 其余 rowcount==0 → 直接 return None
            #   - 已完成（state=2/3）的旧 dedup_key 不应阻塞新任务，所以入队前清掉同 key 的"完成/失败"
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    DELETE FROM `{TBL_TASK_QUEUE}`
                    WHERE `dedup_key`=%s
                      AND `state` IN ({TASK_STATE_DONE}, {TASK_STATE_FAILED})
                    """,
                    (dedup_key[:160],),
                )
                cur.execute(
                    f"""
                    INSERT IGNORE INTO `{TBL_TASK_QUEUE}`
                      (`seller_sid`,`endpoint`,`payload`,`priority`,`scheduled_at`,
                       `created_at`,`dedup_key`)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (sid, ep, payload_txt, int(priority), scheduled_at, _now(), dedup_key[:160]),
                )
                rc = cur.rowcount
                tid = cur.lastrowid if rc == 1 else None
            conn.commit()
            return int(tid) if tid else None

        # 路径 2：旧回退（SELECT-then-INSERT，有微弱竞态）
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT 1 FROM `{TBL_TASK_QUEUE}`
                WHERE `seller_sid`=%s AND `endpoint`=%s
                  AND `state` IN ({TASK_STATE_PENDING}, {TASK_STATE_RUNNING})
                  AND `priority` <= %s
                  AND `scheduled_at` > NOW() - INTERVAL %s MINUTE
                LIMIT 1
                """,
                (sid, ep, int(priority), int(dedup_window_min)),
            )
            if cur.fetchone():
                return None
            cur.execute(
                f"""
                INSERT INTO `{TBL_TASK_QUEUE}`
                  (`seller_sid`,`endpoint`,`payload`,`priority`,`scheduled_at`,`created_at`)
                VALUES (%s,%s,%s,%s,%s,%s)
                """,
                (sid, ep, payload_txt, int(priority), scheduled_at, _now()),
            )
            tid = cur.lastrowid
        conn.commit()
        return int(tid) if tid else None
    except Exception as e:
        print(f"[wb_dashboard_db] enqueue_task: {e}", flush=True)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def claim_next_task(client_id: str) -> dict | None:
    """
    Worker 抢下一个待执行任务。用 2-step：SELECT 挑 id → UPDATE ... WHERE id=? AND state=0。
    第二步 UPDATE 靠 rowcount 判断是否抢到（两个 worker 抢同一 id 时只有一个得手）。
    """
    conn = _get_conn()
    if not conn:
        return None
    try:
        while True:
            with conn.cursor() as cur:
                # 先回收被崩溃 worker 锁住的任务
                cur.execute(
                    f"""
                    UPDATE `{TBL_TASK_QUEUE}`
                    SET `state`={TASK_STATE_PENDING}, `locked_by`=NULL, `locked_at`=NULL
                    WHERE `state`={TASK_STATE_RUNNING}
                      AND `locked_at` < NOW() - INTERVAL {LOCK_STALE_MIN} MINUTE
                    """
                )
                conn.commit()

                cur.execute(
                    f"""
                    SELECT `id`,`seller_sid`,`endpoint`,`payload`,`priority`,`retry_count`,`created_at`
                    FROM `{TBL_TASK_QUEUE}`
                    WHERE `state`={TASK_STATE_PENDING} AND `scheduled_at` <= NOW()
                    ORDER BY `priority` ASC, `scheduled_at` ASC
                    LIMIT 1
                    """
                )
                cand = cur.fetchone()
            if not cand:
                return None
            tid = int(cand[0])
            # 抢：UPDATE ... WHERE state=0 AND id=?
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    UPDATE `{TBL_TASK_QUEUE}`
                    SET `state`={TASK_STATE_RUNNING}, `locked_by`=%s, `locked_at`=NOW()
                    WHERE `id`=%s AND `state`={TASK_STATE_PENDING}
                    """,
                    ((client_id or "")[:64], tid),
                )
                got = cur.rowcount
            conn.commit()
            if got == 1:
                payload = {}
                if cand[3]:
                    try:
                        payload = json.loads(cand[3])
                    except Exception:
                        payload = {}
                return {
                    "id": tid,
                    "seller_sid": cand[1],
                    "endpoint": cand[2],
                    "payload": payload,
                    "priority": int(cand[4]),
                    "retry_count": int(cand[5] or 0),
                    "created_at": cand[6],
                }
            # 没抢到，下一轮尝试别的任务
    except Exception as e:
        print(f"[wb_dashboard_db] claim_next_task: {e}", flush=True)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def complete_task(task_id: int) -> None:
    conn = _get_conn()
    if not conn:
        return
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE `{TBL_TASK_QUEUE}`
                SET `state`={TASK_STATE_DONE}, `completed_at`=NOW(),
                    `locked_by`=NULL, `locked_at`=NULL, `last_error`=NULL
                WHERE `id`=%s
                """,
                (int(task_id),),
            )
        conn.commit()
    except Exception as e:
        print(f"[wb_dashboard_db] complete_task: {e}", flush=True)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def retry_or_fail_task(
    task_id: int, err: str, retry_delay_sec: int, max_retries: int = 3
) -> bool:
    """
    失败后：retry_count < max_retries → 回 PENDING 推后 delay_sec 秒；
    否则 → 永久失败（state=FAILED）。
    返回 True 表示还会重试，False 表示永久失败。
    """
    conn = _get_conn()
    if not conn:
        return False
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT `retry_count` FROM `{TBL_TASK_QUEUE}` WHERE `id`=%s",
                (int(task_id),),
            )
            row = cur.fetchone()
            if not row:
                return False
            rc = int(row[0] or 0)
            if rc + 1 < int(max_retries):
                cur.execute(
                    f"""
                    UPDATE `{TBL_TASK_QUEUE}`
                    SET `state`={TASK_STATE_PENDING},
                        `retry_count`=`retry_count`+1,
                        `last_error`=%s,
                        `scheduled_at`=NOW()+INTERVAL %s SECOND,
                        `locked_by`=NULL, `locked_at`=NULL
                    WHERE `id`=%s
                    """,
                    ((err or "")[:2000], int(retry_delay_sec), int(task_id)),
                )
                conn.commit()
                return True
            cur.execute(
                f"""
                UPDATE `{TBL_TASK_QUEUE}`
                SET `state`={TASK_STATE_FAILED}, `last_error`=%s,
                    `locked_by`=NULL, `locked_at`=NULL, `completed_at`=NOW()
                WHERE `id`=%s
                """,
                ((err or "")[:2000], int(task_id)),
            )
            conn.commit()
            return False
    except Exception as e:
        print(f"[wb_dashboard_db] retry_or_fail_task: {e}", flush=True)
        return False
    finally:
        try:
            conn.close()
        except Exception:
            pass


def count_pending_tasks(seller_sid: str | None = None) -> int:
    conn = _get_conn()
    if not conn:
        return 0
    try:
        with conn.cursor() as cur:
            if seller_sid:
                cur.execute(
                    f"""
                    SELECT COUNT(*) FROM `{TBL_TASK_QUEUE}`
                    WHERE `seller_sid`=%s AND `state` IN ({TASK_STATE_PENDING}, {TASK_STATE_RUNNING})
                    """,
                    ((seller_sid or "").strip(),),
                )
            else:
                cur.execute(
                    f"""
                    SELECT COUNT(*) FROM `{TBL_TASK_QUEUE}`
                    WHERE `state` IN ({TASK_STATE_PENDING}, {TASK_STATE_RUNNING})
                    """
                )
            row = cur.fetchone()
        return int(row[0] or 0) if row else 0
    except Exception as e:
        print(f"[wb_dashboard_db] count_pending_tasks: {e}", flush=True)
        return 0
    finally:
        try:
            conn.close()
        except Exception:
            pass


# ===== 数据 UPSERT =====

def _to_date(s: Any) -> datetime.date | None:
    if not s:
        return None
    try:
        return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00")).date()
    except Exception:
        try:
            return datetime.datetime.strptime(str(s)[:10], "%Y-%m-%d").date()
        except Exception:
            return None


def _to_dt(s: Any) -> datetime.datetime | None:
    if not s:
        return None
    try:
        return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        try:
            return datetime.datetime.strptime(str(s)[:19], "%Y-%m-%dT%H:%M:%S")
        except Exception:
            return None


def _to_num(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _to_int(v: Any) -> int | None:
    if v is None or v == "":
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return None


def _s(v: Any, maxlen: int = 255) -> str | None:
    if v is None:
        return None
    t = str(v).strip()
    if not t:
        return None
    return t[:maxlen]


def upsert_orders(seller_sid: str, rows: list) -> int:
    if not rows:
        return 0
    sid = (seller_sid or "").strip()
    if not sid:
        return 0
    conn = _get_conn()
    if not conn:
        return 0
    now = _now()
    n = 0
    try:
        with conn.cursor() as cur:
            for o in rows:
                if not isinstance(o, dict):
                    continue
                srid = _s(o.get("srid") or o.get("odid") or o.get("gNumber"), 96)
                if not srid:
                    continue
                d = _to_date(o.get("date"))
                if not d:
                    continue
                cur.execute(
                    f"""
                    INSERT INTO `{TBL_ORDERS}`
                      (`seller_sid`,`srid`,`date`,`order_at`,`last_change_at`,`nm_id`,`brand`,
                       `subject`,`supplier_article`,`barcode`,`price_with_disc`,`finished_price`,
                       `total_price`,`discount_percent`,`is_cancel`,`warehouse_name`,
                       `oblast_okrug_name`,`country_name`,`category`,`synced_at`)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON DUPLICATE KEY UPDATE
                      `last_change_at`=VALUES(`last_change_at`),
                      `price_with_disc`=VALUES(`price_with_disc`),
                      `finished_price`=VALUES(`finished_price`),
                      `total_price`=VALUES(`total_price`),
                      `discount_percent`=VALUES(`discount_percent`),
                      `is_cancel`=VALUES(`is_cancel`),
                      `warehouse_name`=VALUES(`warehouse_name`),
                      `synced_at`=VALUES(`synced_at`)
                    """,
                    (
                        sid, srid, d,
                        _to_dt(o.get("date")),
                        _to_dt(o.get("lastChangeDate")),
                        _to_int(o.get("nmId")),
                        _s(o.get("brand")),
                        _s(o.get("subject")),
                        _s(o.get("supplierArticle"), 128),
                        _s(o.get("barcode"), 64),
                        _to_num(o.get("priceWithDisc")),
                        _to_num(o.get("finishedPrice")),
                        _to_num(o.get("totalPrice")),
                        _to_int(o.get("discountPercent")),
                        1 if o.get("isCancel") else 0,
                        _s(o.get("warehouseName")),
                        _s(o.get("oblastOkrugName")),
                        _s(o.get("countryName"), 128),
                        _s(o.get("category"), 128),
                        now,
                    ),
                )
                n += 1
        conn.commit()
    except Exception as e:
        print(f"[wb_dashboard_db] upsert_orders: {e}", flush=True)
    finally:
        try:
            conn.close()
        except Exception:
            pass
    return n


def upsert_sales(seller_sid: str, rows: list) -> int:
    if not rows:
        return 0
    sid = (seller_sid or "").strip()
    if not sid:
        return 0
    conn = _get_conn()
    if not conn:
        return 0
    now = _now()
    n = 0
    try:
        with conn.cursor() as cur:
            for s in rows:
                if not isinstance(s, dict):
                    continue
                sale_id = _s(s.get("saleID") or s.get("saleId"), 64)
                if not sale_id:
                    continue
                d = _to_date(s.get("date"))
                if not d:
                    continue
                is_ret = 1 if sale_id[:1].upper() == "R" else 0
                cur.execute(
                    f"""
                    INSERT INTO `{TBL_SALES}`
                      (`seller_sid`,`sale_id`,`date`,`sale_at`,`last_change_at`,`nm_id`,`brand`,
                       `subject`,`supplier_article`,`barcode`,`for_pay`,`price_with_disc`,
                       `finished_price`,`is_storno`,`is_return`,`warehouse_name`,
                       `oblast_okrug_name`,`country_name`,`synced_at`)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON DUPLICATE KEY UPDATE
                      `last_change_at`=VALUES(`last_change_at`),
                      `for_pay`=VALUES(`for_pay`),
                      `price_with_disc`=VALUES(`price_with_disc`),
                      `finished_price`=VALUES(`finished_price`),
                      `is_storno`=VALUES(`is_storno`),
                      `warehouse_name`=VALUES(`warehouse_name`),
                      `synced_at`=VALUES(`synced_at`)
                    """,
                    (
                        sid, sale_id, d,
                        _to_dt(s.get("date")),
                        _to_dt(s.get("lastChangeDate")),
                        _to_int(s.get("nmId")),
                        _s(s.get("brand")),
                        _s(s.get("subject")),
                        _s(s.get("supplierArticle"), 128),
                        _s(s.get("barcode"), 64),
                        _to_num(s.get("forPay")),
                        _to_num(s.get("priceWithDisc")),
                        _to_num(s.get("finishedPrice")),
                        1 if s.get("isStorno") else 0,
                        is_ret,
                        _s(s.get("warehouseName")),
                        _s(s.get("oblastOkrugName")),
                        _s(s.get("countryName"), 128),
                        now,
                    ),
                )
                n += 1
        conn.commit()
    except Exception as e:
        print(f"[wb_dashboard_db] upsert_sales: {e}", flush=True)
    finally:
        try:
            conn.close()
        except Exception:
            pass
    return n


def replace_stocks(seller_sid: str, rows: list) -> int:
    """库存：先 DELETE 本店所有行，再批量 INSERT（单事务，原子替换）。"""
    sid = (seller_sid or "").strip()
    if not sid:
        return 0
    conn = _get_conn()
    if not conn:
        return 0
    now = _now()
    n = 0
    try:
        with conn.cursor() as cur:
            cur.execute(f"DELETE FROM `{TBL_STOCKS}` WHERE `seller_sid`=%s", (sid,))
            for r in rows or []:
                if not isinstance(r, dict):
                    continue
                nm = _to_int(r.get("nmId"))
                if nm is None:
                    continue
                wh = _s(r.get("warehouseName")) or "(未知仓库)"
                bc = _s(r.get("barcode"), 64) or ""
                cur.execute(
                    f"""
                    INSERT INTO `{TBL_STOCKS}`
                      (`seller_sid`,`nm_id`,`warehouse_name`,`barcode`,`brand`,`subject`,
                       `tech_size`,`category`,`supplier_article`,`quantity`,`in_way_to_client`,
                       `in_way_from_client`,`quantity_full`,`price`,`discount`,`last_change_at`,`synced_at`)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        sid, nm, wh, bc,
                        _s(r.get("brand")),
                        _s(r.get("subject")),
                        _s(r.get("techSize"), 64),
                        _s(r.get("category"), 128),
                        _s(r.get("supplierArticle"), 128),
                        _to_int(r.get("quantity")),
                        _to_int(r.get("inWayToClient")),
                        _to_int(r.get("inWayFromClient")),
                        _to_int(r.get("quantityFull")),
                        _to_num(r.get("Price")),
                        _to_num(r.get("Discount")),
                        _to_dt(r.get("lastChangeDate")),
                        now,
                    ),
                )
                n += 1
        conn.commit()
    except Exception as e:
        print(f"[wb_dashboard_db] replace_stocks: {e}", flush=True)
    finally:
        try:
            conn.close()
        except Exception:
            pass
    return n


def upsert_funnel_daily(seller_sid: str, date_str: str, products: list) -> int:
    """把 sales-funnel/products 的一次返回（selectedPeriod=某一天）写入 funnel_daily。"""
    sid = (seller_sid or "").strip()
    if not sid or not date_str or not products:
        return 0
    try:
        d = datetime.datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        return 0
    conn = _get_conn()
    if not conn:
        return 0
    now = _now()
    n = 0
    try:
        with conn.cursor() as cur:
            for it in products:
                if not isinstance(it, dict):
                    continue
                prod = it.get("product") if isinstance(it.get("product"), dict) else it
                if not isinstance(prod, dict):
                    prod = {}
                stat_wrap = it.get("statistic") if isinstance(it.get("statistic"), dict) else (
                    it.get("statistics") if isinstance(it.get("statistics"), dict) else {}
                )
                sel = stat_wrap.get("selected") if isinstance(stat_wrap.get("selected"), dict) else stat_wrap
                if not isinstance(sel, dict):
                    sel = {}
                nm = _to_int(prod.get("nmId") if prod.get("nmId") is not None else prod.get("nmID"))
                if nm is None:
                    continue
                cur.execute(
                    f"""
                    INSERT INTO `{TBL_FUNNEL_DAILY}`
                      (`seller_sid`,`date`,`nm_id`,`imt_id`,`subject_id`,`subject_name`,`brand`,`title`,
                       `open_count`,`cart_count`,`order_count`,`order_sum`,`buyout_count`,`buyout_sum`,
                       `cancel_count`,`cancel_sum`,`add_to_wishlist`,`avg_price`,`synced_at`)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON DUPLICATE KEY UPDATE
                      `imt_id`=VALUES(`imt_id`),
                      `subject_id`=VALUES(`subject_id`),
                      `subject_name`=VALUES(`subject_name`),
                      `brand`=VALUES(`brand`),
                      `title`=VALUES(`title`),
                      `open_count`=VALUES(`open_count`),
                      `cart_count`=VALUES(`cart_count`),
                      `order_count`=VALUES(`order_count`),
                      `order_sum`=VALUES(`order_sum`),
                      `buyout_count`=VALUES(`buyout_count`),
                      `buyout_sum`=VALUES(`buyout_sum`),
                      `cancel_count`=VALUES(`cancel_count`),
                      `cancel_sum`=VALUES(`cancel_sum`),
                      `add_to_wishlist`=VALUES(`add_to_wishlist`),
                      `avg_price`=VALUES(`avg_price`),
                      `synced_at`=VALUES(`synced_at`)
                    """,
                    (
                        sid, d, nm,
                        _to_int(prod.get("imtId") or prod.get("imtID")),
                        _to_int(prod.get("subjectId") or prod.get("subjectID") or prod.get("subject_id")),
                        _s(prod.get("subjectName") or prod.get("subject")),
                        _s(prod.get("brand")),
                        _s(prod.get("title") or prod.get("imt_name") or prod.get("imtName"), 500),
                        _to_int(sel.get("openCount")) or 0,
                        _to_int(sel.get("cartCount")) or 0,
                        _to_int(sel.get("orderCount")) or 0,
                        _to_num(sel.get("orderSum")) or 0.0,
                        _to_int(sel.get("buyoutCount")) or 0,
                        _to_num(sel.get("buyoutSum")) or 0.0,
                        _to_int(sel.get("cancelCount")) or 0,
                        _to_num(sel.get("cancelSum")) or 0.0,
                        _to_int(sel.get("addToWishlist")) or 0,
                        _to_num(sel.get("avgPrice")) or 0.0,
                        now,
                    ),
                )
                n += 1
        conn.commit()
    except Exception as e:
        print(f"[wb_dashboard_db] upsert_funnel_daily: {e}", flush=True)
    finally:
        try:
            conn.close()
        except Exception:
            pass
    return n


# ===== 查询（供 handler 用） =====

def query_orders_in_range(
    seller_sid: str, start_date: str, end_date: str
) -> list[dict]:
    sid = (seller_sid or "").strip()
    if not sid:
        return []
    conn = _get_conn()
    if not conn:
        return []
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `date`,`order_at`,`nm_id`,`brand`,`subject`,`price_with_disc`,
                       `finished_price`,`total_price`,`is_cancel`,`warehouse_name`,
                       `oblast_okrug_name`,`country_name`
                FROM `{TBL_ORDERS}`
                WHERE `seller_sid`=%s AND `date` BETWEEN %s AND %s
                """,
                (sid, start_date, end_date),
            )
            rows = cur.fetchall() or []
        out = []
        for r in rows:
            out.append({
                "date": r[0].isoformat() if r[0] else None,
                "orderAt": r[1].isoformat(sep=" ") if r[1] else None,
                "nmId": int(r[2]) if r[2] is not None else None,
                "brand": r[3],
                "subject": r[4],
                "priceWithDisc": float(r[5]) if r[5] is not None else 0.0,
                "finishedPrice": float(r[6]) if r[6] is not None else 0.0,
                "totalPrice": float(r[7]) if r[7] is not None else 0.0,
                "isCancel": bool(r[8]),
                "warehouseName": r[9],
                "oblastOkrugName": r[10],
                "countryName": r[11],
            })
        return out
    except Exception as e:
        print(f"[wb_dashboard_db] query_orders_in_range: {e}", flush=True)
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def query_sales_in_range(
    seller_sid: str, start_date: str, end_date: str
) -> list[dict]:
    sid = (seller_sid or "").strip()
    if not sid:
        return []
    conn = _get_conn()
    if not conn:
        return []
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `sale_id`,`date`,`sale_at`,`nm_id`,`brand`,`for_pay`,
                       `price_with_disc`,`finished_price`,`is_storno`,`is_return`,`warehouse_name`
                FROM `{TBL_SALES}`
                WHERE `seller_sid`=%s AND `date` BETWEEN %s AND %s
                """,
                (sid, start_date, end_date),
            )
            rows = cur.fetchall() or []
        out = []
        for r in rows:
            out.append({
                "saleID": r[0],
                "date": r[1].isoformat() if r[1] else None,
                "saleAt": r[2].isoformat(sep=" ") if r[2] else None,
                "nmId": int(r[3]) if r[3] is not None else None,
                "brand": r[4],
                "forPay": float(r[5]) if r[5] is not None else 0.0,
                "priceWithDisc": float(r[6]) if r[6] is not None else 0.0,
                "finishedPrice": float(r[7]) if r[7] is not None else 0.0,
                "isStorno": bool(r[8]),
                "isReturn": bool(r[9]),
                "warehouseName": r[10],
            })
        return out
    except Exception as e:
        print(f"[wb_dashboard_db] query_sales_in_range: {e}", flush=True)
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def query_stocks(seller_sid: str) -> list[dict]:
    sid = (seller_sid or "").strip()
    if not sid:
        return []
    conn = _get_conn()
    if not conn:
        return []
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT `nm_id`,`warehouse_name`,`brand`,`subject`,`quantity`,
                       `in_way_to_client`,`in_way_from_client`,`category`
                FROM `{TBL_STOCKS}`
                WHERE `seller_sid`=%s
                """,
                (sid,),
            )
            rows = cur.fetchall() or []
        return [
            {
                "nmId": int(r[0]),
                "warehouseName": r[1],
                "brand": r[2],
                "subject": r[3],
                "quantity": int(r[4] or 0),
                "inWayToClient": int(r[5] or 0),
                "inWayFromClient": int(r[6] or 0),
                "category": r[7],
            }
            for r in rows
        ]
    except Exception as e:
        print(f"[wb_dashboard_db] query_stocks: {e}", flush=True)
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def query_funnel_aggregated(
    seller_sid: str, start_date: str, end_date: str, top_limit: int = 20
) -> dict:
    """
    聚合看板 summary。
    数据口径优先级：
      - orderCount / orderSum / cancelCount / avgOrderPrice ← 从 wb_dashboard_orders（权威流水）
      - buyoutCount / buyoutSum ← 从 wb_dashboard_sales
      - openCount / cartCount / addToWishlist ← 从 wb_dashboard_funnel_daily（只此 API 提供）
    当 funnel_daily 还在慢速回填时，订单/支付类 KPI 仍能立即呈现。
    """
    sid = (seller_sid or "").strip()
    if not sid:
        return {}
    conn = _get_conn()
    if not conn:
        return {}
    try:
        with conn.cursor() as cur:
            # 1) funnel_daily 聚合（含 open/cart/wishlist；若空则这部分为 0）
            cur.execute(
                f"""
                SELECT
                  COALESCE(SUM(`open_count`),0),
                  COALESCE(SUM(`cart_count`),0),
                  COALESCE(SUM(`order_count`),0),
                  COALESCE(SUM(`order_sum`),0),
                  COALESCE(SUM(`buyout_count`),0),
                  COALESCE(SUM(`buyout_sum`),0),
                  COALESCE(SUM(`cancel_count`),0),
                  COALESCE(SUM(`cancel_sum`),0),
                  COALESCE(SUM(`add_to_wishlist`),0)
                FROM `{TBL_FUNNEL_DAILY}`
                WHERE `seller_sid`=%s AND `date` BETWEEN %s AND %s
                """,
                (sid, start_date, end_date),
            )
            agg = cur.fetchone() or (0,) * 9
            funnel_open = float(agg[0] or 0)
            funnel_cart = float(agg[1] or 0)
            funnel_ord_cnt = float(agg[2] or 0)
            funnel_ord_sum = float(agg[3] or 0)
            funnel_buy_cnt = float(agg[4] or 0)
            funnel_buy_sum = float(agg[5] or 0)
            funnel_can_cnt = float(agg[6] or 0)
            funnel_can_sum = float(agg[7] or 0)
            funnel_wish = float(agg[8] or 0)

            # 2) orders 权威流水（非取消）
            cur.execute(
                f"""
                SELECT
                  COUNT(*) AS total_rows,
                  SUM(CASE WHEN `is_cancel`=0 THEN 1 ELSE 0 END) AS order_cnt,
                  COALESCE(SUM(CASE WHEN `is_cancel`=0
                    THEN COALESCE(`price_with_disc`, `finished_price`, `total_price`, 0)
                    ELSE 0 END), 0) AS order_sum,
                  SUM(CASE WHEN `is_cancel`=1 THEN 1 ELSE 0 END) AS cancel_cnt
                FROM `{TBL_ORDERS}`
                WHERE `seller_sid`=%s AND `date` BETWEEN %s AND %s
                """,
                (sid, start_date, end_date),
            )
            orow = cur.fetchone() or (0, 0, 0, 0)
            orders_total_rows = int(orow[0] or 0)
            orders_order_cnt = float(orow[1] or 0)
            orders_order_sum = float(orow[2] or 0)
            orders_cancel_cnt = float(orow[3] or 0)

            # 3) sales 权威流水（非退货）
            cur.execute(
                f"""
                SELECT
                  COUNT(*) AS total_rows,
                  SUM(CASE WHEN `is_return`=0 THEN 1 ELSE 0 END) AS buy_cnt,
                  COALESCE(SUM(CASE WHEN `is_return`=0
                    THEN COALESCE(`for_pay`, `price_with_disc`, 0)
                    ELSE 0 END), 0) AS buy_sum
                FROM `{TBL_SALES}`
                WHERE `seller_sid`=%s AND `date` BETWEEN %s AND %s
                """,
                (sid, start_date, end_date),
            )
            srow = cur.fetchone() or (0, 0, 0)
            sales_total_rows = int(srow[0] or 0)
            sales_buy_cnt = float(srow[1] or 0)
            sales_buy_sum = float(srow[2] or 0)

            # 口径合并：orders/sales 有数据就用，否则用 funnel_daily
            total = {
                "openCount": funnel_open,
                "cartCount": funnel_cart,
                "orderCount": orders_order_cnt if orders_total_rows > 0 else funnel_ord_cnt,
                "orderSum": orders_order_sum if orders_total_rows > 0 else funnel_ord_sum,
                "buyoutCount": sales_buy_cnt if sales_total_rows > 0 else funnel_buy_cnt,
                "buyoutSum": sales_buy_sum if sales_total_rows > 0 else funnel_buy_sum,
                "cancelCount": orders_cancel_cnt if orders_total_rows > 0 else funnel_can_cnt,
                "cancelSum": funnel_can_sum,
                "addToWishlist": funnel_wish,
            }

            # Top 商品（按 order_sum 聚合）
            cur.execute(
                f"""
                SELECT
                  `nm_id`,
                  MAX(`title`) AS title,
                  MAX(`brand`) AS brand,
                  MAX(`subject_name`) AS subject_name,
                  MAX(`imt_id`) AS imt_id,
                  SUM(`open_count`) AS open_count,
                  SUM(`cart_count`) AS cart_count,
                  SUM(`order_count`) AS order_count,
                  SUM(`order_sum`) AS order_sum,
                  SUM(`buyout_count`) AS buyout_count,
                  SUM(`buyout_sum`) AS buyout_sum,
                  AVG(NULLIF(`avg_price`,0)) AS avg_price,
                  SUM(`add_to_wishlist`) AS wish
                FROM `{TBL_FUNNEL_DAILY}`
                WHERE `seller_sid`=%s AND `date` BETWEEN %s AND %s
                GROUP BY `nm_id`
                ORDER BY order_sum DESC
                LIMIT %s
                """,
                (sid, start_date, end_date, int(top_limit)),
            )
            tops = cur.fetchall() or []
            top_products = []
            for r in tops:
                oc = float(r[5] or 0)
                cc = float(r[6] or 0)
                oo = float(r[7] or 0)
                bc = float(r[9] or 0)
                top_products.append({
                    "nmId": int(r[0]),
                    "title": r[1] or "",
                    "brand": r[2] or "",
                    "subject_name": r[3] or "",
                    "imtId": int(r[4]) if r[4] is not None else None,
                    "openCount": oc,
                    "cartCount": cc,
                    "orderCount": oo,
                    "orderSum": float(r[8] or 0),
                    "buyoutCount": bc,
                    "buyoutSum": float(r[10] or 0),
                    "avgPrice": float(r[11] or 0),
                    "addToWishlist": float(r[12] or 0),
                    "addToCartPercent": round((cc / oc * 100.0), 2) if oc else 0.0,
                    "cartToOrderPercent": round((oo / cc * 100.0), 2) if cc else 0.0,
                    "buyoutPercent": round((bc / oo * 100.0), 2) if oo else 0.0,
                    "main_image": "",
                })

            # 类目/品牌聚合
            cur.execute(
                f"""
                SELECT COALESCE(NULLIF(`subject_name`,''), '(未知)'), SUM(`order_sum`)
                FROM `{TBL_FUNNEL_DAILY}`
                WHERE `seller_sid`=%s AND `date` BETWEEN %s AND %s
                GROUP BY `subject_name`
                HAVING SUM(`order_sum`) > 0
                ORDER BY 2 DESC LIMIT 15
                """,
                (sid, start_date, end_date),
            )
            by_subject = [{"name": r[0] or "(未知)", "value": float(r[1] or 0)} for r in cur.fetchall() or []]

            cur.execute(
                f"""
                SELECT COALESCE(NULLIF(`brand`,''), '(未知)'), SUM(`order_sum`)
                FROM `{TBL_FUNNEL_DAILY}`
                WHERE `seller_sid`=%s AND `date` BETWEEN %s AND %s
                GROUP BY `brand`
                HAVING SUM(`order_sum`) > 0
                ORDER BY 2 DESC LIMIT 15
                """,
                (sid, start_date, end_date),
            )
            by_brand = [{"name": r[0] or "(未知)", "value": float(r[1] or 0)} for r in cur.fetchall() or []]

            # 商品数统计
            cur.execute(
                f"""
                SELECT
                  COUNT(DISTINCT `nm_id`) AS pc,
                  COUNT(DISTINCT CASE WHEN `order_sum` > 0 OR `order_count` > 0 THEN `nm_id` END) AS pcs,
                  COUNT(DISTINCT CASE WHEN `open_count` > 0 THEN `nm_id` END) AS pcv
                FROM `{TBL_FUNNEL_DAILY}`
                WHERE `seller_sid`=%s AND `date` BETWEEN %s AND %s
                """,
                (sid, start_date, end_date),
            )
            pc_row = cur.fetchone() or (0, 0, 0)

        def _kpi(block: dict) -> dict:
            oc = block.get("openCount", 0) or 0
            cc = block.get("cartCount", 0) or 0
            oo = block.get("orderCount", 0) or 0
            ob = block.get("orderSum", 0) or 0
            bc = block.get("buyoutCount", 0) or 0
            bs = block.get("buyoutSum", 0) or 0
            can = block.get("cancelCount", 0) or 0
            wl = block.get("addToWishlist", 0) or 0
            return {
                "openCount": round(oc, 0),
                "cartCount": round(cc, 0),
                "orderCount": round(oo, 0),
                "orderSum": round(ob, 2),
                "buyoutCount": round(bc, 0),
                "buyoutSum": round(bs, 2),
                "cancelCount": round(can, 0),
                "addToWishlist": round(wl, 0),
                "addToCartPercent": round((cc / oc * 100.0), 2) if oc else 0.0,
                "cartToOrderPercent": round((oo / cc * 100.0), 2) if cc else 0.0,
                "buyoutPercent": round((bc / oo * 100.0), 2) if oo else 0.0,
                "avgOrderPrice": round(ob / oo, 2) if oo else 0.0,
            }

        kpi = _kpi(total) if total else {}
        funnel = [
            {"name": "曝光", "value": kpi.get("openCount", 0)},
            {"name": "加购", "value": kpi.get("cartCount", 0)},
            {"name": "下单", "value": kpi.get("orderCount", 0)},
            {"name": "支付", "value": kpi.get("buyoutCount", 0)},
        ]
        return {
            "currency": "RUB",
            "kpi": kpi,
            "funnel": funnel,
            "top_products": top_products,
            "by_subject": by_subject,
            "by_brand": by_brand,
            "product_count": int(pc_row[0] or 0),
            "product_count_with_sales": int(pc_row[1] or 0),
            "product_count_with_views": int(pc_row[2] or 0),
        }
    except Exception as e:
        print(f"[wb_dashboard_db] query_funnel_aggregated: {e}", flush=True)
        return {}
    finally:
        try:
            conn.close()
        except Exception:
            pass


def query_funnel_daily_rollup(
    seller_sid: str, start_date: str, end_date: str
) -> list[dict]:
    """
    返回日级汇总行（聚合所有 nm_id），用于前端一次拉完后本地筛选时间区间。
    每行：{date, openCount, cartCount, orderCount, orderSum, buyoutCount, buyoutSum,
           cancelCount, cancelSum, wish}
    orderCount/orderSum 优先 orders 权威流水；buyoutCount/buyoutSum 优先 sales；
    其他字段来自 funnel_daily。
    """
    sid = (seller_sid or "").strip()
    if not sid:
        return []
    conn = _get_conn()
    if not conn:
        return []
    try:
        with conn.cursor() as cur:
            # funnel_daily 日级聚合
            cur.execute(
                f"""
                SELECT
                  `date`,
                  COALESCE(SUM(`open_count`),0),
                  COALESCE(SUM(`cart_count`),0),
                  COALESCE(SUM(`order_count`),0),
                  COALESCE(SUM(`order_sum`),0),
                  COALESCE(SUM(`buyout_count`),0),
                  COALESCE(SUM(`buyout_sum`),0),
                  COALESCE(SUM(`cancel_count`),0),
                  COALESCE(SUM(`cancel_sum`),0),
                  COALESCE(SUM(`add_to_wishlist`),0)
                FROM `{TBL_FUNNEL_DAILY}`
                WHERE `seller_sid`=%s AND `date` BETWEEN %s AND %s
                GROUP BY `date`
                """,
                (sid, start_date, end_date),
            )
            fd_map: dict[str, tuple] = {}
            for r in cur.fetchall() or []:
                d = r[0].strftime("%Y-%m-%d") if hasattr(r[0], "strftime") else str(r[0])
                fd_map[d] = r

            # orders 权威：按日聚合（非取消）
            cur.execute(
                f"""
                SELECT
                  `date`,
                  COUNT(*),
                  SUM(CASE WHEN `is_cancel`=0 THEN 1 ELSE 0 END),
                  COALESCE(SUM(CASE WHEN `is_cancel`=0
                    THEN COALESCE(`price_with_disc`,`finished_price`,`total_price`,0)
                    ELSE 0 END),0),
                  SUM(CASE WHEN `is_cancel`=1 THEN 1 ELSE 0 END)
                FROM `{TBL_ORDERS}`
                WHERE `seller_sid`=%s AND `date` BETWEEN %s AND %s
                GROUP BY `date`
                """,
                (sid, start_date, end_date),
            )
            or_map: dict[str, tuple] = {}
            for r in cur.fetchall() or []:
                d = r[0].strftime("%Y-%m-%d") if hasattr(r[0], "strftime") else str(r[0])
                or_map[d] = r

            # sales 权威：按日聚合（非退货）
            cur.execute(
                f"""
                SELECT
                  `date`,
                  COUNT(*),
                  SUM(CASE WHEN `is_return`=0 THEN 1 ELSE 0 END),
                  COALESCE(SUM(CASE WHEN `is_return`=0
                    THEN COALESCE(`for_pay`,`price_with_disc`,0)
                    ELSE 0 END),0)
                FROM `{TBL_SALES}`
                WHERE `seller_sid`=%s AND `date` BETWEEN %s AND %s
                GROUP BY `date`
                """,
                (sid, start_date, end_date),
            )
            sl_map: dict[str, tuple] = {}
            for r in cur.fetchall() or []:
                d = r[0].strftime("%Y-%m-%d") if hasattr(r[0], "strftime") else str(r[0])
                sl_map[d] = r

        all_dates = set(fd_map.keys()) | set(or_map.keys()) | set(sl_map.keys())
        rows: list[dict] = []
        for d in sorted(all_dates):
            fd = fd_map.get(d)
            oo = or_map.get(d)
            ss = sl_map.get(d)
            open_cnt = float(fd[1]) if fd else 0.0
            cart_cnt = float(fd[2]) if fd else 0.0
            wish = float(fd[9]) if fd else 0.0
            cancel_sum = float(fd[8]) if fd else 0.0

            # 订单口径：有 orders 就用，否则用 funnel
            orders_total = int(oo[1]) if oo else 0
            order_cnt = float(oo[2]) if oo and orders_total > 0 else (float(fd[3]) if fd else 0.0)
            order_sum = float(oo[3]) if oo and orders_total > 0 else (float(fd[4]) if fd else 0.0)
            cancel_cnt = float(oo[4]) if oo and orders_total > 0 else (float(fd[7]) if fd else 0.0)

            # 买断口径：有 sales 就用，否则用 funnel
            sales_total = int(ss[1]) if ss else 0
            buy_cnt = float(ss[2]) if ss and sales_total > 0 else (float(fd[5]) if fd else 0.0)
            buy_sum = float(ss[3]) if ss and sales_total > 0 else (float(fd[6]) if fd else 0.0)

            rows.append({
                "date": d,
                "openCount": open_cnt,
                "cartCount": cart_cnt,
                "orderCount": order_cnt,
                "orderSum": round(order_sum, 2),
                "buyoutCount": buy_cnt,
                "buyoutSum": round(buy_sum, 2),
                "cancelCount": cancel_cnt,
                "cancelSum": round(cancel_sum, 2),
                "addToWishlist": wish,
            })
        return rows
    except Exception as e:
        print(f"[wb_dashboard_db] query_funnel_daily_rollup: {e}", flush=True)
        return []
    finally:
        try:
            conn.close()
        except Exception:
            pass


# ===== 清理 =====

def cleanup_expired(retention_days: int = RETENTION_DAYS) -> dict[str, int]:
    """每天 03:00 跑：删 90 天前的 orders/sales/funnel_daily + 完成 7 天的任务。"""
    if not ensure_schema():
        return {}
    conn = _get_conn()
    if not conn:
        return {}
    out: dict[str, int] = {}
    try:
        with conn.cursor() as cur:
            for tbl in (TBL_ORDERS, TBL_SALES, TBL_FUNNEL_DAILY):
                cur.execute(
                    f"DELETE FROM `{tbl}` WHERE `date` < CURDATE() - INTERVAL %s DAY",
                    (int(retention_days),),
                )
                out[tbl] = cur.rowcount
            # 任务队列：完成/失败的 7 天前清掉
            cur.execute(
                f"""
                DELETE FROM `{TBL_TASK_QUEUE}`
                WHERE `state` IN ({TASK_STATE_DONE},{TASK_STATE_FAILED})
                  AND `completed_at` < NOW() - INTERVAL 7 DAY
                """
            )
            out[TBL_TASK_QUEUE] = cur.rowcount
        conn.commit()
    except Exception as e:
        print(f"[wb_dashboard_db] cleanup_expired: {e}", flush=True)
    finally:
        try:
            conn.close()
        except Exception:
            pass
    return out


# ===== Token 解析（调度器用，无需 user_id） =====

def get_any_token_for_sid(seller_sid: str) -> tuple[int | None, str | None]:
    """
    按 seller_sid 查任意一个用户的 WB API Token。多客户注册同店铺时优先返回最新绑定的那个。
    返回 (user_id, token) 或 (None, None)。
    """
    sid = (seller_sid or "").strip()
    if not sid:
        return None, None
    conn = _get_conn()
    if not conn:
        return None, None
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT `user_id`, `wb_api_token`
                FROM `wb_user_shops`
                WHERE `seller_sid`=%s AND CHAR_LENGTH(TRIM(`wb_api_token`))>0
                ORDER BY `id` DESC
                LIMIT 1
                """,
                (sid,),
            )
            row = cur.fetchone()
        if not row:
            return None, None
        return int(row[0]), str(row[1]).strip() or None
    except Exception as e:
        print(f"[wb_dashboard_db] get_any_token_for_sid: {e}", flush=True)
        return None, None
    finally:
        try:
            conn.close()
        except Exception:
            pass
