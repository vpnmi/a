# 刷新列表、分页、缓存与同步商品
from __future__ import annotations

import asyncio
import json
import threading

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QHeaderView, QTableWidgetItem

from db.db_collected import canonical_my_item_id
from . import common

def convert_pulloff_raw_to_shop_items(main_window, raw_list: list, my_shop_id: str):
    """把已下架接口/快照的原始列表转为与已发一致的 item 列表（供商品管理已下架展示）。"""
    raw_list = raw_list or []
    db = _db(main_window)
    my_ids = [canonical_my_item_id(str(it.get("itemId") or "")) for it in raw_list if it.get("itemId")]
    source_map = db.get_source_info_by_my_item_ids(my_ids, my_shop_id) if my_ids else {}
    items = []
    for it in raw_list:
        mid = canonical_my_item_id(str(it.get("itemId") or ""))
        info = source_map.get(mid) or {}
        items.append({
            "itemId": mid,
            "title": it.get("title") or "",
            "price": it.get("price") or "",
            "_source_item_id": info.get("source_item_id") or "-",
            "_source_shop_id": info.get("source_shop_id") or "-",
            "_created_at": info.get("created_at") or it.get("createTime") or it.get("publishTime") or "-",
            "_db_id": info.get("id"),
            "_relay_chat": info.get("relay_chat", 0),
            "_keyword_category": (info.get("keyword_category") or "") or "",
            "_my_shop_row_id": None,
            "_collector_username": (info.get("collector_username") or "").strip() or "",
            "_platform": info.get("platform", "xianyu"),
        })
    items.sort(key=_shop_item_sort_key)
    return items
from .filters import _update_publish_filter_counts, _recalc_count_stats_then_update_filter_counts
from .table_render import _apply_db_items_to_table, _render_db_page, _render_shop_page

_db = common._db
_mgmt_log = common._mgmt_log
_get_publish_filter = common._get_publish_filter
_get_page_size = common._get_page_size
_resolve_my_shop_id = common._resolve_my_shop_id
_shop_item_sort_key = common._shop_item_sort_key
_get_shop_id_to_nickname = common._get_shop_id_to_nickname
_merge_item_detail_cache_into_items = common._merge_item_detail_cache_into_items
parse_fail_ids = common.parse_fail_ids
get_pending_allowed_collector_usernames = common.get_pending_allowed_collector_usernames


def _load_published_list_with_shop_id(main_window, my_shop_id: str, tab_prefix: str = "collected_mgmt"):
    """用指定 my_shop_id 从 DB 加载已发列表并渲染（含列5/6 的 UserRole URL），不依赖 _resolve_my_shop_id。同步回调内直接调用。"""
    if not my_shop_id:
        return
    main_window._refresh_tab_prefix = tab_prefix
    tbl = getattr(main_window, f"{tab_prefix}_table", None)
    if not tbl:
        return
    if tab_prefix == "collected_mgmt":
        tbl.setColumnCount(11)
        tbl.setHorizontalHeaderLabels(["双击全选id", "来源", "标题", "关键字分类", "创建分类", "源商品ID", "本店商品ID", "采集人", "发布时间", "转聊", "编辑"])
    try:
        db = _db(main_window)
        page_sz = _get_page_size(main_window)
        total_count = db.get_my_shop_items_count(my_shop_id)
        setattr(main_window, f"{tab_prefix}_shop_total_count", total_count)
        rows = db.get_my_shop_items(my_shop_id, limit=page_sz, offset=0)
        my_ids = [canonical_my_item_id(r.get("itemId") or "") for r in rows if canonical_my_item_id(r.get("itemId") or "")]
        source_map = db.get_source_info_by_my_item_ids(my_ids, my_shop_id) if my_ids else {}
        items = []
        for r in rows:
            mid = canonical_my_item_id(r.get("itemId") or "")
            info = source_map.get(mid) or {}
            items.append({
                "itemId": mid,
                "title": r.get("title") or "",
                "price": r.get("price") or "",
                "_source_item_id": info.get("source_item_id") or "-",
                "_source_shop_id": info.get("source_shop_id") or "-",
                "_created_at": (r.get("published_at") or "").strip() or (info.get("created_at") or "").strip() or "-",
                "_db_id": info.get("id"),
                "_relay_chat": info.get("relay_chat", 0),
                "_keyword_category": info.get("keyword_category", "") or "",
                "_my_shop_row_id": r.get("id"),
                "_collector_username": (info.get("collector_username") or "").strip() or "",
                "_platform": info.get("platform", "xianyu"),
            })
        items.sort(key=_shop_item_sort_key)
        setattr(main_window, f"{tab_prefix}_shop_items_cache", items)
        setattr(main_window, f"{tab_prefix}_shop_page", 1)
        setattr(main_window, f"{tab_prefix}_published_source", "db")
        main_window.last_my_shop_id_for_published = my_shop_id
        _render_shop_page(main_window)
        _update_publish_filter_counts(main_window)
        if total_count > 0:
            _mgmt_log(main_window, f"【已发布】共 {total_count} 条，已加载第 1 页（每页{page_sz}条）。", tab_prefix)
    except Exception as e:
        _mgmt_log(main_window, f"【已发布】从数据库读取失败: {type(e).__name__}: {e}", tab_prefix)
        tbl.setRowCount(0)


def _apply_shop_items_to_table(main_window, result):
    """主线程：将本店 API 结果写入数据库 my_shop_items，再缓存并渲染当前页，源商品ID/采集时间从 collected_items 补全"""
    if not result.get("success"):
        _mgmt_log(main_window, f"获取本店商品失败: {result.get('error', '未知')}")
        return
    items = result.get("items") or []
    total_count_from_api = result.get("total_count_from_api")  # 闲鱼 API 返回的 totalCount（在售总数）
    # 优先使用发起同步时传回的 my_shop_id，与写库/查 publish_record 一致，避免回调时标签或 cookie 已切换
    my_shop_id = (result.get("my_shop_id") or "").strip() or _resolve_my_shop_id(main_window)
    if not my_shop_id and items:
        _mgmt_log(main_window, "【同步商品】未获取到店铺ID（unb），未写入数据库；请先登录后再拉取。")
        items = []
    elif my_shop_id:
        try:
            db = _db(main_window)
            # 若 API 显示总数大于本次拉取数，说明被分页截断，仅合并不删；否则以本次同步为准，删除库中不同步的记录
            truncated = total_count_from_api is not None and total_count_from_api > len(items)
            db.save_my_shop_items_from_api(my_shop_id, items, full_replace=not truncated)
            main_window.last_my_shop_id_for_published = my_shop_id
            if truncated:
                _mgmt_log(main_window, f"【同步商品】本次拉取 {len(items)} 条（API 显示在售约 {total_count_from_api} 条，可能为接口分页上限）。已合并写入，未删除未拉取到的记录。")
            elif items:
                _mgmt_log(main_window, f"【同步商品】以同步数据为准，已覆盖数据库共 {len(items)} 条；已发列表与数量仅显示本次同步商品。")
            else:
                _mgmt_log(main_window, "【同步商品】接口返回 0 条，已以同步为准清空该店铺在库已发记录；列表为空。")
        except Exception as e:
            _mgmt_log(main_window, f"【同步商品】写入数据库失败: {type(e).__name__}: {e}")
    # 同步后直接用当前 my_shop_id 加载已发并渲染（不走延后刷新，避免 _resolve_my_shop_id 取不到），列5/6 写入 UserRole，双击可打开
    if my_shop_id:
        main_window.collected_mgmt_publish_filter = "published"
        _load_published_list_with_shop_id(main_window, my_shop_id, "collected_mgmt")
    _recalc_count_stats_then_update_filter_counts(main_window, async_run=False)


