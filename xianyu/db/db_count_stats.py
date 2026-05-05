# 计数缓存：count_stats 表读写与全量矫正，避免大表 COUNT(*)
from __future__ import annotations

from datetime import datetime, timezone, timedelta
from loguru import logger

# 统计项 key：与 UI 按钮对应
KEY_COLLECTED_TOTAL = "collected_total"          # 全部（未删除）
KEY_COLLECTED_PENDING_BASE = "collected_pending_base"  # 从未发布过的条数（待发不含失败列表时的基数）
KEY_COLLECTED_FAIL = "collected_fail"            # 发布失败条数（last_publish_fail_at 非空）
KEY_MY_SHOP_ITEMS = "my_shop_items"               # 已发：scope=my_shop_id

# 1688 采集表计数（scope 固定 ""）
KEY_ITEM1688_TOTAL = "item1688_total"
KEY_ITEM1688_PENDING = "item1688_pending"
KEY_ITEM1688_FAIL = "item1688_fail"

# 数据分析日汇总：按「日期|店铺|在售/已下架」存 6 列汇总，一天一条（最后一次执行覆盖）
KEY_ANALYTICS_BROWSE = "analytics_browse"
KEY_ANALYTICS_FAVOR = "analytics_favor"
KEY_ANALYTICS_WANT = "analytics_want"
KEY_ANALYTICS_COMMENT = "analytics_comment"
KEY_ANALYTICS_SALE_CNT = "analytics_sale_cnt"
KEY_ANALYTICS_SALE_AMT = "analytics_sale_amt"


def _beijing_date_str() -> str:
    """当前北京时间日期 YYYY-MM-DD。"""
    beijing = datetime.now(timezone.utc) + timedelta(hours=8)
    return beijing.strftime("%Y-%m-%d")


def _analytics_scope(date_str: str, my_shop_id: str, analysis_type: str) -> str:
    """数据分析日汇总的 scope：日期|店铺|onsale|pulloff。"""
    return "%s|%s|%s" % ((date_str or _beijing_date_str()).strip(), (my_shop_id or "").strip(), (analysis_type or "onsale").strip())


def get_count_stat(db, stat_key: str, scope: str = "") -> int:
    """读取缓存计数，不存在返回 0。"""
    scope = (scope or "").strip()
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor,
                "SELECT stat_value FROM count_stats WHERE stat_key = ? AND scope = ?",
                (stat_key, scope))
            row = cursor.fetchone()
            return int(row[0] or 0) if row else 0
        except Exception as e:
            logger.debug("读取 count_stats 失败 %s: %s", stat_key, e)
            return 0


def set_count_stat(db, stat_key: str, value: int, scope: str = "") -> None:
    """写入或更新缓存计数。"""
    scope = (scope or "").strip()
    conn = None
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            db._execute_sql(cursor, '''
                INSERT INTO count_stats (stat_key, scope, stat_value, updated_at)
                VALUES (?, ?, ?, NOW())
                ON DUPLICATE KEY UPDATE stat_value = VALUES(stat_value), updated_at = NOW()
            ''', (stat_key, scope, max(0, int(value))))
            conn.commit()
        except Exception as e:
            logger.warning("写入 count_stats 失败 %s: %s", stat_key, e)
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass


def inc_count_stat(db, stat_key: str, delta: int, scope: str = "") -> None:
    """在缓存计数上增减。不存在则先按 0 再加。"""
    v = get_count_stat(db, stat_key, scope)
    set_count_stat(db, stat_key, v + delta, scope)


