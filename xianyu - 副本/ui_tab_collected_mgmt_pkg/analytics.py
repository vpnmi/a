# 数据分析页：在售/已下架拉取、写入快照（按店铺、分析时间，可与次日对比）
from __future__ import annotations

import json

from PyQt6.QtCore import QTimer

from db.db_collected import canonical_my_item_id
from . import common
from .table_render import _render_shop_page

_db = common._db
_mgmt_log = common._mgmt_log
_get_publish_filter = common._get_publish_filter
_resolve_my_shop_id = common._resolve_my_shop_id
_bind_collected_mgmt_to_current_im_tab = common._bind_collected_mgmt_to_current_im_tab

_ANALYTICS_SORTABLE_COLUMNS = (2, 3, 4, 5, 7)
# 在售/已下架 12 列：价格、城市、类目、浏览量、收藏、想要、评论、销售件数、销售金额、发布时间 可点击排序
_ANALYTICS_ONSALE_SORTABLE_COLUMNS = (2, 3, 4, 5, 6, 7, 8, 9, 10, 11)


def _analytics_sort_key(it, col: int):
    """返回用于排序的数值，缺省或非数字视为 0。（已发布 9 列用）"""
    if col == 2:
        v = it.get("browseCnt")
    elif col == 3:
        v = it.get("soldCnt")
    elif col == 4:
        v = it.get("wantCnt")
    elif col == 5:
        v = it.get("collectCnt")
    elif col == 7:
        v = it.get("price")
    else:
        return 0
    if v is None or (isinstance(v, str) and (v.strip() == "" or v == "-")):
        return 0
    try:
        if col == 7:
            return float(v)
        return int(v)
    except (TypeError, ValueError):
        return 0


def _analytics_onsale_sort_key(it, col: int, sell_stats_map: dict, updated_at_map: dict):
    """在售/已下架 12 列排序用 key：价格(2)、城市(3)、类目(4)、浏览量(5)、收藏(6)、想要(7)、评论(8)、销售件数(9)、销售金额(10)、发布时间(11)。"""
    item_id = str(it.get("itemId") or "")
    if col == 2:  # 价格
        v = it.get("price")
        try:
            return (0, float(v)) if v is not None and str(v).strip() else (1, 0.0)
        except (TypeError, ValueError):
            return (1, 0.0)
    if col == 3:  # 城市
        return (str(it.get("city") or "").strip() or "\xff")
    if col == 4:  # 类目
        return (str(it.get("category") or "").strip() or "\xff")
    if col == 5:  # 浏览量
        return int(it.get("browseCount") or 0)
    if col == 6:  # 收藏
        return int(it.get("collectNum") or 0)
    if col == 7:  # 想要
        return int(it.get("favorNum") or 0)
    if col == 8:  # 评论
        return int(it.get("commentNum") or 0)
    if col == 9:  # 销售件数
        return sell_stats_map.get(item_id, (0, 0.0))[0]
    if col == 10:  # 销售金额
        return sell_stats_map.get(item_id, (0, 0.0))[1]
    if col == 11:  # 发布时间
        ts = updated_at_map.get(item_id) or it.get("createTime") or it.get("publishTime") or ""
        return (str(ts) if ts else "").strip() or "\xff"
    return 0