def _invalidate_collected_mgmt_cache(main_window):
    """发布/删除等操作后清空全部与待发布的首页缓存，下次进入时用全量或差额重新拉取。"""
    for key in ("_collected_mgmt_page1_cache_all", "_collected_mgmt_page1_cache_pending",
                "_collected_mgmt_cache_max_updated_at_all", "_collected_mgmt_cache_max_updated_at_pending"):
        setattr(main_window, key, None)


def _apply_db_list_result(main_window, data: dict):
    """主线程：异步载入完成后，将全部/待发布列表结果应用到表格。data = {tab_prefix, publish_filter, total_count, items, error?, page?, only_total?}。"""
    if not data or not isinstance(data, dict):
        return
    if data.get("error"):
        tab_prefix = data.get("tab_prefix") or "collected_mgmt"
        _mgmt_log(main_window, f"加载失败: {data['error']}", tab_prefix)
        return
    tab_prefix = data.get("tab_prefix") or "collected_mgmt"
    if _get_publish_filter(main_window) != data.get("publish_filter"):
        return
    main_window._refresh_tab_prefix = tab_prefix
    # 仅更新总数（后台 COUNT 完成后回调，不覆盖当前页数据）
    if data.get("only_total"):
        setattr(main_window, f"{tab_prefix}_db_total_count", data.get("total_count", 0))
        _update_publish_filter_counts(main_window)
        _render_db_page(main_window)
        return
    setattr(main_window, f"{tab_prefix}_db_total_count", data.get("total_count", 0))
    items = data.get("items") or []
    # 传递 is_1688 标记到渲染逻辑
    if data.get("is_1688"):
        setattr(main_window, f"{tab_prefix}_is_1688", True)
    else:
        setattr(main_window, f"{tab_prefix}_is_1688", False)
    _apply_db_items_to_table(main_window, items, data.get("publish_filter") or "pending", page=data.get("page"))
    if data.get("page") is None:
        _update_publish_filter_counts(main_window)
    # 分页加载：不写缓存，下次进入或切换回来仍只查当前页
    pf = data.get("publish_filter")
    if tab_prefix == "collected_mgmt" and pf in ("all", "pending"):
        setattr(main_window, "_collected_mgmt_page1_cache_all", None)
        setattr(main_window, "_collected_mgmt_cache_max_updated_at_all", None)
        setattr(main_window, "_collected_mgmt_page1_cache_pending", None)
        setattr(main_window, "_collected_mgmt_cache_max_updated_at_pending", None)


def _apply_analytics_load_result(main_window, data: dict):
    """主线程：应用子线程加载的数据分析结果并渲染表格。"""
    tab_prefix = data.get("tab_prefix", "collected_analytics")
    publish_filter = data.get("publish_filter", "onsale")
    cache_attr = "collected_analytics_onsale_cache" if publish_filter == "onsale" else "collected_analytics_pulloff_cache"
    items = data.get("items") or []
    analysis_time = data.get("analysis_time")
    totals = data.get("totals") or {}
    detail_pull_records = data.get("detail_pull_records") or {}
    updated_at_map = data.get("updated_at_map") or {}
    sell_stats_map = data.get("sell_stats_map") or {}
    error = data.get("error")
    tbl = getattr(main_window, f"{tab_prefix}_table", None)
    if not tbl:
        return
    main_window._refresh_tab_prefix = tab_prefix
    if error:
        _mgmt_log(main_window, "【%s】加载失败: %s" % ("在售" if publish_filter == "onsale" else "已下架", error), tab_prefix)
        tbl.setRowCount(0)
        return
    if items:
        setattr(main_window, cache_attr, items)
        if analysis_time is not None:
            _mgmt_log(main_window, "【%s】已从数据库加载最近快照，共 %d 条（分析时间 %s）。" % (
                "在售" if publish_filter == "onsale" else "已下架", len(items), analysis_time or ""), tab_prefix)
    setattr(main_window, "_analytics_detail_pull_records", detail_pull_records)
    setattr(main_window, "_analytics_page_updated_at_map", updated_at_map)
    setattr(main_window, "_analytics_page_sell_stats_map", sell_stats_map)
    tbl.setColumnCount(12)
    headers = ["双击全选id", "标题", "价格", "城市", "类目", "浏览量", "收藏", "想要", "评论", "销售件数", "销售金额", "发布时间"]
    headers[5] = "浏览量 %s" % totals.get("browse", 0)
    headers[6] = "收藏 %s" % totals.get("favor", 0)
    headers[7] = "想要 %s" % totals.get("want", 0)
    headers[8] = "评论 %s" % totals.get("comment", 0)
    headers[9] = "销售件数 %s" % totals.get("sale_count", 0)
    headers[10] = "销售金额 %s" % ("%.2f" % totals.get("sale_amount", 0) if totals.get("sale_amount") is not None else "0")
    tbl.setHorizontalHeaderLabels(headers)
    setattr(main_window, "collected_analytics_shop_page", data.get("page", 1))
    setattr(main_window, "collected_analytics_shop_total_count", len(items))
    hint = getattr(main_window, "collected_analytics_empty_hint", None)
    if not items:
        setattr(main_window, "collected_analytics_cache_is_full", False)
        tbl.setRowCount(0)
        _mgmt_log(main_window, "【%s】请点击「执行」从闲鱼拉回当前店铺数据。" % ("在售" if publish_filter == "onsale" else "已下架"), tab_prefix)
        if hint:
            hint.setText("请点击「执行」从闲鱼拉回当前店铺的在售/已下架数据。")
            hint.show()
    else:
        setattr(main_window, "collected_analytics_cache_is_full", True)
        setattr(main_window, "collected_analytics_published_source", "api")
        if hint:
            hint.hide()
        _render_shop_page(main_window)
    # 用完后清掉当前页 map，翻页时由 table_render 按需再查
    setattr(main_window, "_analytics_page_updated_at_map", None)
    setattr(main_window, "_analytics_page_sell_stats_map", None)