def set_analytics_daily_totals(
    db,
    my_shop_id: str,
    analysis_type: str,
    totals: dict,
    date_str: str | None = None,
) -> None:
    """写入数据分析日汇总（执行拉取后调用）。totals: browse, favor, want, comment, sale_count, sale_amount（元）。
    同一天同店铺同类型会覆盖；sale_amount 存为分（整数）。"""
    date_str = date_str or _beijing_date_str()
    scope = _analytics_scope(date_str, my_shop_id, analysis_type)
    browse = max(0, int(totals.get("browse") or 0))
    favor = max(0, int(totals.get("favor") or 0))
    want = max(0, int(totals.get("want") or 0))
    comment = max(0, int(totals.get("comment") or 0))
    sale_count = max(0, int(totals.get("sale_count") or 0))
    sale_amount_yuan = float(totals.get("sale_amount") or 0)
    sale_amount_cents = max(0, int(round(sale_amount_yuan * 100)))
    with db.lock:
        conn = None
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            for stat_key, value in [
                (KEY_ANALYTICS_BROWSE, browse),
                (KEY_ANALYTICS_FAVOR, favor),
                (KEY_ANALYTICS_WANT, want),
                (KEY_ANALYTICS_COMMENT, comment),
                (KEY_ANALYTICS_SALE_CNT, sale_count),
                (KEY_ANALYTICS_SALE_AMT, sale_amount_cents),
            ]:
                db._execute_sql(cursor, '''
                    INSERT INTO count_stats (stat_key, scope, stat_value, updated_at)
                    VALUES (?, ?, ?, NOW())
                    ON DUPLICATE KEY UPDATE stat_value = VALUES(stat_value), updated_at = NOW()
                ''', (stat_key, scope, value))
            conn.commit()
        except Exception as e:
            logger.warning("写入 analytics 日汇总失败 %s: %s", scope, e)
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass


def get_analytics_daily_totals(
    db,
    my_shop_id: str,
    analysis_type: str,
    date_str: str | None = None,
) -> dict:
    """读取数据分析日汇总。返回 browse, favor, want, comment, sale_count, sale_amount（元）。无记录则全为 0。一次查询取 6 列，减少卡顿。"""
    date_str = date_str or _beijing_date_str()
    scope = _analytics_scope(date_str, my_shop_id, analysis_type)
    out = {"browse": 0, "favor": 0, "want": 0, "comment": 0, "sale_count": 0, "sale_amount": 0.0}
    stat_keys = [
        (KEY_ANALYTICS_BROWSE, "browse"),
        (KEY_ANALYTICS_FAVOR, "favor"),
        (KEY_ANALYTICS_WANT, "want"),
        (KEY_ANALYTICS_COMMENT, "comment"),
        (KEY_ANALYTICS_SALE_CNT, "sale_count"),
        (KEY_ANALYTICS_SALE_AMT, "sale_amount"),
    ]
    with db.lock:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            placeholders = ",".join("?" for _ in stat_keys)
            db._execute_sql(
                cursor,
                "SELECT stat_key, stat_value FROM count_stats WHERE scope = ? AND stat_key IN (" + placeholders + ")",
                (scope, *[k for k, _ in stat_keys]),
            )
            rows = cursor.fetchall() or []
            by_key = {str(r[0] or ""): (int(r[1] or 0) if r[1] is not None else 0) for r in rows if r and r[0]}
            for stat_key, key in stat_keys:
                v = by_key.get(stat_key, 0)
                if key == "sale_amount":
                    out[key] = round(v / 100.0, 2)
                else:
                    out[key] = v
        except Exception as e:
            logger.debug("读取 analytics 日汇总失败 %s: %s", scope, e)
    return out