def _on_analytics_header_clicked(main_window, col: int):
    """数据分析页表头单击：已发布按库排序；在售/已下架对当前缓存按列排序，点击同列切换升/降序。"""
    pf = _get_publish_filter(main_window)
    # 在售/已下架 12 列：价格～发布时间 点击切换升降序
    if pf in ("onsale", "pulloff") and col in _ANALYTICS_ONSALE_SORTABLE_COLUMNS:
        main_window._refresh_tab_prefix = "collected_analytics"
        cache_attr = "collected_analytics_onsale_cache" if pf == "onsale" else "collected_analytics_pulloff_cache"
        items = list(getattr(main_window, cache_attr, []) or [])
        if not items:
            return
        my_shop_id = getattr(main_window, "last_my_shop_id_for_published", None) or getattr(main_window, "_collected_mgmt_bound_my_shop_id", None) or _resolve_my_shop_id(main_window)
        sell_stats_map = {}
        updated_at_map = {}
        if my_shop_id:
            try:
                db = _db(main_window)
                ids = [str(it.get("itemId") or "").strip() for it in items if str(it.get("itemId") or "").strip()]
                if ids:
                    updated_at_map = db.get_my_shop_item_updated_at_map(my_shop_id, ids) or {}
                    if getattr(db, "get_sell_stats_by_item_ids", None):
                        sell_stats_map = db.get_sell_stats_by_item_ids(my_shop_id, ids) or {}
            except Exception:
                pass
        prev_col = getattr(main_window, "collected_analytics_sort_column", None)
        prev_asc = getattr(main_window, "collected_analytics_sort_asc", True)
        asc = not prev_asc if prev_col == col else True
        main_window.collected_analytics_sort_column = col
        main_window.collected_analytics_sort_asc = asc
        items.sort(key=lambda it: _analytics_onsale_sort_key(it, col, sell_stats_map, updated_at_map), reverse=not asc)
        setattr(main_window, cache_attr, items)
        main_window.collected_analytics_shop_page = 1
        _render_shop_page(main_window)
        return
    # 已发布：从数据库拉取后按列排序
    if col not in _ANALYTICS_SORTABLE_COLUMNS:
        return
    if pf != "published":
        return
    main_window._refresh_tab_prefix = "collected_analytics"
    my_shop_id = getattr(main_window, "last_my_shop_id_for_published", None)
    if not my_shop_id:
        return
    db = _db(main_window)
    total_count = db.get_my_shop_items_count(my_shop_id)
    if total_count <= 0:
        return
    # 从数据库拉取全部已发布，做整体排序
    rows = db.get_my_shop_items(my_shop_id, limit=min(total_count, 50000), offset=0)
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
            "_created_at": r.get("updated_at") or "-",
            "_db_id": info.get("id"),
            "_relay_chat": info.get("relay_chat", 0),
            "_keyword_category": info.get("keyword_category", "") or "",
            "_my_shop_row_id": r.get("id"),
        })
    _merge_item_detail_cache_into_items(main_window, items)
    prev_col = getattr(main_window, "collected_analytics_sort_column", None)
    prev_asc = getattr(main_window, "collected_analytics_sort_asc", True)
    asc = not prev_asc if prev_col == col else True
    main_window.collected_analytics_sort_column = col
    main_window.collected_analytics_sort_asc = asc
    items.sort(key=lambda it: _analytics_sort_key(it, col), reverse=not asc)
    main_window.collected_analytics_shop_items_cache = items
    main_window.collected_analytics_cache_is_full = True
    main_window.collected_analytics_shop_page = 1
    _render_shop_page(main_window)


