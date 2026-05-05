# 表格渲染与勾选/右键/复制/全选：从 ui_tab_collected_mgmt 拆出
from __future__ import annotations

from PyQt6.QtWidgets import (
    QWidget,
    QHBoxLayout,
    QLabel,
    QCheckBox,
    QPushButton,
    QTableWidgetItem,
    QApplication,
    QMenu,
)
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction, QBrush, QColor

from . import common


def _open_edit_test_with_item(main_window, item_id: str):
    """已发布页「编辑」：直接弹窗编辑（含标题/描述/价格/商品图片顺序），不切换功能区。"""
    if not item_id or not str(item_id).strip():
        return
    try:
        from .edit_item_dialog import show_edit_item_dialog
        show_edit_item_dialog(main_window, str(item_id).strip())
    except Exception as e:
        from loguru import logger
        logger.warning("打开编辑弹窗失败: %s", e)
        logger.exception(e)


def _render_shop_page(main_window):
    """根据当前页渲染已发布商品列表。使用 _refresh_tab_prefix 区分本店管理/数据分析。在售/已下架独立、不分页、全量展示。"""
    prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    pf = common._get_publish_filter(main_window, prefix) if prefix else None
    if prefix == "collected_analytics":
        if pf == "onsale":
            items = getattr(main_window, "collected_analytics_onsale_cache", []) or []
        elif pf == "pulloff":
            items = getattr(main_window, "collected_analytics_pulloff_cache", []) or []
        else:
            items = getattr(main_window, f"{prefix}_shop_items_cache", []) or []
    elif prefix == "collected_mgmt" and pf == "pulloff":
        # 已下架：当前页来自 shop_items_cache，但 total/分页用 full_cache；此处用 full 按页切片以便页码与数据一致
        items = getattr(main_window, "collected_mgmt_pulloff_full_cache", []) or []
    else:
        items = getattr(main_window, f"{prefix}_shop_items_cache", []) or []
    keyword = common._get_search_keyword(main_window)
    if keyword:
        items = [i for i in items if common._item_matches_search(i, keyword, "shop")]
    page = getattr(main_window, f"{prefix}_shop_page", 1)
    page_sz = common._get_page_size(main_window)
    # 在售/已下架：与商品管理一致，按 100/300/500 分页展示
    if prefix == "collected_analytics" and pf in ("onsale", "pulloff"):
        total = len(items)
        total_pages = max(1, (total + page_sz - 1) // page_sz)
        page = max(1, min(page, total_pages))
        setattr(main_window, f"{prefix}_shop_page", page)
        start = (page - 1) * page_sz
        end = min(start + page_sz, total)
        page_items = items[start:end]
    # 数据分析页已发：按页切片（已移除，保留分支兼容）
    elif prefix == "collected_analytics" and getattr(main_window, "collected_analytics_cache_is_full", False):
        total = len(items)
        total_pages = max(1, (total + page_sz - 1) // page_sz)
        page = max(1, min(page, total_pages))
        setattr(main_window, f"{prefix}_shop_page", page)
        start = (page - 1) * page_sz
        end = min(start + page_sz, total)
        page_items = items[start:end]
    else:
        if getattr(main_window, f"{prefix}_published_source", None) == "db":
            total = getattr(main_window, f"{prefix}_shop_total_count", 0)
        elif prefix == "collected_mgmt" and common._get_publish_filter(main_window, prefix) == "pulloff":
            total = getattr(main_window, "collected_mgmt_shop_total_count", 0)
        else:
            total = len(items)
        total_pages = max(1, (total + page_sz - 1) // page_sz)
        page = max(1, min(page, total_pages))
        setattr(main_window, f"{prefix}_shop_page", page)
        if getattr(main_window, f"{prefix}_published_source", None) == "db":
            page_items = items
        else:
            start = (page - 1) * page_sz
            end = min(start + page_sz, total)
            page_items = items[start:end]
    tbl = getattr(main_window, f"{prefix}_table", None)
    if not tbl:
        return
    tbl.setRowCount(0)
    tbl.setRowCount(len(page_items))
    is_analytics_12col = prefix == "collected_analytics" and tbl.columnCount() == 12
    is_analytics_9col = prefix == "collected_analytics" and tbl.columnCount() in (9, 10, 12)
    # 优先用子线程预加载的详情拉取记录，避免主线程再查远程库
    detail_pull_records = (getattr(main_window, "_analytics_detail_pull_records", None) if is_analytics_12col else None) or {}
    if is_analytics_12col and not detail_pull_records:
        detail_pull_records = common._load_detail_pull_records(main_window) or {}
    my_shop_id = getattr(main_window, "last_my_shop_id_for_published", None) or ""
    if prefix == "collected_analytics" and not my_shop_id:
        my_shop_id = getattr(main_window, "_collected_mgmt_bound_my_shop_id", None) or common._resolve_my_shop_id(main_window) or ""
    scope_keys_shop = [str(my_shop_id) + "|" + str(it.get("itemId") or "") for it in page_items] if my_shop_id and not is_analytics_9col else []
    custom_cat_map_shop = common._db(main_window).get_custom_categories_batch("shop_item", scope_keys_shop) if scope_keys_shop else {}
    # 数据分析在售/已下架：优先用子线程预加载的当前页 map，否则再查库
    updated_at_map = getattr(main_window, "_analytics_page_updated_at_map", None) or {}
    sell_stats_map = getattr(main_window, "_analytics_page_sell_stats_map", None) or {}
    if is_analytics_9col and my_shop_id and not updated_at_map and not sell_stats_map:
        try:
            ids = [str(it.get("itemId") or "") for it in page_items if it.get("itemId")]
            if ids:
                updated_at_map = common._db(main_window).get_my_shop_item_updated_at_map(my_shop_id, ids) or {}
                if getattr(common._db(main_window), "get_sell_stats_by_item_ids", None):
                    sell_stats_map = common._db(main_window).get_sell_stats_by_item_ids(my_shop_id, ids) or {}
        except Exception:
            pass
    for i, it in enumerate(page_items):
        item_id = str(it.get("itemId") or "")
        title = (it.get("title") or "")[:50]
        if len(it.get("title") or "") > 50:
            title += "..."
        source_id = it.get("_source_item_id", "-")
        source_shop_id = it.get("_source_shop_id", "-")
        created_at = it.get("_created_at", "-")
        relay_chat = it.get("_relay_chat", 0)
        keyword_cat = it.get("_keyword_category", "") or ""
        db_id = it.get("_db_id")
        platform = it.get("_platform", "xianyu")
        platform_display = "1688" if platform == "1688" else "闲鱼"
        scope_key_shop = (str(my_shop_id) + "|" + item_id) if my_shop_id else ""
        custom_cat_shop = custom_cat_map_shop.get(scope_key_shop, "") or ""
        row_data = {"id": db_id, "title": it.get("title", ""), "source_item_id": source_id, "source_shop_id": source_shop_id, "my_item_id": item_id,
                    "created_at": created_at, "relay_chat": relay_chat, "_from_shop_api": True, "platform": platform}
        # 有采集记录（从待发布发布过）则显示采集 id；仅同步来的用 my_shop_items 表主键显示为 -id
        if db_id is not None and str(db_id).strip():
            id_display = str(db_id)
        else:
            row_id = it.get("_my_shop_row_id")
            id_display = "-%s" % row_id if row_id is not None else (item_id or "-")
        tbl.setCellWidget(i, 0, _make_id_checkbox_widget(row_data, id_display))
        # 第 1 列：来源（闲鱼/1688）
        tbl.setItem(i, 1, QTableWidgetItem(platform_display))
        tbl.setItem(i, 2, QTableWidgetItem(title))
        if is_analytics_9col:
            def _fmt9(v):
                if v is None and v != 0:
                    return "-"
                if isinstance(v, str) and (v.strip() == ""):
                    return "-"
                return str(v)
            # 本店数据 12 列：第 1 列为标题（不显示「来源」），第 2 列为价格
            tbl.setItem(i, 1, QTableWidgetItem(title))
            pv = it.get("price")
            try:
                price_display = "%.2f" % round(float(pv), 2) if pv is not None and str(pv).strip() else _fmt9(pv)
            except (TypeError, ValueError):
                price_display = _fmt9(pv)
            tbl.setItem(i, 2, QTableWidgetItem(price_display))
            tbl.setItem(i, 3, QTableWidgetItem(_fmt9(it.get("city"))))
            tbl.setItem(i, 4, QTableWidgetItem(_fmt9(it.get("category"))))
            tbl.setItem(i, 5, QTableWidgetItem(_fmt9(it.get("browseCount"))))
            tbl.setItem(i, 6, QTableWidgetItem(_fmt9(it.get("collectNum"))))
            tbl.setItem(i, 7, QTableWidgetItem(_fmt9(it.get("favorNum"))))
            tbl.setItem(i, 8, QTableWidgetItem(_fmt9(it.get("commentNum"))))
            # 销售件数、销售金额：直接调用卖出商品数据（sell_orders 按 item_id 汇总）
            sale_count, sale_amount = sell_stats_map.get(item_id, (0, 0.0))
            tbl.setItem(i, 9, QTableWidgetItem(str(sale_count) if sale_count else "0"))
            tbl.setItem(i, 10, QTableWidgetItem("%.2f" % sale_amount if sale_amount else "0"))
            # 发布时间：最后一列，与已发布一致，优先 my_shop_items.updated_at（来自 DB 则不再 +8）
            pub_ts = updated_at_map.get(item_id) or it.get("createTime") or it.get("publishTime") or ""
            from_db = bool(pub_ts and updated_at_map.get(item_id) == pub_ts)
            tbl.setItem(i, 11, QTableWidgetItem(common._format_ts_to_beijing(pub_ts, from_db=from_db) if pub_ts else "-"))
        elif is_analytics_12col:
            def _fmt(v):
                if v is None or (isinstance(v, str) and v.strip() == ""):
                    return "-"
                return str(v)
            # 浏览量 = 接口返回值 − 本工具拉取详情次数，得到真实浏览量
            raw_browse = it.get("browseCnt")
            pull_times = detail_pull_records.get(item_id, [])
            pull_count = len(pull_times)
            try:
                browse_val = int(raw_browse) - pull_count
                browse_display = str(max(0, browse_val))
            except (TypeError, ValueError):
                browse_display = _fmt(raw_browse)
            tbl.setItem(i, 2, QTableWidgetItem(browse_display))
            tbl.setItem(i, 3, QTableWidgetItem(_fmt(it.get("soldCnt"))))
            tbl.setItem(i, 4, QTableWidgetItem(_fmt(it.get("wantCnt"))))
            tbl.setItem(i, 5, QTableWidgetItem(_fmt(it.get("collectCnt"))))
            tbl.setItem(i, 6, QTableWidgetItem(_fmt(it.get("quantity"))))
            pv = it.get("price")
            if pv is None or (isinstance(pv, str) and (pv.strip() in ("", "-"))):
                price_display = "-"
            else:
                try:
                    price_display = "%.2f" % round(float(pv), 2)
                except (TypeError, ValueError):
                    price_display = _fmt(pv)
            tbl.setItem(i, 7, QTableWidgetItem(price_display))
            tbl.setItem(i, 8, QTableWidgetItem(keyword_cat))
            custom_item_a = QTableWidgetItem(custom_cat_shop)
            custom_item_a.setData(Qt.ItemDataRole.UserRole, ("shop_item", scope_key_shop))
            tbl.setItem(i, 9, custom_item_a)
            tbl.setItem(i, 10, QTableWidgetItem(item_id))
            tbl.setItem(i, 11, QTableWidgetItem(common._format_ts_to_beijing(created_at, from_db=True)))
        else:
            # 已发：0=勾选 1=来源 2=标题 3=关键字 4=创建分类 5=源商品ID 6=本店商品ID 7=采集人 8=发布时间 9=转聊 10=编辑（无「关联店铺」列）
            tbl.setItem(i, 3, QTableWidgetItem(keyword_cat))
            custom_item_s = QTableWidgetItem(custom_cat_shop)
            custom_item_s.setData(Qt.ItemDataRole.UserRole, ("shop_item", scope_key_shop))
            tbl.setItem(i, 4, custom_item_s)
            tbl.setItem(i, 5, QTableWidgetItem(source_id))
            tbl.setItem(i, 6, QTableWidgetItem(item_id))
            collector_display = (it.get("_collector_username") or "").strip() or ""
            tbl.setItem(i, 7, QTableWidgetItem(collector_display))
            tbl.setItem(i, 8, QTableWidgetItem(common._format_ts_to_beijing(created_at, from_db=True)))
            tbl.setItem(i, 9, QTableWidgetItem("转聊" if relay_chat else ""))
            if prefix == "collected_mgmt" and tbl.columnCount() >= 11:
                btn_edit = QPushButton("编辑")
                btn_edit.setToolTip("跳转到功能区「编辑商品测试」，可获取编辑数据并提交")
                btn_edit.clicked.connect(lambda checked, mid=item_id: _open_edit_test_with_item(main_window, mid))
                tbl.setCellWidget(i, 10, btn_edit)
    # 更新分页按钮与页码标签（在售/已下架时这些按钮在 _set_publish_filter 里已隐藏）
    btn_prev = getattr(main_window, f"{prefix}_btn_prev", None)
    btn_next = getattr(main_window, f"{prefix}_btn_next", None)
    lbl_page = getattr(main_window, f"{prefix}_lbl_page", None)
    if btn_prev is not None:
        btn_prev.setEnabled(page > 1)
    if btn_next is not None:
        btn_next.setEnabled(page < total_pages)
    if lbl_page is not None:
        lbl_page.setText(f"第 {page}/{total_pages} 页" if total > 0 else "")
        if prefix == "collected_analytics" and pf in ("onsale", "pulloff"):
            lbl_page.setVisible(total > 0)
        else:
            lbl_page.setVisible(total > 0)


def _apply_db_items_to_table(main_window, items, publish_filter, page=None):
    """主线程：将当前页数据库查询结果缓存并渲染。使用 _refresh_tab_prefix。page 为 None 时表示第 1 页。"""
    prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    items = list(items)
    items.sort(key=lambda x: int(x.get("id") or 0), reverse=True)
    setattr(main_window, f"{prefix}_db_items_cache", items)
    setattr(main_window, f"{prefix}_db_page", page if page is not None else 1)
    page_sz = common._get_page_size(main_window)
    total = getattr(main_window, f"{prefix}_db_total_count", len(items))
    if total is None or total < 0:
        total = -1
    total_pages = max(1, (total + page_sz - 1) // page_sz) if total >= 0 else 1
    current_page = page if page is not None else 1
    # 判断是否为 1688 数据
    is_1688 = getattr(main_window, f"{prefix}_is_1688", False)
    if is_1688:
        label = {"all": "1688全部采集", "pending": "1688待发"}.get(publish_filter, "1688待发")
    else:
        label = {"all": "全部采集", "pending": "待发", "published": "已发"}.get(publish_filter, "待发")
    total_str = str(total) if total >= 0 else "?"
    pages_str = str(total_pages) if total >= 0 else "?"
    common._mgmt_log(main_window, f"已加载第 {current_page} 页（{label} 共 {total_str} 条），每页{page_sz}条，共 {pages_str} 页")
    _render_db_page(main_window)


def _render_db_page(main_window):
    """根据当前页渲染待发布列表。使用 _refresh_tab_prefix。"""
    prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    items = getattr(main_window, f"{prefix}_db_items_cache", []) or []
    keyword = common._get_search_keyword(main_window)
    if keyword:
        items = [i for i in items if common._item_matches_search(i, keyword, "db")]
    page = getattr(main_window, f"{prefix}_db_page", 1)
    page_sz = common._get_page_size(main_window)
    total = getattr(main_window, f"{prefix}_db_total_count", len(items))
    total_pages = max(1, (total + page_sz - 1) // page_sz)
    page = max(1, min(page, total_pages))
    setattr(main_window, f"{prefix}_db_page", page)
    # 翻页时 _load_db_page 只会把「当前页」写入 cache，此时 cache 长度 ≤ page_sz，不应再按页切片
    raw_cache = getattr(main_window, f"{prefix}_db_items_cache", []) or []
    if page > 1 and len(raw_cache) <= page_sz:
        page_items = items
    else:
        page_items = items[(page - 1) * page_sz : page * page_sz]
    tbl = getattr(main_window, f"{prefix}_table", None)
    if not tbl:
        return
    tbl.setRowCount(0)
    tbl.setRowCount(len(page_items))
    # 判断是否为 1688 数据
    is_1688 = getattr(main_window, f"{prefix}_is_1688", False)
    # 关联店铺列：从 publish_record 查每条采集被哪些店铺发布过，优先显示昵称，昵称无法获取时用 uid 兜底
    collect_ids = [row.get("id") for row in page_items if row.get("id") is not None]
    published_map = common._db(main_window).get_published_shops_by_collect_ids(collect_ids) if collect_ids else {}
    custom_cat_map = common._db(main_window).get_custom_categories_batch("collected", [str(x) for x in collect_ids]) if collect_ids else {}
    shop_id_to_nickname = common._get_shop_id_to_nickname(main_window)
    fail_ids = getattr(main_window, "collected_mgmt_last_publish_fail_ids", None) or set()
    vio_ids = getattr(main_window, "collected_mgmt_violation_skipped_ids", None) or set()
    show_red_ids = fail_ids | vio_ids
    fail_row_brush = QBrush(QColor(255, 180, 180, 90))
    red_text_brush = QBrush(QColor(200, 0, 0))
    is_all = common._get_publish_filter(main_window) == "all"
    is_failed = common._get_publish_filter(main_window) == "failed"
    vio_info = getattr(main_window, "collected_mgmt_violation_info", None) or {}
    for i, row in enumerate(page_items):
        row_id_str = str(row.get("id", ""))  # 采集时的 id（collected_items 主键）
        tbl.setCellWidget(i, 0, _make_id_checkbox_widget(row, row_id_str))
        # 第 1 列：来源（闲鱼/1688）
        platform = "1688" if row.get("_is_1688") else "闲鱼"
        tbl.setItem(i, 1, QTableWidgetItem(platform))
        title = (row.get("title") or "")[:50]
        if len(row.get("title") or "") > 50:
            title += "..."
        title_item = QTableWidgetItem(title)
        # AI 违规 / 发布失败：鼠标悬停标题时显示违规原因或失败原因
        sid = str(row.get("source_item_id") or "").strip()
        vio = vio_info.get(sid)
        if vio is None and row.get("id") is not None:
            vio = vio_info.get("id=" + str(row.get("id")))
        tip = None
        if vio and isinstance(vio, dict) and vio.get("violation_detected"):
            reason = (vio.get("violation_reason") or "").strip()
            words = vio.get("violation_words") or []
            if reason or words:
                tip = "【AI 判定违规】\n违规原因: %s\n违禁词: %s" % (reason or "无", "、".join(str(w) for w in words) if words else "无")
            else:
                tip = "【AI 判定违规】\n（未返回具体原因与违禁词，请确认 AI 配置中提示词要求模型输出 JSON 含 violation_reason、violation_words）"
        fail_reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
        fail_reason = fail_reasons.get(sid) or (fail_reasons.get("id=" + str(row.get("id"))) if row.get("id") is not None else None)
        if fail_reason:
            fail_tip = "失败原因: " + str(fail_reason).strip()
            tip = (tip + "\n\n" + fail_tip) if tip else fail_tip
        if tip:
            title_item.setToolTip(tip)
        tbl.setItem(i, 2, title_item)
        collector_display = (row.get("collector_username") or "").strip() or ""
        # 统一列名显示格式，1688和闲鱼使用相同的列名，只是数据映射不同
        # 全部/失败：9 列 — 双击全选id、来源、标题、关键字分类、创建分类、关联店铺/源商品ID、采集人、采集时间、转聊/失败原因
        # 待发：11 列 — 双击全选id、来源、标题、关键字分类、创建分类、源商品ID、本店商品ID、关联店铺、采集人、采集时间、转聊
        if is_1688:
            # 1688 数据映射到统一列名：keyword→关键字分类, vendor_id→创建分类, offer_id→源商品ID
            tbl.setItem(i, 3, QTableWidgetItem(str(row.get("keyword") or "")))
            tbl.setItem(i, 4, QTableWidgetItem(str(row.get("vendor_id") or "")))
        else:
            tbl.setItem(i, 3, QTableWidgetItem(str(row.get("keyword_category") or "")))
            # 创建分类列（列 4）：存 scope/scope_key 到 UserRole 供右键菜单使用
            scope, scope_key = "collected", str(row.get("id") or "")
            custom_cat = custom_cat_map.get(scope_key, "") or ""
            custom_item = QTableWidgetItem(custom_cat)
            custom_item.setData(Qt.ItemDataRole.UserRole, (scope, scope_key))
            tbl.setItem(i, 4, custom_item)
        if is_failed:
            # 发布失败：9 列 — 双击全选id、来源、标题、关键字分类、创建分类、源商品ID、采集人、采集时间、失败原因
            if is_1688:
                tbl.setItem(i, 5, QTableWidgetItem(str(row.get("offer_id") or "")))
            else:
                tbl.setItem(i, 5, QTableWidgetItem(str(row.get("source_item_id") or "")))
            tbl.setItem(i, 6, QTableWidgetItem(collector_display))
            tbl.setItem(i, 7, QTableWidgetItem(common._format_ts_to_beijing(row.get("created_at"), from_db=True) or ""))
            fail_reason_text = (fail_reasons.get(sid) or (fail_reasons.get("id=" + str(row.get("id"))) if row.get("id") is not None else None)) or ""
            if not (fail_reason_text and str(fail_reason_text).strip()):
                fail_reason_text = "(未记录原因)"
            tbl.setItem(i, 8, QTableWidgetItem(str(fail_reason_text).strip()))
        elif is_all:
            # 全部：9 列 — 列 5=关联店铺 6=采集人 7=采集时间 8=转聊(显示发布状态)
            if is_1688:
                # 1688 与闲鱼一致：关联店铺 = 发布过该商品的店铺（来自 publish_record）
                shop_list = published_map.get(row.get("id"), [])
                display_names = []
                for entry in shop_list:
                    if isinstance(entry, dict):
                        sid = entry.get("shop_id", "") or ""
                        name = (entry.get("nickname") or "").strip() or shop_id_to_nickname.get(sid, str(sid))
                    else:
                        sid = str(entry)
                        name = shop_id_to_nickname.get(sid, sid)
                    if sid and name and name != sid:
                        common._persist_shop_nickname_once(main_window, sid, name)
                    display_names.append(name)
                tbl.setItem(i, 5, QTableWidgetItem(" ".join(display_names) if display_names else "-"))
            else:
                shop_list = published_map.get(row.get("id"), [])
                display_names = []
                for entry in shop_list:
                    if isinstance(entry, dict):
                        sid = entry.get("shop_id", "") or ""
                        name = (entry.get("nickname") or "").strip() or shop_id_to_nickname.get(sid, str(sid))
                    else:
                        sid = str(entry)
                        name = shop_id_to_nickname.get(sid, sid)
                    if sid and name and name != sid:
                        common._persist_shop_nickname_once(main_window, sid, name)
                    display_names.append(name)
                tbl.setItem(i, 5, QTableWidgetItem(" ".join(display_names) if display_names else ""))
            tbl.setItem(i, 6, QTableWidgetItem(collector_display))
            tbl.setItem(i, 7, QTableWidgetItem(common._format_ts_to_beijing(row.get("created_at"), from_db=True) or ""))
            if is_1688:
                pub_status = "已发布" if row.get("publish_status") else "待发布"
                tbl.setItem(i, 8, QTableWidgetItem(pub_status))
            else:
                relay_chat = row.get("relay_chat", 0)
                tbl.setItem(i, 8, QTableWidgetItem("转聊" if relay_chat else ""))
        else:
            # 待发：11 列 — 双击全选id、来源、标题、关键字分类、创建分类、源商品ID、本店商品ID、关联店铺、采集人、采集时间、转聊
            if is_1688:
                # 1688: offer_id → 源商品ID
                tbl.setItem(i, 5, QTableWidgetItem(str(row.get("offer_id") or "")))
            else:
                tbl.setItem(i, 5, QTableWidgetItem(str(row.get("source_item_id") or "")))
            tbl.setItem(i, 6, QTableWidgetItem(str(row.get("my_item_id") or "-")))
            if is_1688:
                # 1688 与闲鱼一致：关联店铺 = 发布过该商品的店铺（待发时多为空，显示 -）
                shop_list = published_map.get(row.get("id"), [])
                display_names = []
                for entry in shop_list:
                    if isinstance(entry, dict):
                        sid = entry.get("shop_id", "") or ""
                        name = (entry.get("nickname") or "").strip() or shop_id_to_nickname.get(sid, str(sid))
                    else:
                        sid = str(entry)
                        name = shop_id_to_nickname.get(sid, sid)
                    if sid and name and name != sid:
                        common._persist_shop_nickname_once(main_window, sid, name)
                    display_names.append(name)
                tbl.setItem(i, 7, QTableWidgetItem(" ".join(display_names) if display_names else "-"))
            else:
                shop_list = published_map.get(row.get("id"), [])
                display_names = []
                for entry in shop_list:
                    if isinstance(entry, dict):
                        sid = entry.get("shop_id", "") or ""
                        name = (entry.get("nickname") or "").strip() or shop_id_to_nickname.get(sid, str(sid))
                    else:
                        sid = str(entry)
                        name = shop_id_to_nickname.get(sid, sid)
                    if sid and name and name != sid:
                        common._persist_shop_nickname_once(main_window, sid, name)
                    display_names.append(name)
                tbl.setItem(i, 7, QTableWidgetItem(" ".join(display_names) if display_names else ""))
            tbl.setItem(i, 8, QTableWidgetItem(collector_display))
            tbl.setItem(i, 9, QTableWidgetItem(common._format_ts_to_beijing(row.get("created_at"), from_db=True) or ""))
            if is_1688:
                pub_status = "已发布" if row.get("publish_status") else "待发布"
                tbl.setItem(i, 10, QTableWidgetItem(pub_status))
            else:
                relay_chat = row.get("relay_chat", 0)
                tbl.setItem(i, 10, QTableWidgetItem("转聊" if relay_chat else ""))
        is_fail = show_red_ids and (
            str(row.get("source_item_id") or "").strip() in show_red_ids
            or ("id=" + str(row.get("id") or "")).strip() in show_red_ids
        )
        if is_fail:
            num_cols = 9 if is_failed else (9 if is_all else 11)
            for col in range(1, num_cols):
                it = tbl.item(i, col)
                if it:
                    it.setForeground(red_text_brush)
                    it.setBackground(fail_row_brush)
    # 更新分页按钮与页码标签
    btn_prev = getattr(main_window, f"{prefix}_btn_prev", None)
    btn_next = getattr(main_window, f"{prefix}_btn_next", None)
    lbl_page = getattr(main_window, f"{prefix}_lbl_page", None)
    if btn_prev is not None:
        btn_prev.setEnabled(page > 1)
    if btn_next is not None:
        btn_next.setEnabled(page < total_pages)
    if lbl_page is not None:
        lbl_page.setText(f"第 {page}/{total_pages} 页" if total > 0 else "")
        lbl_page.setVisible(total > 0)


def _checkbox_from_cell0(widget):
    """从列 0 的 cell 控件取得勾选框（可能是 QCheckBox 本身或容器内的 QCheckBox）"""
    if widget is None:
        return None
    if isinstance(widget, QCheckBox):
        return widget
    return widget.findChild(QCheckBox) if hasattr(widget, "findChild") else None


def _make_id_checkbox_widget(row_data, id_str: str):
    """构造「口 + ID」单元格：一个 QWidget，内放勾选框 + ID 文本，row_data 存在容器上"""
    container = QWidget()
    layout = QHBoxLayout(container)
    layout.setContentsMargins(4, 0, 4, 0)
    layout.setSpacing(6)
    cb = QCheckBox()
    layout.addWidget(cb)
    layout.addWidget(QLabel(str(id_str)))
    layout.addStretch(1)
    container.setProperty("row_data", row_data)
    return container


def _get_selected_rows(main_window):
    """获取选中的行（返回 (row_index, row_data) 列表）。使用 _refresh_tab_prefix 区分本店管理/数据分析。
    全部/待发/失败：row_data 需有 id（采集记录）。已发：row_data 可能无 id 仅有 my_item_id（本店商品），删除/下架按 my_item_id 取。"""
    prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    tbl = getattr(main_window, f"{prefix}_table", None) or getattr(main_window, "collected_mgmt_table", None)
    if not tbl:
        return []
    rows = []
    for i in range(tbl.rowCount()):
        w = tbl.cellWidget(i, 0)
        if w is None:
            continue
        cb = _checkbox_from_cell0(w)
        if cb and cb.isChecked():
            data = w.property("row_data")
            if not data or not isinstance(data, dict):
                continue
            has_id = data.get("id") is not None
            my_id = (data.get("my_item_id") or data.get("itemId") or "").strip()
            if has_id or (my_id and my_id != "-"):
                rows.append((i, data))
    return rows


def _get_all_selected_my_item_ids(main_window):
    """获取所有选中行的本店商品ID 列表（供批量下架/删除）"""
    ids = []
    for _, row in _get_selected_rows(main_window):
        mid = str(row.get("my_item_id") or "").strip()
        if mid and mid != "-" and mid not in ids:
            ids.append(mid)
    return ids


def _get_selected_db_ids(main_window):
    """获取选中行的数据库 ID 列表（供待发布模式的删除、设置转聊）"""
    ids = []
    for _, row in _get_selected_rows(main_window):
        rid = row.get("id")
        if rid is not None and rid not in ids:
            try:
                ids.append(int(rid))
            except (TypeError, ValueError):
                pass
    return ids


def _show_table_context_menu(main_window, pos):
    """表格右键菜单：复制；若点击列为「创建分类」(列3) 则显示选择已有分类。使用 _refresh_tab_prefix 区分本店管理/数据分析。"""
    prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    tbl = getattr(main_window, f"{prefix}_table", None)
    if not tbl:
        return
    idx = tbl.indexAt(pos)
    row, col = idx.row(), idx.column()
    if row < 0 or col != 3:
        # 非创建分类列：仅复制
        if not tbl.selectedItems():
            return
        menu = QMenu(tbl)
        action = QAction("复制", tbl)
        action.triggered.connect(lambda: _copy_selected_cells(main_window))
        menu.addAction(action)
        menu.exec(tbl.viewport().mapToGlobal(pos))
        return
    # 创建分类列：取该单元格的 scope/scope_key
    it = tbl.item(row, 3)
    if not it:
        return
    scope_data = it.data(Qt.ItemDataRole.UserRole)
    if not scope_data or not isinstance(scope_data, (list, tuple)) or len(scope_data) < 2:
        return
    scope, scope_key = scope_data[0], scope_data[1]
    if not scope or not scope_key:
        return
    menu = QMenu(tbl)
    db = common._db(main_window)
    names = db.get_custom_category_names()
    for name in names:
        if not name:
            continue
        act = QAction(name, tbl)
        act.triggered.connect(lambda checked=False, n=name: _on_custom_category_selected(main_window, scope, scope_key, n))
        menu.addAction(act)
    if names:
        menu.addSeparator()
    act_copy = QAction("复制", tbl)
    act_copy.triggered.connect(lambda: _copy_selected_cells(main_window))
    menu.addAction(act_copy)
    menu.exec(tbl.viewport().mapToGlobal(pos))


def _on_custom_category_selected(main_window, scope: str, scope_key: str, category_name: str):
    """选择已有分类或清空：写库并刷新当前页。"""
    try:
        common._db(main_window).set_custom_category(scope, scope_key, category_name)
        if common._get_publish_filter(main_window) == "published":
            _render_shop_page(main_window)
        else:
            _render_db_page(main_window)
    except Exception as e:
        common._mgmt_log(main_window, "设置自定义分类失败: %s" % e, getattr(main_window, "_refresh_tab_prefix", "collected_mgmt"))


def _copy_selected_cells(main_window):
    """将选中的单元格内容复制到剪贴板。使用 _refresh_tab_prefix 区分本店管理/数据分析。"""
    prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    tbl = getattr(main_window, f"{prefix}_table", None)
    if not tbl:
        return
    items = tbl.selectedItems()
    if not items:
        return
    # 按行、列排序后拼接
    rows = {}
    for it in items:
        r, c = it.row(), it.column()
        rows.setdefault(r, {})[c] = it.text()
    lines = []
    for r in sorted(rows.keys()):
        cells = [rows[r].get(c, "") for c in sorted(rows[r].keys())]
        lines.append("\t".join(cells))
    text = "\n".join(lines)
    if text:
        QApplication.clipboard().setText(text)


def _select_all(main_window, checked: bool):
    """全选/取消全选。使用 _refresh_tab_prefix 区分本店管理/数据分析。"""
    prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    tbl = getattr(main_window, f"{prefix}_table", None) or getattr(main_window, "collected_mgmt_table", None)
    for i in range(tbl.rowCount()):
        w = tbl.cellWidget(i, 0)
        cb = _checkbox_from_cell0(w)
        if cb:
            cb.setChecked(checked)


def _on_select_header_double_clicked(main_window, logical_index: int):
    """双击「双击全选id」列(0)表头：当前非全选则全选，当前全选则取消全选。使用 _refresh_tab_prefix 区分本店管理/数据分析。"""
    if logical_index != 0:
        return
    prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    tbl = getattr(main_window, f"{prefix}_table", None) or getattr(main_window, "collected_mgmt_table", None)
    n = tbl.rowCount()
    if n == 0:
        return
    checked = 0
    for i in range(n):
        w = tbl.cellWidget(i, 0)
        cb = _checkbox_from_cell0(w)
        if cb and cb.isChecked():
            checked += 1
    _select_all(main_window, checked < n)