def _refresh_table(main_window, tab_prefix: str = "collected_mgmt", from_cache_only: bool = False):
    """刷新列表。
    from_cache_only=True 时：仅用已有缓存渲染，不请求数据库，切换全部/待发/已发/失败不卡顿；需点「刷新页面」才拉库更新。
    全部/待发布：工作线程+信号，子线程用只读连接查库，结果通过 signal 回主线程更新，主线程不阻塞。
    数据分析（在售/已下架）：子线程加载快照+日汇总+详情拉取+当前页发布时间/销售，主线程只做渲染，减轻卡顿。"""
    main_window._refresh_tab_prefix = tab_prefix
    tbl = getattr(main_window, f"{tab_prefix}_table", None)
    if not tbl:
        return
    publish_filter = _get_publish_filter(main_window)
    # 平台选择：仅商品管理页支持切换（待发/全部采集），已发布是共享的
    platform = getattr(main_window, "collected_mgmt_platform", "xianyu") if tab_prefix == "collected_mgmt" else "xianyu"
    is_1688 = (platform == "1688" and publish_filter in ("all", "pending"))
    # 数据分析页仅「在售」「已下架」：子线程加载所有数据后信号回主线程渲染
    if tab_prefix == "collected_analytics":
        my_shop_id = _resolve_my_shop_id(main_window)
        cache_attr = "collected_analytics_onsale_cache" if publish_filter == "onsale" else "collected_analytics_pulloff_cache"
        items = getattr(main_window, cache_attr, []) or []
        if not my_shop_id:
            tbl.setColumnCount(12)
            tbl.setHorizontalHeaderLabels(["双击全选id", "标题", "价格", "城市", "类目", "浏览量", "收藏", "想要", "评论", "销售件数", "销售金额", "发布时间"])
            tbl.setRowCount(0)
            return
        page_sz = _get_page_size(main_window)
        page = getattr(main_window, "collected_analytics_shop_page", 1) or 1
        tbl.setColumnCount(12)
        tbl.setRowCount(1)
        tbl.setItem(0, 0, QTableWidgetItem("加载中…"))
        tbl.setSpan(0, 0, 1, 12)

        def _load_analytics_in_worker():
            try:
                db = _db(main_window)
                if not items:
                    loaded, analysis_time = db.get_latest_analytics_snapshot(my_shop_id, publish_filter)
                    items_out = loaded or []
                    analysis_time_out = analysis_time
                else:
                    items_out = items
                    analysis_time_out = None
                from db.db_count_stats import get_analytics_daily_totals
                totals = get_analytics_daily_totals(db, my_shop_id, publish_filter)
                detail_pull_records = db.get_detail_pull_records() if getattr(db, "get_detail_pull_records", None) else {}
                updated_at_map = {}
                sell_stats_map = {}
                if items_out:
                    start = (page - 1) * page_sz
                    page_items = items_out[start : start + page_sz]
                    ids = [str(it.get("itemId") or "") for it in page_items if it.get("itemId")]
                    if ids:
                        updated_at_map = db.get_my_shop_item_updated_at_map(my_shop_id, ids) or {}
                        if getattr(db, "get_sell_stats_by_item_ids", None):
                            sell_stats_map = db.get_sell_stats_by_item_ids(my_shop_id, ids) or {}
                main_window.collected_analytics_load_result.emit({
                    "tab_prefix": tab_prefix,
                    "publish_filter": publish_filter,
                    "items": items_out,
                    "analysis_time": analysis_time_out,
                    "totals": totals,
                    "detail_pull_records": detail_pull_records,
                    "updated_at_map": updated_at_map,
                    "sell_stats_map": sell_stats_map,
                    "page": page,
                    "error": None,
                })
            except Exception as e:
                main_window.collected_analytics_load_result.emit({
                    "tab_prefix": tab_prefix,
                    "publish_filter": publish_filter,
                    "items": [],
                    "totals": {},
                    "detail_pull_records": {},
                    "updated_at_map": {},
                    "sell_stats_map": {},
                    "page": 1,
                    "error": "%s: %s" % (type(e).__name__, e),
                })

        threading.Thread(target=_load_analytics_in_worker, daemon=True).start()
        return
    # 商品管理「已下架」：复用本地数据快照，表头与已发完全一致（11 列）
    if tab_prefix == "collected_mgmt" and publish_filter == "pulloff":
        tbl.setColumnCount(11)
        tbl.setHorizontalHeaderLabels(["双击全选id", "来源", "标题", "关键字分类", "创建分类", "源商品ID", "本店商品ID", "采集人", "采集时间", "转聊", "编辑"])
        my_shop_id = _resolve_my_shop_id(main_window)
        if not my_shop_id:
            _mgmt_log(main_window, "【已下架】未识别到当前店铺ID；请先打开对应店铺的 IM 页或登录后再试。", tab_prefix)
            setattr(main_window, "collected_mgmt_shop_items_cache", [])
            setattr(main_window, "collected_mgmt_pulloff_full_cache", [])
            setattr(main_window, "collected_mgmt_shop_total_count", 0)
            setattr(main_window, "collected_mgmt_shop_page", 1)
            tbl.setRowCount(0)
            _update_publish_filter_counts(main_window)
            return
        try:
            db = _db(main_window)
            raw_list, analysis_time = db.get_latest_analytics_snapshot(my_shop_id, "pulloff")
            items = convert_pulloff_raw_to_shop_items(main_window, raw_list or [], my_shop_id)
            setattr(main_window, "collected_mgmt_pulloff_full_cache", items)
            setattr(main_window, "collected_mgmt_published_source", "snapshot")
            main_window.last_my_shop_id_for_published = my_shop_id
            page_sz = _get_page_size(main_window)
            total = len(items)
            setattr(main_window, "collected_mgmt_shop_total_count", total)
            setattr(main_window, "collected_mgmt_shop_page", 1)
            setattr(main_window, "collected_mgmt_shop_items_cache", items[:page_sz])
            _render_shop_page(main_window)
            _update_publish_filter_counts(main_window)
            if total > 0:
                _mgmt_log(main_window, "【已下架】已从数据库快照加载，共 %d 条（分析时间 %s）。" % (total, analysis_time or ""), tab_prefix)
            else:
                _mgmt_log(main_window, "【已下架】暂无快照。请先到「小店数据」页切到「已下架」并点「更新数据」拉取。", tab_prefix)
        except Exception as e:
            _mgmt_log(main_window, "【已下架】加载快照失败: %s" % e, tab_prefix)
            setattr(main_window, "collected_mgmt_shop_items_cache", [])
            setattr(main_window, "collected_mgmt_pulloff_full_cache", [])
            setattr(main_window, "collected_mgmt_shop_total_count", 0)
            tbl.setRowCount(0)
        _update_publish_filter_counts(main_window)
        return
    elif publish_filter == "published":
        tbl.setColumnCount(11)
        tbl.setHorizontalHeaderLabels(["双击全选id", "来源", "标题", "关键字分类", "创建分类", "源商品ID", "本店商品ID", "采集人", "发布时间", "转聊", "编辑"])
    elif publish_filter == "all":
        # 全部采集：统一列名，1688和闲鱼显示格式一致
        tbl.setColumnCount(9)
        tbl.setHorizontalHeaderLabels(["双击全选id", "来源", "标题", "关键字分类", "创建分类", "关联店铺", "采集人", "采集时间", "转聊"])
        tbl.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
    elif publish_filter == "failed":
        tbl.setColumnCount(9)
        tbl.setHorizontalHeaderLabels(["双击全选id", "来源", "标题", "关键字分类", "创建分类", "源商品ID", "采集人", "采集时间", "失败原因"])
    else:
        # 待发采集：统一列名，1688和闲鱼显示格式一致
        tbl.setColumnCount(11)
        tbl.setHorizontalHeaderLabels(["双击全选id", "来源", "标题", "关键字分类", "创建分类", "源商品ID", "本店商品ID", "关联店铺", "采集人", "采集时间", "转聊"])
    # 仅用缓存渲染，不请求数据库（切换全部/待发/已发/失败不卡顿；点「刷新页面」才拉库）
    if from_cache_only and tab_prefix == "collected_mgmt":
        if publish_filter == "published":
            _render_shop_page(main_window)
            return
        if publish_filter == "failed":
            items = getattr(main_window, f"{tab_prefix}_db_items_cache", None) or []
            if not items:
                tbl.setRowCount(0)
                _mgmt_log(main_window, "【发布失败】点击「刷新页面」加载数据", tab_prefix)
            else:
                _render_db_page(main_window)
            return
        if publish_filter in ("all", "pending"):
            # 只用本筛选的首页缓存，不沿用 db_items_cache（可能是「全部」时留下的，会导致待发误显全部）
            cache_key = "_collected_mgmt_page1_cache_all" if publish_filter == "all" else "_collected_mgmt_page1_cache_pending"
            page1_cache = getattr(main_window, cache_key, None)
            if not page1_cache:
                tbl.setRowCount(0)
                setattr(main_window, f"{tab_prefix}_db_items_cache", [])
                setattr(main_window, f"{tab_prefix}_db_total_count", 0)
                label = "全部采集" if publish_filter == "all" else "待发"
                _mgmt_log(main_window, f"【{label}】点击「刷新页面」加载数据", tab_prefix)
                return
            page_sz = _get_page_size(main_window)
            setattr(main_window, f"{tab_prefix}_db_items_cache", list(page1_cache)[:page_sz])
            setattr(main_window, f"{tab_prefix}_db_page", 1)
            total = getattr(main_window, f"{tab_prefix}_db_total_count", len(page1_cache))
            setattr(main_window, f"{tab_prefix}_db_total_count", total)
            _render_db_page(main_window)
            return
        return
    if publish_filter == "failed":
        platform = getattr(main_window, "collected_mgmt_platform", "xianyu")
        if platform == "1688":
            # 1688：从 item1688 表加载发布失败列表（last_publish_fail_at 非空），与闲鱼分开
            try:
                db = _db(main_window)
                total_count = db.get_item1688_fail_count()
                if total_count == 0:
                    tbl.setRowCount(0)
                    _mgmt_log(main_window, "【发布失败】暂无失败记录（上次发布全部成功或尚未发布）", tab_prefix)
                    _update_publish_filter_counts(main_window)
                    return
                try:
                    from ui_tab_collected_mgmt import _load_publish_fail_reasons
                    _load_publish_fail_reasons(main_window)
                except Exception:
                    pass
                page_sz = _get_page_size(main_window)
                all_rows = db.get_item1688_fail_list(limit=min(total_count, 5000), offset=0)
                for r in all_rows:
                    r["_is_1688"] = True
                setattr(main_window, f"{tab_prefix}_db_items_cache", all_rows)
                setattr(main_window, f"{tab_prefix}_db_total_count", len(all_rows))
                setattr(main_window, f"{tab_prefix}_db_page", 1)
                setattr(main_window, f"{tab_prefix}_is_1688", True)
                total_pages = max(1, (len(all_rows) + page_sz - 1) // page_sz)
                _mgmt_log(main_window, f"已加载第 1 页（发布失败 共 {len(all_rows)} 条），每页{page_sz}条，共 {total_pages} 页", tab_prefix)
                _render_db_page(main_window)
            except Exception as e:
                _mgmt_log(main_window, f"【发布失败】加载失败: {type(e).__name__}: {e}", tab_prefix)
                tbl.setRowCount(0)
            _update_publish_filter_counts(main_window)
            return
        # 闲鱼：从 collected_mgmt_last_publish_fail_ids + collected_items 加载
        fail_ids = getattr(main_window, "collected_mgmt_last_publish_fail_ids", None) or set()
        if not fail_ids:
            tbl.setRowCount(0)
            _mgmt_log(main_window, "【发布失败】暂无失败记录（上次发布全部成功或尚未发布）", tab_prefix)
            _update_publish_filter_counts(main_window)
            return
        try:
            from ui_tab_collected_mgmt import _load_publish_fail_reasons
            _load_publish_fail_reasons(main_window)
        except Exception:
            pass
        collect_ids, source_item_ids = parse_fail_ids(fail_ids)
        try:
            db = _db(main_window)
            rows_by_id = db.get_collected_items_by_ids_list(collect_ids) if collect_ids else []
            rows_by_sid = db.get_collected_items_by_source_item_ids_list(source_item_ids) if source_item_ids else []
            seen_ids = set()
            all_rows = []
            for r in rows_by_id:
                if r.get("is_deleted"):
                    continue
                i = r.get("id")
                if i not in seen_ids:
                    seen_ids.add(i)
                    all_rows.append(r)
            for r in rows_by_sid:
                if r.get("is_deleted"):
                    continue
                i = r.get("id")
                if i not in seen_ids:
                    seen_ids.add(i)
                    all_rows.append(r)
            all_rows.sort(key=lambda x: int(x.get("id") or 0), reverse=True)
            allowed_names = get_pending_allowed_collector_usernames(db)
            un = (allowed_names[0] or "").strip() if allowed_names else ""
            if not un:
                all_rows = []
            elif all_rows:
                all_rows = [
                    r for r in all_rows
                    if (r.get("collector_username") or "").strip() == un
                ]
            setattr(main_window, f"{tab_prefix}_db_items_cache", all_rows)
            setattr(main_window, f"{tab_prefix}_db_total_count", len(all_rows))
            setattr(main_window, f"{tab_prefix}_db_page", 1)
            page_sz = _get_page_size(main_window)
            total_pages = max(1, (len(all_rows) + page_sz - 1) // page_sz)
            _mgmt_log(main_window, f"已加载第 1 页（发布失败 共 {len(all_rows)} 条），每页{page_sz}条，共 {total_pages} 页", tab_prefix)
            _render_db_page(main_window)
        except Exception as e:
            _mgmt_log(main_window, f"【发布失败】加载失败: {type(e).__name__}: {e}", tab_prefix)
            tbl.setRowCount(0)
        _update_publish_filter_counts(main_window)
        return
    if publish_filter == "published":
        my_shop_id = _resolve_my_shop_id(main_window)
        if not my_shop_id:
            _mgmt_log(main_window, "【已发布】未识别到当前店铺ID；请先打开对应店铺的 IM 页（与昵称同源会带出 uid）或登录后再试。", tab_prefix)
            tbl.setRowCount(0)
            if tab_prefix == "collected_analytics":
                hint = getattr(main_window, "collected_analytics_empty_hint", None)
                if hint:
                    hint.setText("未识别到当前店铺 ID，无法加载已发布列表。请先打开对应店铺的 IM 页，或登录后获取 Cookie 中的 unb（店铺 ID）。")
                    hint.show()
            return
        try:
            db = _db(main_window)
            nick_map = _get_shop_id_to_nickname(main_window)
            current_nick = nick_map.get(my_shop_id) or my_shop_id
            _mgmt_log(main_window, f"【已发布】当前店铺：{current_nick}（unb={my_shop_id}）", tab_prefix)
            has_unb = hasattr(main_window, "cookie_dict") and bool(main_window.cookie_dict and main_window.cookie_dict.get("unb"))
            if not has_unb:
                _mgmt_log(main_window, "【已发布】当前 Cookie 无 unb，使用选中标签的店铺ID 从数据库直接读取。", tab_prefix)
            _mgmt_log(main_window, "【已发布】正在从数据库 my_shop_items 直接读取…", tab_prefix)
            page_sz = _get_page_size(main_window)
            total_count = db.get_my_shop_items_count(my_shop_id)
            setattr(main_window, f"{tab_prefix}_shop_total_count", total_count)
            rows = db.get_my_shop_items(my_shop_id, limit=page_sz, offset=0)
            my_ids = [canonical_my_item_id(r.get("itemId") or "") for r in rows if canonical_my_item_id(r.get("itemId") or "")]
            source_map = db.get_source_info_by_my_item_ids(my_ids, my_shop_id) if my_ids else {}
            items = []
            for r in rows:
                mid = canonical_my_item_id(r.get("itemId") or "")
                info = source_map.get(mid) or {}
                items.append({
                    "itemId": mid,
                    "title": r.get("title") or "",
                    "price": r.get("price") or "",
                    "_source_item_id": info.get("source_item_id") or "-",
                    "_source_shop_id": info.get("source_shop_id") or "-",
                    "_created_at": (r.get("published_at") or "").strip() or (info.get("created_at") or "").strip() or "-",
                    "_db_id": info.get("id"),
                    "_relay_chat": info.get("relay_chat", 0),
                    "_keyword_category": info.get("keyword_category", "") or "",
                    "_my_shop_row_id": r.get("id"),
                    "_collector_username": (info.get("collector_username") or "").strip() or "",
                    "_platform": info.get("platform", "xianyu"),
                })
            items.sort(key=_shop_item_sort_key)
            if tab_prefix == "collected_analytics":
                _merge_item_detail_cache_into_items(main_window, items)
                main_window.collected_analytics_cache_is_full = False
            setattr(main_window, f"{tab_prefix}_shop_items_cache", items)
            setattr(main_window, f"{tab_prefix}_shop_page", 1)
            setattr(main_window, f"{tab_prefix}_published_source", "db")
            main_window.last_my_shop_id_for_published = my_shop_id
            _render_shop_page(main_window)
            _update_publish_filter_counts(main_window)
            if total_count > 0:
                _mgmt_log(main_window, f"【已发布】共 {total_count} 条，已加载第 1 页（每页{page_sz}条）。", tab_prefix)
                if tab_prefix == "collected_analytics":
                    hint = getattr(main_window, "collected_analytics_empty_hint", None)
                    if hint:
                        hint.hide()
            else:
                _mgmt_log(main_window, "【已发布】数据库 my_shop_items 暂无记录，列表为空。请先到「本店商品管理」页点击「同步商品」从闲鱼拉取并写入数据库。", tab_prefix)
                if tab_prefix == "collected_analytics":
                    hint = getattr(main_window, "collected_analytics_empty_hint", None)
                    if hint:
                        hint.setText("暂无已发布数据。请先到「本店商品管理」页点击「同步商品」从闲鱼拉取本店在售商品并写入数据库。")
                        hint.show()
        except Exception as e:
            _mgmt_log(main_window, f"【已发布】从数据库读取失败: {type(e).__name__}: {e}", tab_prefix)
            tbl.setRowCount(0)
        return
    # 全部、待发布：工作线程+信号。有首页缓存时用差额补齐（只拉 updated_at > cache_max 的条），否则全量拉第一页
    if publish_filter in ("all", "pending"):
        label = "全部" if publish_filter == "all" else "待发"
        db = _db(main_window)
        page_sz = _get_page_size(main_window)
        status = None if publish_filter == "all" else "pending"
        use_main = getattr(main_window, "collected_mgmt_use_main_on_next_refresh", False)
        if use_main:
            setattr(main_window, "collected_mgmt_use_main_on_next_refresh", False)
        exclude_collect_ids, exclude_source_item_ids = ([], [])
        if publish_filter == "pending":
            fail_ids = getattr(main_window, "collected_mgmt_last_publish_fail_ids", None) or set()
            exclude_collect_ids, exclude_source_item_ids = parse_fail_ids(fail_ids)
        cache_key = "_collected_mgmt_page1_cache_all" if publish_filter == "all" else "_collected_mgmt_page1_cache_pending"
        updated_key = "_collected_mgmt_cache_max_updated_at_all" if publish_filter == "all" else "_collected_mgmt_cache_max_updated_at_pending"
        page1_cache = getattr(main_window, cache_key, None)
        cache_max_updated = getattr(main_window, updated_key, None)
        # 分页加载：只查当前页，不使用缓存与差额（避免全量或 5000 条差额导致慢）
        use_delta = False
        _mgmt_log(main_window, f"【分页加载】正在从数据库加载{label}第 1 页（每页{page_sz}条）…", tab_prefix)
        tbl.setRowCount(0)

        def _load_in_worker():
            try:
                # 1688 平台：直接查询 item1688 表；待发按采集人权限过滤（与闲鱼一致：超管看全部，其余只看自己及名下）
                if is_1688:
                    # 全部：不传 publish_status；待发：仅 采集人 = 当前登录 username
                    status_1688 = None if publish_filter == "all" else 0
                    pending_usernames_1688 = get_pending_allowed_collector_usernames(db) if publish_filter == "pending" else None
                    total_count = db.get_item1688_count(
                        publish_status=status_1688,
                        collector_usernames=pending_usernames_1688,
                        user_id=None,
                    )
                    items = db.get_item1688_list(
                        publish_status=status_1688,
                        collector_usernames=pending_usernames_1688,
                        user_id=None,
                        limit=page_sz,
                        offset=0,
                        list_only=True
                    )
                    # 标记为 1688 数据，供后续渲染使用
                    for item in items:
                        item["_is_1688"] = True
                    main_window.collected_mgmt_db_list_result.emit({
                        "tab_prefix": tab_prefix,
                        "publish_filter": publish_filter,
                        "total_count": total_count,
                        "items": list(items or []),
                        "is_1688": True,
                    })
                    return
                # 闲鱼：全部不按人筛；待发仅 采集人 = 当前登录 username（不传 scope_user_ids）
                pending_usernames = get_pending_allowed_collector_usernames(db) if publish_filter == "pending" else None
                if use_delta:
                    include_deleted_all = (publish_filter == "all")
                    total_count = db.get_collected_count(
                        publish_status=status,
                        include_deleted=include_deleted_all,
                        exclude_collect_ids=exclude_collect_ids if publish_filter == "pending" else None,
                        exclude_source_item_ids=exclude_source_item_ids if publish_filter == "pending" else None,
                        pending_collector_usernames=pending_usernames,
                        scope_user_ids=None,
                    )
                    delta = db.get_collected_items_updated_after(
                        cache_max_updated,
                        publish_status=status,
                        include_deleted=include_deleted_all,
                        exclude_collect_ids=exclude_collect_ids if publish_filter == "pending" else None,
                        exclude_source_item_ids=exclude_source_item_ids if publish_filter == "pending" else None,
                        list_only=True,
                        limit=5000,
                        pending_collector_usernames=pending_usernames,
                        scope_user_ids=None,
                    )
                    if not delta:
                        # 无增量时直接用缓存作为第一页，不再查 publish_record，加快切换
                        first_page = list(page1_cache)[:page_sz]
                        new_max = cache_max_updated
                    else:
                        delta_ids = {r["id"] for r in delta}
                        cache_by_id = {r["id"]: dict(r) for r in page1_cache}
                        for r in delta:
                            cache_by_id[r["id"]] = dict(r)
                        # 全部采集保留已标记删除的；待发才从合并结果里剔除 is_deleted
                        if publish_filter == "pending":
                            for rid, r in list(cache_by_id.items()):
                                if r.get("is_deleted"):
                                    del cache_by_id[rid]
                        if publish_filter == "pending" and cache_by_id:
                            published_map = db.get_published_shops_by_collect_ids(list(cache_by_id.keys()))
                            for cid in published_map:
                                cache_by_id.pop(cid, None)
                        merged = sorted(cache_by_id.values(), key=lambda x: -(int(x.get("id") or 0)))
                        first_page = merged[:page_sz]
                        new_max = max((x.get("updated_at") or "") for x in first_page) if first_page else cache_max_updated
                    main_window.collected_mgmt_db_list_result.emit({
                        "tab_prefix": tab_prefix,
                        "publish_filter": publish_filter,
                        "total_count": total_count,
                        "items": first_page,
                        "cache_max_updated_at": new_max,
                    })
                elif use_main:
                    # 先只查当前页，立即显示；总数后台再查
                    include_deleted_all = (publish_filter == "all")
                    items = db.get_collected_items(
                        limit=page_sz, offset=0, publish_status=status,
                        include_deleted=include_deleted_all,
                        exclude_collect_ids=exclude_collect_ids if publish_filter == "pending" else None,
                        exclude_source_item_ids=exclude_source_item_ids if publish_filter == "pending" else None,
                        list_only=(publish_filter in ("all", "pending")),
                        pending_collector_usernames=pending_usernames,
                        scope_user_ids=None,
                    )
                    main_window.collected_mgmt_db_list_result.emit({
                        "tab_prefix": tab_prefix,
                        "publish_filter": publish_filter,
                        "total_count": -1,
                        "items": list(items or []),
                    })
                    total_count = db.get_collected_count(
                        publish_status=status,
                        include_deleted=include_deleted_all,
                        exclude_collect_ids=exclude_collect_ids if publish_filter == "pending" else None,
                        exclude_source_item_ids=exclude_source_item_ids if publish_filter == "pending" else None,
                        pending_collector_usernames=pending_usernames,
                        scope_user_ids=None,
                    )
                    main_window.collected_mgmt_db_list_result.emit({
                        "tab_prefix": tab_prefix,
                        "publish_filter": publish_filter,
                        "total_count": total_count,
                        "only_total": True,
                    })
                else:
                    # 先只查当前页 20 条，立即显示；总数 COUNT 放后台再查，避免全表 COUNT 卡住首屏
                    include_deleted_all = (publish_filter == "all")
                    items = db.get_collected_items(
                        limit=page_sz, offset=0, publish_status=status,
                        include_deleted=include_deleted_all,
                        exclude_collect_ids=exclude_collect_ids if publish_filter == "pending" else None,
                        exclude_source_item_ids=exclude_source_item_ids if publish_filter == "pending" else None,
                        list_only=True,
                        pending_collector_usernames=pending_usernames,
                        scope_user_ids=None,
                    )
                    main_window.collected_mgmt_db_list_result.emit({
                        "tab_prefix": tab_prefix,
                        "publish_filter": publish_filter,
                        "total_count": -1,
                        "items": list(items or []),
                    })
                    total_count = db.get_collected_count(
                        publish_status=status,
                        include_deleted=include_deleted_all,
                        exclude_collect_ids=exclude_collect_ids if publish_filter == "pending" else None,
                        exclude_source_item_ids=exclude_source_item_ids if publish_filter == "pending" else None,
                        pending_collector_usernames=pending_usernames,
                        scope_user_ids=None,
                    )
                    main_window.collected_mgmt_db_list_result.emit({
                        "tab_prefix": tab_prefix,
                        "publish_filter": publish_filter,
                        "total_count": total_count,
                        "only_total": True,
                    })
            except Exception as e:
                main_window.collected_mgmt_db_list_result.emit({
                    "tab_prefix": tab_prefix,
                    "publish_filter": publish_filter,
                    "total_count": 0,
                    "items": [],
                    "error": f"{type(e).__name__}: {e}",
                })

        threading.Thread(target=_load_in_worker, daemon=True).start()
        return
    # 其他筛选（如已发布按店铺）：仍同步查
    try:
        db = _db(main_window)
        page_sz = _get_page_size(main_window)
        my_shop_id = _resolve_my_shop_id(main_window)
        total_count = db.get_collected_count(my_shop_id=my_shop_id or None, publish_status=publish_filter)
        items = db.get_collected_items(
            my_shop_id=my_shop_id or None,
            limit=page_sz,
            offset=0,
            publish_status=publish_filter,
        )
        setattr(main_window, f"{tab_prefix}_db_total_count", total_count)
        _apply_db_items_to_table(main_window, items, publish_filter)
        _update_publish_filter_counts(main_window)
    except Exception as e:
        _mgmt_log(main_window, f"刷新失败: {type(e).__name__}: {e}", tab_prefix)


def _do_pull_api_update(main_window):
    """手动从闲鱼 API 拉取：已发=在售并合并到已发布列表；已下架=拉取已下架并写入快照（与小店数据共用逻辑）。"""
    from .analytics import _do_analytics_fetch_list_api
    if _get_publish_filter(main_window) == "pulloff":
        _do_analytics_fetch_list_api(main_window, "pulloff")
        return
    main_window._get_web_cookie_then(lambda: _refresh_table_from_shop_api(main_window))


def _refresh_table_from_shop_api(main_window):
    """用「在售」接口（页面内 fetch）拉取本店在售商品，写入 my_shop_items 并刷新已发布列表。支持约 3000 条，替代原 mtop.idle.web.xyh.item.list（约 1000 上限）。"""
    if not main_window._need_cookie():
        return
    # 必须用「当前标签页」对应的店铺 id：fetch 在当前页执行 credentials:include，拉到的就是该页店铺的数据；写库和查 publish_record 用同一 id 才能对上
    my_shop_id = _resolve_my_shop_id(main_window)
    if not my_shop_id:
        _mgmt_log(main_window, "请先登录，Cookie 中需有 unb（店铺 ID）")
        main_window.collected_mgmt_table.setRowCount(0)
        return
    cookie_str = getattr(main_window, "cookie_str", "") or ""
    if not cookie_str:
        _mgmt_log(main_window, "【同步商品】请先登录并获取 Cookie 后再同步。")
        return
    v = main_window._current_webview() if callable(getattr(main_window, "_current_webview", None)) else getattr(main_window, "_current_webview", None)
    if not v or not (v.page() if hasattr(v, "page") else None):
        _mgmt_log(main_window, "【同步商品】无可用页面，请保持 IM 闲鱼页再点「同步商品」（与订单同步同一用法）。")
        return
    try:
        from xianyu_browser_helpers import build_analytics_onsale_request, parse_analytics_list_response
    except ImportError as e:
        _mgmt_log(main_window, "【同步商品】无法导入: %s" % e)
        return
    url, body_str = build_analytics_onsale_request(cookie_str, 1)
    if not url:
        _mgmt_log(main_window, "【同步商品】Cookie 缺少 _m_h5_tk，无法生成签名。")
        return
    _mgmt_log(main_window, "【同步商品】正在用「在售」接口在页面内拉取（可同步约 3000 条）…")
    all_items = []
    max_pages = 150
    poll_interval_ms = 350
    max_attempts = 45

    def do_page(page_num):
        u, b = build_analytics_onsale_request(cookie_str, page_num)
        if not u:
            main_window.collected_mgmt_shop_result.emit({"success": False, "error": "构建请求失败", "items": []})
            return
        _mgmt_log(main_window, "【同步商品】第 %d 页 页面内 fetch…" % page_num)
        url_esc = json.dumps(u)
        body_esc = json.dumps(b)
        script = (
            "window.__xianyuAnalyticsListJson = null;"
            "fetch(" + url_esc + ", { method: 'POST', body: " + body_esc + ", credentials: 'include', "
            "headers: { 'Content-Type': 'application/x-www-form-urlencoded' } })"
            ".then(function(r){ return r.text(); })"
            ".then(function(t){ window.__xianyuAnalyticsListJson = t; })"
            ".catch(function(){ window.__xianyuAnalyticsListJson = '__ERROR__'; });"
        )
        v.page().runJavaScript(script, lambda _: None)

        def poll(attempt=0):
            if attempt >= max_attempts:
                _mgmt_log(main_window, "【同步商品】请求超时，请确认 IM 页已登录后重试。")
                main_window.collected_mgmt_shop_result.emit({"success": False, "error": "请求超时", "items": []})
                return
            def on_val(val):
                if val is None or (isinstance(val, str) and not (val.strip() or val == "__ERROR__")):
                    QTimer.singleShot(poll_interval_ms, lambda: poll(attempt + 1))
                    return
                if val == "__ERROR__":
                    _mgmt_log(main_window, "【同步商品】获取失败: 网络或跨域错误，请确认在 IM 闲鱼页。")
                    main_window.collected_mgmt_shop_result.emit({"success": False, "error": "网络或跨域错误", "items": []})
                    return
                resp = parse_analytics_list_response(val)
                if not resp.get("success"):
                    _mgmt_log(main_window, "【同步商品】接口拒绝: %s" % resp.get("error", "未知"))
                    main_window.collected_mgmt_shop_result.emit({"success": False, "error": resp.get("error", "未知"), "items": []})
                    return
                page_items = resp.get("items") or []
                all_items.extend(page_items)
                _mgmt_log(main_window, "【同步商品】第 %d 页 共 %d 条，累计 %d 条" % (page_num, len(page_items), len(all_items)))
                if resp.get("next_page") and page_num < max_pages:
                    QTimer.singleShot(200, lambda: do_page(page_num + 1))
                else:
                    main_window.collected_mgmt_shop_result.emit({
                        "success": True,
                        "items": all_items,
                        "total_count_from_api": len(all_items),
                        "my_shop_id": my_shop_id,
                    })
            if v and v.page():
                v.page().runJavaScript("window.__xianyuAnalyticsListJson", on_val)
        QTimer.singleShot(poll_interval_ms, lambda: poll(0))

    do_page(1)


def _load_shop_page(main_window, page: int):
    """已发布模式从数据库加载指定页。使用 _refresh_tab_prefix。数据分析页若已整体排序则只翻页不重新查库。"""
    prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    if _get_publish_filter(main_window) != "published":
        return
    my_shop_id = getattr(main_window, "last_my_shop_id_for_published", None)
    if not my_shop_id:
        return
    # 数据分析页已整体排序时，缓存为全量，只改页码并刷新表格
    if prefix == "collected_analytics" and getattr(main_window, "collected_analytics_cache_is_full", False):
        setattr(main_window, f"{prefix}_shop_page", page)
        _render_shop_page(main_window)
        return
    db = _db(main_window)
    page_sz = _get_page_size(main_window)
    rows = db.get_my_shop_items(my_shop_id, limit=page_sz, offset=(page - 1) * page_sz)
    my_ids = [canonical_my_item_id(r.get("itemId") or "") for r in rows if canonical_my_item_id(r.get("itemId") or "")]
    source_map = db.get_source_info_by_my_item_ids(my_ids, my_shop_id) if my_ids else {}
    items = []
    for r in rows:
        mid = canonical_my_item_id(r.get("itemId") or "")
        info = source_map.get(mid) or {}
        items.append({
            "itemId": mid,
            "title": r.get("title") or "",
            "price": r.get("price") or "",
            "_source_item_id": info.get("source_item_id") or "-",
            "_source_shop_id": info.get("source_shop_id") or "-",
            "_created_at": (r.get("published_at") or "").strip() or (info.get("created_at") or "").strip() or "-",
            "_db_id": info.get("id"),
            "_relay_chat": info.get("relay_chat", 0),
            "_keyword_category": info.get("keyword_category", "") or "",
            "_my_shop_row_id": r.get("id"),
            "_collector_username": (info.get("collector_username") or "").strip() or "",
            "_platform": info.get("platform", "xianyu"),
        })
    items.sort(key=_shop_item_sort_key)
    if prefix == "collected_analytics":
        _merge_item_detail_cache_into_items(main_window, items)
        main_window.collected_analytics_cache_is_full = False
    setattr(main_window, f"{prefix}_shop_items_cache", items)
    setattr(main_window, f"{prefix}_shop_page", page)
    _render_shop_page(main_window)


def _shop_prev_page(main_window):
    """已发布/在售/已下架模式：上一页。使用 _refresh_tab_prefix。"""
    prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    if _get_publish_filter(main_window) not in ("published", "onsale", "pulloff"):
        return
    page = getattr(main_window, f"{prefix}_shop_page", 1)
    if page <= 1:
        return
    pf = _get_publish_filter(main_window)
    if getattr(main_window, f"{prefix}_published_source", None) == "db" and pf == "published":
        _load_shop_page(main_window, page - 1)
    elif prefix == "collected_mgmt" and pf == "pulloff":
        page_sz = _get_page_size(main_window)
        full = getattr(main_window, "collected_mgmt_pulloff_full_cache", []) or []
        setattr(main_window, f"{prefix}_shop_page", page - 1)
        start = (page - 2) * page_sz
        setattr(main_window, f"{prefix}_shop_items_cache", full[start : start + page_sz])
        _render_shop_page(main_window)
    else:
        setattr(main_window, f"{prefix}_shop_page", page - 1)
        _render_shop_page(main_window)


def _load_db_page(main_window, page: int):
    """从数据库加载指定页（全部/待发布/发布失败）。全部/待发在子线程查库避免卡死，结果通过 signal 回主线程。"""
    prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    publish_filter = _get_publish_filter(main_window)
    if publish_filter == "published":
        return
    if publish_filter == "failed":
        setattr(main_window, f"{prefix}_db_page", page)
        _render_db_page(main_window)
        return
    db = _db(main_window)
    page_sz = _get_page_size(main_window)
    offset = (page - 1) * page_sz
    is_1688 = getattr(main_window, f"{prefix}_is_1688", False)
    if is_1688:
        # 1688：待发仅按采集人 = 当前登录 username
        status_1688 = None if publish_filter == "all" else 0
        pending_usernames_1688 = get_pending_allowed_collector_usernames(db) if publish_filter == "pending" else None
        items = db.get_item1688_list(
            publish_status=status_1688,
            collector_usernames=pending_usernames_1688,
            user_id=None,
            limit=page_sz,
            offset=offset,
            list_only=True
        )
        for item in items:
            item["_is_1688"] = True
        items = list(items)
        items.sort(key=lambda x: int(x.get("id") or 0), reverse=True)
        setattr(main_window, f"{prefix}_db_items_cache", items)
        setattr(main_window, f"{prefix}_db_page", page)
        _render_db_page(main_window)
        return
    # 全部采集/待发：在子线程查库，避免大表 OFFSET 卡死主线程
    total_count = getattr(main_window, f"{prefix}_db_total_count", 0)
    tab_prefix = prefix
    pf = publish_filter

    def _worker():
        try:
            if pf == "all":
                items = db.get_collected_items(
                    limit=page_sz, offset=offset, publish_status=None, list_only=True, include_deleted=True,
                )
            elif pf == "pending":
                fail_ids = getattr(main_window, "collected_mgmt_last_publish_fail_ids", None) or set()
                exclude_collect_ids, exclude_source_item_ids = parse_fail_ids(fail_ids)
                pending_usernames = get_pending_allowed_collector_usernames(db)
                items = db.get_collected_items(
                    limit=page_sz, offset=offset, publish_status="pending",
                    exclude_collect_ids=exclude_collect_ids or None,
                    exclude_source_item_ids=exclude_source_item_ids or None,
                    list_only=True,
                    pending_collector_usernames=pending_usernames,
                    scope_user_ids=None,
                )
            else:
                my_shop_id = _resolve_my_shop_id(main_window)
                items = db.get_collected_items(
                    my_shop_id=my_shop_id or None,
                    limit=page_sz,
                    offset=offset,
                    publish_status=pf,
                )
            main_window.collected_mgmt_db_list_result.emit({
                "tab_prefix": tab_prefix,
                "publish_filter": pf,
                "total_count": total_count,
                "items": list(items or []),
                "page": page,
            })
        except Exception as e:
            main_window.collected_mgmt_db_list_result.emit({
                "tab_prefix": tab_prefix,
                "publish_filter": pf,
                "total_count": total_count,
                "items": [],
                "page": page,
                "error": f"{type(e).__name__}: {e}",
            })

    _mgmt_log(main_window, f"【分页加载】正在加载第 {page} 页…", tab_prefix)
    threading.Thread(target=_worker, daemon=True).start()


def _db_prev_page(main_window):
    """待发布/全部模式：上一页。使用 _refresh_tab_prefix。"""
    prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    if _get_publish_filter(main_window) == "published":
        return
    page = getattr(main_window, f"{prefix}_db_page", 1)
    if page <= 1:
        return
    _load_db_page(main_window, page - 1)


def _db_next_page(main_window):
    """待发布/全部模式：下一页。使用 _refresh_tab_prefix。"""
    prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    if _get_publish_filter(main_window) == "published":
        return
    page = getattr(main_window, f"{prefix}_db_page", 1)
    page_sz = _get_page_size(main_window)
    total = getattr(main_window, f"{prefix}_db_total_count", 0)
    total_pages = max(1, (total + page_sz - 1) // page_sz)
    if page >= total_pages:
        return
    _load_db_page(main_window, page + 1)


def _shop_next_page(main_window):
    """已发布/在售/已下架模式：下一页。使用 _refresh_tab_prefix。"""
    prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    if _get_publish_filter(main_window) not in ("published", "onsale", "pulloff"):
        return
    page = getattr(main_window, f"{prefix}_shop_page", 1)
    page_sz = _get_page_size(main_window)
    pf = _get_publish_filter(main_window)
    if getattr(main_window, f"{prefix}_published_source", None) == "db" and pf == "published":
        total = getattr(main_window, f"{prefix}_shop_total_count", 0)
        total_pages = max(1, (total + page_sz - 1) // page_sz)
        if page >= total_pages:
            return
        _load_shop_page(main_window, page + 1)
    elif prefix == "collected_mgmt" and pf == "pulloff":
        full = getattr(main_window, "collected_mgmt_pulloff_full_cache", []) or []
        total_pages = max(1, (len(full) + page_sz - 1) // page_sz)
        if page >= total_pages:
            return
        setattr(main_window, f"{prefix}_shop_page", page + 1)
        start = page * page_sz
        setattr(main_window, f"{prefix}_shop_items_cache", full[start : start + page_sz])
        _render_shop_page(main_window)
    else:
        if prefix == "collected_analytics":
            cache_attr = "collected_analytics_onsale_cache" if pf == "onsale" else "collected_analytics_pulloff_cache"
            items = getattr(main_window, cache_attr, []) or []
        else:
            items = getattr(main_window, f"{prefix}_shop_items_cache", []) or []
        total_pages = max(1, (len(items) + page_sz - 1) // page_sz)
        if page >= total_pages:
            return
        setattr(main_window, f"{prefix}_shop_page", page + 1)
        _render_shop_page(main_window)