def _apply_analytics_list_result(main_window, result: dict, mode: str, my_shop_id: str = None):
    """主线程：在售/已下架 API 拉取完成后写入各自独立缓存、写入数据库快照（含分析时间），并刷新表格。"""
    main_window._refresh_tab_prefix = "collected_analytics"
    if not result.get("success"):
        _mgmt_log(main_window, "【%s】拉取失败: %s" % (mode, result.get("error", "未知")), "collected_analytics")
        return
    items = result.get("items") or []
    if mode == "在售":
        main_window.collected_analytics_onsale_cache = items
        atype = "onsale"
    else:
        main_window.collected_analytics_pulloff_cache = items
        atype = "pulloff"
    # 有店铺且同步成功就写入快照（含 0 条），否则刷新/切页会从 DB 载入旧快照
    if my_shop_id:
        try:
            db = _db(main_window)
            db.save_analytics_snapshot(my_shop_id, atype, items)
            _mgmt_log(main_window, "【%s】已写入数据库快照（分析时间已记录，可与次日对比）。" % mode, "collected_analytics")
            # 当日 6 列汇总写入计数表（0 条时全为 0）
            browse = sum(int(it.get("browseCount") or 0) for it in items)
            favor = sum(int(it.get("collectNum") or 0) for it in items)
            want = sum(int(it.get("favorNum") or 0) for it in items)
            comment = sum(int(it.get("commentNum") or 0) for it in items)
            item_ids = [str(it.get("itemId") or "").strip() for it in items if str(it.get("itemId") or "").strip()]
            sale_count_total = 0
            sale_amount_total = 0.0
            if item_ids and getattr(db, "get_sell_stats_by_item_ids", None):
                sell_map = db.get_sell_stats_by_item_ids(my_shop_id, item_ids) or {}
                for _iid, (cnt, amt) in sell_map.items():
                    sale_count_total += cnt
                    sale_amount_total += amt
            from db.db_count_stats import set_analytics_daily_totals
            set_analytics_daily_totals(db, my_shop_id, atype, {
                "browse": browse, "favor": favor, "want": want, "comment": comment,
                "sale_count": sale_count_total, "sale_amount": sale_amount_total,
            })
        except Exception as e:
            _mgmt_log(main_window, "【%s】写入快照失败: %s" % (mode, e), "collected_analytics")
    main_window.collected_analytics_cache_is_full = True
    main_window.collected_analytics_shop_page = 1
    main_window.collected_analytics_shop_total_count = len(items)
    main_window.collected_analytics_published_source = "api"
    hint = getattr(main_window, "collected_analytics_empty_hint", None)
    if hint:
        hint.hide()
    _render_shop_page(main_window)
    # 执行完成后立即更新表头汇总（从计数表读）
    if my_shop_id and getattr(main_window, "collected_analytics_table", None):
        try:
            from db.db_count_stats import get_analytics_daily_totals
            totals = get_analytics_daily_totals(_db(main_window), my_shop_id, atype)
            tbl = main_window.collected_analytics_table
            if tbl.columnCount() >= 11:
                tbl.setHorizontalHeaderLabels([
                    "双击全选id", "标题", "价格", "城市", "类目",
                    "浏览量 %s" % totals.get("browse", 0),
                    "收藏 %s" % totals.get("favor", 0),
                    "想要 %s" % totals.get("want", 0),
                    "评论 %s" % totals.get("comment", 0),
                    "销售件数 %s" % totals.get("sale_count", 0),
                    "销售金额 %s" % ("%.2f" % totals.get("sale_amount", 0) if totals.get("sale_amount") else "0"),
                    "发布时间",
                ])
        except Exception:
            pass
    _mgmt_log(main_window, "【%s】执行完成，共 %d 条，已全部展示（不分页）。" % (mode, len(items)), "collected_analytics")
    # 已下架拉取成功后同步到商品管理「已下架」：写入 full_cache，若当前正在看商品管理已下架则刷新表格
    if mode == "已下架" and my_shop_id and result.get("success") and items:
        from .refresh import convert_pulloff_raw_to_shop_items, _get_page_size
        from .filters import _update_publish_filter_counts
        converted = convert_pulloff_raw_to_shop_items(main_window, items, my_shop_id)
        main_window.collected_mgmt_pulloff_full_cache = converted
        if getattr(main_window, "_refresh_tab_prefix", None) == "collected_mgmt" and _get_publish_filter(main_window) == "pulloff":
            main_window.collected_mgmt_shop_total_count = len(converted)
            main_window.collected_mgmt_shop_page = 1
            page_sz = _get_page_size(main_window)
            main_window.collected_mgmt_shop_items_cache = converted[:page_sz]
            main_window.collected_mgmt_published_source = "snapshot"
            _render_shop_page(main_window)
            _update_publish_filter_counts(main_window)