def recalculate_all_count_stats(db) -> dict:
    """用真实 COUNT(*) 重算所有计数并写回，返回 { key: value }。"""
    out = {}
    with db.lock:
        conn = None
        try:
            conn = db.get_connection()
            cursor = conn.cursor()

            # collected_total
            db._execute_sql(cursor, "SELECT COUNT(*) FROM collected_items WHERE is_deleted = 0")
            r = cursor.fetchone()
            n_total = int(r[0] or 0) if r else 0
            out[KEY_COLLECTED_TOTAL] = n_total

            # collected_pending_base: 从未发布过（NOT EXISTS 利于大表 + publish_record 索引）
            db._execute_sql(cursor, """
                SELECT COUNT(*) FROM collected_items ci
                WHERE ci.is_deleted = 0
                  AND NOT EXISTS (SELECT 1 FROM publish_record pr WHERE pr.collect_id = ci.id)
            """)
            r = cursor.fetchone()
            n_pending = int(r[0] or 0) if r else 0
            out[KEY_COLLECTED_PENDING_BASE] = n_pending

            # collected_fail
            db._execute_sql(cursor, """
                SELECT COUNT(*) FROM collected_items
                WHERE is_deleted = 0 AND last_publish_fail_at IS NOT NULL
            """)
            r = cursor.fetchone()
            n_fail = int(r[0] or 0) if r else 0
            out[KEY_COLLECTED_FAIL] = n_fail

            # 写入前三项（仅 MySQL）
            for k, v in [(KEY_COLLECTED_TOTAL, n_total), (KEY_COLLECTED_PENDING_BASE, n_pending), (KEY_COLLECTED_FAIL, n_fail)]:
                db._execute_sql(cursor, '''
                    INSERT INTO count_stats (stat_key, scope, stat_value, updated_at)
                    VALUES (?, '', ?, NOW())
                    ON DUPLICATE KEY UPDATE stat_value = VALUES(stat_value), updated_at = NOW()
                ''', (k, v))

            # my_shop_items 按 my_shop_id
            db._execute_sql(cursor, "SELECT my_shop_id, COUNT(*) FROM my_shop_items GROUP BY my_shop_id")
            for row in (cursor.fetchall() or []):
                sid = (row[0] or "").strip()
                if not sid:
                    continue
                cnt = int(row[1] or 0)
                out[f"{KEY_MY_SHOP_ITEMS}:{sid}"] = cnt
                db._execute_sql(cursor, '''
                    INSERT INTO count_stats (stat_key, scope, stat_value, updated_at)
                    VALUES (?, ?, ?, NOW())
                    ON DUPLICATE KEY UPDATE stat_value = VALUES(stat_value), updated_at = NOW()
                ''', (KEY_MY_SHOP_ITEMS, sid, cnt))

            # 1688 采集表：全部 / 待发 / 失败
            try:
                db._execute_sql(cursor, "SELECT COUNT(*) FROM item1688 WHERE is_deleted = 0")
                r = cursor.fetchone()
                n_i88_total = int(r[0] or 0) if r else 0
                db._execute_sql(cursor, "SELECT COUNT(*) FROM item1688 WHERE is_deleted = 0 AND publish_status = 0")
                r = cursor.fetchone()
                n_i88_pending = int(r[0] or 0) if r else 0
                db._execute_sql(cursor, "SELECT COUNT(*) FROM item1688 WHERE is_deleted = 0 AND last_publish_fail_at IS NOT NULL")
                r = cursor.fetchone()
                n_i88_fail = int(r[0] or 0) if r else 0
                for k, v in [
                    (KEY_ITEM1688_TOTAL, n_i88_total),
                    (KEY_ITEM1688_PENDING, n_i88_pending),
                    (KEY_ITEM1688_FAIL, n_i88_fail),
                ]:
                    out[k] = v
                    db._execute_sql(cursor, '''
                        INSERT INTO count_stats (stat_key, scope, stat_value, updated_at)
                        VALUES (?, '', ?, NOW())
                        ON DUPLICATE KEY UPDATE stat_value = VALUES(stat_value), updated_at = NOW()
                    ''', (k, v))
            except Exception as e:
                logger.debug("item1688 count_stats 跳过（可能无表或列）: %s", e)

            conn.commit()
            logger.debug(
                "count_stats 已矫正: collected_total=%s pending_base=%s fail=%s my_shop_items_scopes=%s",
                n_total,
                n_pending,
                n_fail,
                len([k for k in out if str(k).startswith(KEY_MY_SHOP_ITEMS + ":")]),
            )
        except Exception as e:
            logger.error("矫正 count_stats 失败: %s", e, exc_info=True)
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
    return out
