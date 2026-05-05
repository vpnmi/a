# 筛选与计数：更新「全部/待发/已发/失败」按钮上的条数，优先读 count_stats 计数表
from __future__ import annotations

from . import common


def _recalc_count_stats_then_update_filter_counts(main_window, async_run=False):
    """先按数据库真实 COUNT 矫正 count_stats 缓存，再刷新「全部/待发/已发/失败」角标。
    async_run=True 时在子线程执行矫正，避免切 Tab 卡顿；False 时同步执行（同步商品/发布/删除后立即看到正确数字）。"""
    try:
        db = common._db(main_window)
    except Exception:
        _update_publish_filter_counts(main_window)
        return
    if not getattr(db, "recalculate_count_stats", None):
        _update_publish_filter_counts(main_window)
        return
    if async_run:
        from PyQt6.QtCore import QThread
        class _RecalcWorker(QThread):
            def __init__(self, db):
                super().__init__()
                self._db = db
            def run(self):
                try:
                    self._db.recalculate_count_stats()
                except Exception:
                    pass
        worker = _RecalcWorker(db)
        worker.finished.connect(lambda: _update_publish_filter_counts(main_window))
        setattr(main_window, "_recalc_count_worker", worker)
        worker.start()
    else:
        try:
            db.recalculate_count_stats()
        except Exception:
            pass
        _update_publish_filter_counts(main_window)


def _update_publish_filter_counts(main_window):
    """更新「全部」「待发布」「已发布」「发布失败」按钮上显示的商品条数。优先读计数表，不拉全量。使用 _refresh_tab_prefix。"""
    prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    btn_all = getattr(main_window, f"{prefix}_btn_all", None)
    btn_pending = getattr(main_window, f"{prefix}_btn_pending", None)
    btn_published = getattr(main_window, f"{prefix}_btn_published", None)
    btn_failed = getattr(main_window, f"{prefix}_btn_failed", None)
    btn_pulloff = getattr(main_window, f"{prefix}_btn_pulloff", None)
    if not btn_pending and not btn_published:
        return
    try:
        from db.db_count_stats import get_count_stat
        from db.db_count_stats import (
            KEY_COLLECTED_TOTAL, KEY_COLLECTED_PENDING_BASE, KEY_COLLECTED_FAIL, KEY_MY_SHOP_ITEMS,
            KEY_ITEM1688_TOTAL, KEY_ITEM1688_PENDING, KEY_ITEM1688_FAIL,
        )
    except Exception:
        get_count_stat = None
        KEY_COLLECTED_TOTAL = KEY_COLLECTED_PENDING_BASE = KEY_COLLECTED_FAIL = KEY_MY_SHOP_ITEMS = None
        KEY_ITEM1688_TOTAL = KEY_ITEM1688_PENDING = KEY_ITEM1688_FAIL = None
    try:
        db = common._db(main_window)
        my_shop_id = common._resolve_my_shop_id(main_window)
        platform = getattr(main_window, "collected_mgmt_platform", "xianyu") or "xianyu"
        if platform == "1688":
            # 1688：全部不筛人；待发仅当前登录 username = 采集人（不再 OR user_id）
            pending_usernames_1688 = common.get_pending_allowed_collector_usernames(db)
            all_count = get_count_stat(db, KEY_ITEM1688_TOTAL, "") if get_count_stat else 0
            if all_count == 0:
                all_count = db.get_item1688_count(publish_status=None)
            pending_count = db.get_item1688_count(
                publish_status=0,
                collector_usernames=pending_usernames_1688,
                user_id=None,
            )
            # 失败：始终按 item1688 表实时 COUNT，与失败列表一致，避免清除失败后角标不更新
            fail_count = db.get_item1688_fail_count()
            # 已发与闲鱼一致：角标和列表都来自 my_shop_items（本店已发），不按 1688 表
            published_count = db.get_my_shop_items_count((my_shop_id or "").strip()) if my_shop_id else 0
        else:
            # 闲鱼：全部采集全库可见；待发仅 采集人 = 当前登录 username（不按 user_id 隔离）
            all_count = db.get_collected_count(publish_status=None, include_deleted=True)
            fail_ids = getattr(main_window, "collected_mgmt_last_publish_fail_ids", None) or set()
            exclude_collect_ids, exclude_source_item_ids = common.parse_fail_ids(fail_ids)
            pending_usernames = common.get_pending_allowed_collector_usernames(db)
            pending_count = db.get_collected_count(
                publish_status="pending",
                exclude_collect_ids=exclude_collect_ids or None,
                exclude_source_item_ids=exclude_source_item_ids or None,
                pending_collector_usernames=pending_usernames,
                scope_user_ids=None,
            )
            # 已发：始终按 my_shop_items 表实时查，保证角标与列表一致
            published_count = db.get_my_shop_items_count((my_shop_id or "").strip()) if my_shop_id else 0
            # 失败：与待发同一采集人规则
            fail_count = db.get_collected_fail_count(pending_collector_usernames=pending_usernames)
        if btn_all:
            btn_all.setText("全部采集(%d)" % all_count)
        if btn_pending:
            btn_pending.setText("待发(%d)" % pending_count)
        if btn_published:
            btn_published.setText("已发(%d)" % published_count)
        if btn_failed is not None:
            btn_failed.setText("失败(%d)" % fail_count)
        if btn_pulloff is not None:
            pulloff_cache = getattr(main_window, "collected_mgmt_pulloff_full_cache", None) or []
            btn_pulloff.setText("已下架(%d)" % len(pulloff_cache) if pulloff_cache else "已下架")
    except Exception:
        if btn_all:
            btn_all.setText("全部采集")
        if btn_pending:
            btn_pending.setText("待发")
        if btn_published:
            btn_published.setText("已发")
        if btn_failed is not None:
            btn_failed.setText("失败")
        if btn_pulloff is not None:
            btn_pulloff.setText("已下架")