def _do_analytics_fetch_list_api(main_window, publish_filter: str):
    """数据分析页：在售/已下架点击「执行」时，与订单同步一致：在页面内 fetch(credentials:include) 拉回全部数据；成功后按当前店铺写入快照。"""
    main_window._refresh_tab_prefix = "collected_analytics"
    mode = "在售" if publish_filter == "onsale" else "已下架"
    _mgmt_log(main_window, "【%s】执行中：获取 Cookie，随后在页面内拉取（与订单同步相同）…" % mode, "collected_analytics")
    try:
        _bind_collected_mgmt_to_current_im_tab(main_window)
    except Exception:
        pass

    def after():
        if not getattr(main_window, "_need_cookie", lambda: True)():
            return
        cookie_str = getattr(main_window, "cookie_str", "") or ""
        if not cookie_str:
            _mgmt_log(main_window, "【%s】请先登录并获取 Cookie 后再执行。" % mode, "collected_analytics")
            return
        v = main_window._current_webview() if callable(getattr(main_window, "_current_webview", None)) else getattr(main_window, "_current_webview", None)
        if not v or not (v.page() if hasattr(v, "page") else None):
            _mgmt_log(main_window, "【%s】无可用页面，请保持 IM 闲鱼页再点「执行」（与订单同步同一用法）。" % mode, "collected_analytics")
            return
        my_shop_id = _resolve_my_shop_id(main_window) or ""
        try:
            from xianyu_browser_helpers import (
                build_analytics_onsale_request,
                build_analytics_pulloff_request,
                parse_analytics_list_response,
            )
        except ImportError as e:
            _mgmt_log(main_window, "【%s】无法导入: %s" % (mode, e), "collected_analytics")
            return
        build_fn = build_analytics_onsale_request if publish_filter == "onsale" else build_analytics_pulloff_request
        url, body_str = build_fn(cookie_str, 1)
        if not url:
            _mgmt_log(main_window, "【%s】Cookie 缺少 _m_h5_tk，无法生成签名。" % mode, "collected_analytics")
            return
        all_items = []
        max_pages = 150
        poll_interval_ms = 350
        max_attempts = 45

        def do_page(page_num):
            u, b = build_fn(cookie_str, page_num)
            if not u:
                _apply_analytics_list_result(main_window, {"success": False, "error": "构建请求失败", "items": []}, mode, my_shop_id)
                return
            _mgmt_log(main_window, "【%s】发起请求 第 %d 页（页面内 fetch，与订单同步一致）…" % (mode, page_num), "collected_analytics")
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
                    _mgmt_log(main_window, "【%s】请求超时，请确认 IM 页已登录后重试。" % mode, "collected_analytics")
                    _apply_analytics_list_result(main_window, {"success": False, "error": "请求超时", "items": []}, mode, my_shop_id)
                    return
                def on_val(val):
                    if val is None or (isinstance(val, str) and not (val.strip() or val == "__ERROR__")):
                        QTimer.singleShot(poll_interval_ms, lambda: poll(attempt + 1))
                        return
                    if val == "__ERROR__":
                        _mgmt_log(main_window, "【%s】获取失败: 网络或跨域错误，请确认在 IM 闲鱼页。" % mode, "collected_analytics")
                        _apply_analytics_list_result(main_window, {"success": False, "error": "网络或跨域错误", "items": []}, mode, my_shop_id)
                        return
                    resp = parse_analytics_list_response(val)
                    if not resp.get("success"):
                        _mgmt_log(main_window, "【%s】接口拒绝: %s" % (mode, resp.get("error", "未知")), "collected_analytics")
                        _apply_analytics_list_result(main_window, {"success": False, "error": resp.get("error", "未知"), "items": []}, mode, my_shop_id)
                        return
                    page_items = resp.get("items") or []
                    all_items.extend(page_items)
                    _mgmt_log(main_window, "【%s】第 %d 页 共 %d 条，累计 %d 条" % (mode, page_num, len(page_items), len(all_items)), "collected_analytics")
                    if resp.get("next_page") and page_num < max_pages:
                        QTimer.singleShot(200, lambda: do_page(page_num + 1))
                    else:
                        _apply_analytics_list_result(main_window, {"success": True, "items": all_items}, mode, my_shop_id)
                if v and v.page():
                    v.page().runJavaScript("window.__xianyuAnalyticsListJson", on_val)
            QTimer.singleShot(poll_interval_ms, lambda: poll(0))

        do_page(1)

    main_window._get_web_cookie_then(after)
