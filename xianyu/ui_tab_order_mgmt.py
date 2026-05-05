#!/usr/bin/env python3
"""
卖出订单管理：展示「我卖出」订单列表，复用功能区页面内 fetch 接口拉取数据。
由主 UI 调用 build_order_mgmt_tab(main_window) 得到 QWidget。
"""

import json
import webbrowser
from urllib.parse import urlparse, parse_qs

from PyQt6.QtCore import Qt, QUrl, QEvent, QObject, QTimer
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTableWidget, QTableWidgetItem,
    QHeaderView, QAbstractItemView, QGroupBox, QTextEdit, QLineEdit, QComboBox,
    QMenu, QApplication, QCheckBox, QFileDialog, QMessageBox,
)
from PyQt6.QtGui import QColor, QFont, QBrush, QAction, QShortcut, QKeySequence


def _parse_item_id_or_url(text):
    """从输入解析上家商品 id：支持纯数字 id 或 goofish 商品链接（提取 id 参数）。空则返回 None。"""
    s = (text or "").strip()
    if not s:
        return None
    if "id=" in s and ("goofish.com" in s or "item" in s):
        try:
            parsed = urlparse(s)
            qs = parse_qs(parsed.query)
            ids = qs.get("id") or qs.get("itemId")
            if ids:
                return (ids[0] or "").strip() or None
        except Exception:
            pass
    return s if s else None


def _order_mgmt_show_context_menu(main_window, pos):
    """订单管理表格右键选单：复制。未选中时视为复制鼠标所在行。"""
    tbl = getattr(main_window, "order_mgmt_table", None)
    if not tbl:
        return
    items = tbl.selectedItems()
    if not items:
        idx = tbl.indexAt(pos)
        if idx.isValid():
            tbl.clearSelection()
            tbl.selectRow(idx.row())
            items = tbl.selectedItems()
    if not items:
        return
    menu = QMenu(tbl)
    action = QAction("复制", tbl)
    action.triggered.connect(lambda: _order_mgmt_copy_cells(main_window))
    menu.addAction(action)
    menu.exec(tbl.viewport().mapToGlobal(pos))


def _order_mgmt_checkbox_from_cell0(widget):
    """从第 0 列控件取得勾选框。"""
    if widget is None:
        return None
    if isinstance(widget, QCheckBox):
        return widget
    return widget.findChild(QCheckBox) if hasattr(widget, "findChild") else None


def _order_mgmt_select_all(main_window, checked: bool):
    """全选或取消全选：仅操作数据行（跳过「详情」展开行）。"""
    tbl = getattr(main_window, "order_mgmt_table", None)
    if not tbl:
        return
    for row in range(tbl.rowCount()):
        it1 = tbl.item(row, 1)
        if not it1 or (it1.text() or "").strip().startswith("地址:"):
            continue
        w = tbl.cellWidget(row, 0)
        cb = _order_mgmt_checkbox_from_cell0(w)
        if cb:
            cb.setChecked(checked)


def _order_mgmt_select_all(main_window, checked: bool):
    """全选或取消全选：仅操作数据行（跳过「详情」展开行）。"""
    tbl = getattr(main_window, "order_mgmt_table", None)
    if not tbl:
        return
    for row in range(tbl.rowCount()):
        it1 = tbl.item(row, 1)
        if not it1 or (it1.text() or "").strip().startswith("地址:"):
            continue
        w = tbl.cellWidget(row, 0)
        cb = _order_mgmt_checkbox_from_cell0(w)
        if cb:
            cb.setChecked(checked)


def _order_mgmt_get_checked_order_rows(main_window):
    """取得勾选中的订单行对应的 order 列表（用于导出）。返回 [(row_index, order_dict), ...]。"""
    tbl = getattr(main_window, "order_mgmt_table", None)
    cache = getattr(main_window, "order_mgmt_orders_cache", []) or []
    if not tbl or not cache:
        return []
    result = []
    for row in range(tbl.rowCount()):
        it = tbl.item(row, 1)
        if not it:
            continue
        order_id = (it.text() or "").strip()
        if not order_id or order_id.startswith("地址:"):
            continue
        w = tbl.cellWidget(row, 0)
        cb = _order_mgmt_checkbox_from_cell0(w)
        if cb and cb.isChecked():
            for o in cache:
                if str(o.get("orderId") or "") == order_id:
                    result.append((row, o))
                    break
    return result


def _order_mgmt_copy_cells(main_window):
    """将选中的单元格内容复制到剪贴板（按行、列排序，Tab 分隔，与本店商品管理一致）。"""
    tbl = getattr(main_window, "order_mgmt_table", None)
    if not tbl:
        return
    items = tbl.selectedItems()
    if not items:
        return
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


def _on_procurement_use_address(main_window, order):
    """一键采购上家商品：把本单收货地址写入采购默认地址，下单时使用。"""
    addr = str(order.get("receiverAddress") or "").strip()
    phone = str(order.get("receiverPhone") or "").strip()
    name = str(order.get("receiverName") or "").strip()
    if not addr and not phone and not name:
        if getattr(main_window, "order_mgmt_log", None):
            main_window.order_mgmt_log.append("[一键采购] 本单无收货信息，无法设为采购默认地址。")
        return
    if not hasattr(main_window, "procurement_default_address"):
        main_window.procurement_default_address = {}
    main_window.procurement_default_address = {
        "receiverName": name,
        "receiverPhone": phone,
        "receiverAddress": addr,
    }
    if getattr(main_window, "order_mgmt_log", None):
        main_window.order_mgmt_log.append(
            "[一键采购] 已将该单收货地址设为采购默认地址（收货人: %s，电话: %s），采购下单时将使用此地址。"
            % (name or "—", phone or "—")
        )


def _on_create_order(main_window, order, item_id_override=None):
    """根据上家 id 直接购买下单：在 IM 页面内取地址并提交创建订单。item_id_override 可选，有则优先用，否则用订单中的上家商品 id。"""
    log = getattr(main_window, "order_mgmt_log", None)
    item_id = (item_id_override or "").strip() or str(order.get("source_item_id") or order.get("sourceItemId") or "").strip()
    if item_id == "-" or not item_id:
        if log:
            log.append("[直接下单] 本单无上家商品 id，无法直接下单。")
        return
    if log:
        log.append("[直接下单] 正在提交订单（上家 id=%s）…" % item_id)
    # 向下游传带 id 的 order（覆盖上家 id）
    order_to_use = {**order, "source_item_id": item_id, "sourceItemId": item_id}

    def on_done(success, error_msg, order_id=None):
        msg = "[直接下单] 下单成功，订单号: %s，请到手机查看。" % (order_id or "—") if success else "[直接下单] 失败: %s" % (error_msg or "未知错误")
        if getattr(main_window, "order_mgmt_log", None):
            main_window.order_mgmt_log.append(msg)
        if success:
            QMessageBox.information(main_window, "下单成功", "订单号: %s\n请到手机查看。" % (order_id or "—"))
        else:
            QMessageBox.warning(main_window, "下单失败", error_msg or "未知错误")

    if not hasattr(main_window, "do_create_order_then") or not callable(main_window.do_create_order_then):
        if log:
            log.append("[直接下单] 未找到接口，请更新主程序。")
        return
    main_window.do_create_order_then(on_done, order_to_use)


def _on_update_deliver_address(main_window, order=None):
    """先修改闲鱼收货地址：用当前订单的收货地址调用接口，把闲鱼收货地址改成我们采购下单用的地址，成功后再去下单。
    order: 当前展开详情的订单，取其 receiverName/receiverPhone/receiverAddress；若未传则用 procurement_default_address。"""
    log = getattr(main_window, "order_mgmt_log", None)
    if log:
        log.append("[修改地址] 正在请求闲鱼修改收货地址…")
    if not hasattr(main_window, "do_update_deliver_address_then") or not callable(main_window.do_update_deliver_address_then):
        if log:
            log.append("[修改地址] 未找到接口，请更新主程序。")
        return
    # 优先用当前订单的地址（本单就是我们要采购下单用的收货地址），否则用之前存的采购默认地址
    name = phone = addr = None
    if order and isinstance(order, dict):
        name = (order.get("receiverName") or "").strip()
        phone = (order.get("receiverPhone") or "").strip()
        addr = (order.get("receiverAddress") or "").strip()
    if not name and not phone and not addr:
        addr_obj = getattr(main_window, "procurement_default_address", None) or {}
        name = (addr_obj.get("receiverName") or "").strip()
        phone = (addr_obj.get("receiverPhone") or "").strip()
        addr = (addr_obj.get("receiverAddress") or "").strip()
    if not name and not phone and not addr:
        if log:
            log.append("[修改地址] 失败: 本单无收货信息（可能为待付款/已关闭），且未设置采购默认地址。")
        return

    def on_done(success, error_msg):
        msg = "[修改地址] 已修改成功，请去采购页下单。" if success else "[修改地址] 失败: %s" % (error_msg or "未知错误")
        print(msg, flush=True)
        if getattr(main_window, "order_mgmt_log", None):
            main_window.order_mgmt_log.append(msg)

    main_window.do_update_deliver_address_then(on_done, receiver_name=name or None, receiver_phone=phone or None, receiver_address=addr or None)


def _on_order_detail_clicked(main_window, order):
    """点击「详情」：在该订单行下一行展开/收起买家信息（地址、电话、收货人），并提供「修改默认地址」「一键使用买家地址下单」按钮。"""
    tbl = getattr(main_window, "order_mgmt_table", None)
    if not tbl:
        return
    order_id = str(order.get("orderId") or "")
    if not order_id:
        return
    r = -1
    for row in range(tbl.rowCount()):
        it = tbl.item(row, 1)
        if it and (it.text() or "").strip() == order_id:
            r = row
            break
    if r < 0:
        return
    # 下一行是否为「买家信息」展开行（首列以「地址:」开头；或下一行是「一键采购」按钮行）
    next_is_detail = False
    if r + 1 < tbl.rowCount():
        it0 = tbl.item(r + 1, 0)
        if it0 and (it0.text() or "").strip().startswith("地址:"):
            next_is_detail = True
        else:
            # 可能还有第二行（一键采购按钮行）
            if r + 2 <= tbl.rowCount():
                w0 = tbl.cellWidget(r + 1, 0)
                if w0 is not None and w0.findChild(QPushButton) is not None:
                    next_is_detail = True
                elif it0 and (it0.text() or "").strip().startswith("地址:"):
                    next_is_detail = True
    if next_is_detail:
        # 收起：删掉详情行；若下一行是按钮行也删掉
        tbl.removeRow(r + 1)
        if r + 1 < tbl.rowCount():
            w = tbl.cellWidget(r + 1, 0)
            if w is not None and w.findChild(QPushButton) is not None:
                tbl.removeRow(r + 1)
        return
    addr = str(order.get("receiverAddress") or "")
    phone = str(order.get("receiverPhone") or "")
    name = str(order.get("receiverName") or "")
    detail_text = "地址: %s  电话: %s  收货人: %s" % (addr or "—", phone or "—", name or "—")
    if not addr and not phone and not name:
        detail_text += "  （无收货信息：可能为待付款/已关闭/退款订单，接口未返回物流）"
    # 第一行：和原来一样，用 Item 显示地址/电话/收货人（保证能看到资料）
    tbl.insertRow(r + 1)
    cell = QTableWidgetItem(detail_text)
    cell.setBackground(Qt.GlobalColor.lightGray)
    tbl.setItem(r + 1, 0, cell)
    tbl.setSpan(r + 1, 0, 1, tbl.columnCount())
    # 第二行：自定义上家 id/链接 填写框（可选）+「修改默认地址」+「一键使用买家地址下单」
    tbl.insertRow(r + 2)
    btn_row_widget = QWidget()
    btn_row_widget.setStyleSheet("background-color: #e8e8e8;")
    btn_layout = QHBoxLayout(btn_row_widget)
    btn_layout.setContentsMargins(8, 4, 8, 4)
    lbl_id = QLabel("自定义上家id或链接：")
    lbl_id.setStyleSheet("color: #333;")
    btn_layout.addWidget(lbl_id)
    item_id_input = QLineEdit()
    item_id_input.setPlaceholderText("可选，填则优先用此 id 下单")
    item_id_input.setMinimumWidth(280)
    item_id_input.setStyleSheet("QLineEdit { padding: 4px 8px; }")
    btn_layout.addWidget(item_id_input)
    btn_update_addr = QPushButton("修改默认地址")
    btn_update_addr.setStyleSheet("QPushButton { padding: 4px 10px; }")
    btn_update_addr.clicked.connect(lambda checked, o=order: _on_update_deliver_address(main_window, o))
    btn_layout.addWidget(btn_update_addr)
    btn_create_order = QPushButton("一键使用买家地址下单")
    btn_create_order.setStyleSheet("QPushButton { padding: 4px 10px; }")
    btn_create_order.clicked.connect(
        lambda checked, o=order, le=item_id_input: _on_create_order(main_window, o, item_id_override=_parse_item_id_or_url(le.text()))
    )
    btn_layout.addWidget(btn_create_order)
    btn_layout.addStretch(1)
    tbl.setCellWidget(r + 2, 0, btn_row_widget)
    tbl.setSpan(r + 2, 0, 1, tbl.columnCount())


def _refill_order_mgmt_table(main_window):
    """根据当前 order_mgmt_orders_cache、状态筛选、订单号搜索 重新填充表格（不请求接口）。默认不显示地址/电话，点「详情」后下一行展开。"""
    tbl = getattr(main_window, "order_mgmt_table", None)
    if not tbl:
        return
    orders = getattr(main_window, "order_mgmt_orders_cache", []) or []
    status_filter = getattr(main_window, "order_mgmt_status_filter", "all")
    order_id_keyword = (getattr(main_window, "order_mgmt_order_id_input", None) and main_window.order_mgmt_order_id_input.text() or "").strip()
    filtered = []
    for o in orders:
        if order_id_keyword and order_id_keyword not in str(o.get("orderId") or ""):
            continue
        ps = (o.get("payStatusStr") or "").strip()
        if status_filter == "all":
            filtered.append(o)
        elif status_filter == "pending_ship" and ("已经付款" in ps or "已經付款" in ps or "待发货" in ps or "待發貨" in ps or ("已付款" in ps and "发货" not in ps and "还没付款" not in ps and "還沒付款" not in ps)):
            filtered.append(o)
        elif status_filter == "pending_pay" and ("还没付款" in ps or "還沒付款" in ps):
            filtered.append(o)
        elif status_filter == "shipped" and "已发货" in ps:
            filtered.append(o)
        elif status_filter == "refunding" and "退款" in ps:
            filtered.append(o)
        elif status_filter == "success" and ("成功" in ps or "已完成" in ps):
            filtered.append(o)
        elif status_filter == "closed" and ("关闭" in ps or "取消" in ps):
            filtered.append(o)
    tbl.setRowCount(0)
    tbl.setRowCount(len(filtered))
    for i, o in enumerate(filtered):
        tbl.setCellWidget(i, 0, QCheckBox())
        tbl.setItem(i, 1, QTableWidgetItem(str(o.get("orderId") or "")))
        tbl.setItem(i, 2, QTableWidgetItem(str(o.get("tradeTimeStr") or "")))
        tbl.setItem(i, 3, QTableWidgetItem(str(o.get("itemId") or "")))
        buyer_item = QTableWidgetItem(str(o.get("shopName") or ""))
        buyer_item.setForeground(QBrush(QColor(0, 0, 238)))
        bf = buyer_item.font()
        bf.setUnderline(True)
        buyer_item.setFont(bf)
        buyer_item.setToolTip("双击跳转到与该买家的聊天窗口")
        tbl.setItem(i, 4, buyer_item)
        title = (o.get("title") or "")[:80]
        if len(o.get("title") or "") > 80:
            title += "..."
        title_item = QTableWidgetItem(title)
        title_item.setForeground(QBrush(QColor(0, 0, 238)))
        f = title_item.font()
        f.setUnderline(True)
        title_item.setFont(f)
        title_item.setToolTip("双击打开商品链接")
        tbl.setItem(i, 5, title_item)
        src_id = str(o.get("sourceItemId") or "-").strip()
        src_item = QTableWidgetItem(src_id if src_id else "-")
        if src_id and src_id != "-":
            src_item.setForeground(QBrush(QColor(0, 0, 238)))
            f = src_item.font()
            f.setUnderline(True)
            src_item.setFont(f)
            src_item.setToolTip("双击打开上家商品链接")
        tbl.setItem(i, 6, src_item)
        tbl.setItem(i, 7, QTableWidgetItem(str(o.get("amount") or "")))
        tbl.setItem(i, 8, QTableWidgetItem("1"))
        tbl.setItem(i, 9, QTableWidgetItem(str(o.get("payStatusStr") or "")))
        tbl.setItem(i, 10, QTableWidgetItem(str(o.get("amount") or "")))
        btn = QPushButton("详情")
        btn.setStyleSheet("QPushButton { padding: 2px 8px; }")
        btn.clicked.connect(lambda checked, o=o: _on_order_detail_clicked(main_window, o))
        tbl.setCellWidget(i, 11, btn)


def build_order_mgmt_tab(main_window):
    """构建卖出订单管理标签页，返回 QWidget。仅 UI，逻辑待后续实现。"""
    widget = QWidget()
    layout = QVBoxLayout(widget)

    # 说明文字
    lbl_tip = QLabel(
        "卖出订单管理：默认从数据库加载订单；只有点击「同步订单」才会从闲鱼接口拉取并写入数据库。"
        " 点击「刷新」仅重新从数据库加载。"
    )
    lbl_tip.setWordWrap(True)
    lbl_tip.setMaximumHeight(48)
    layout.addWidget(lbl_tip)

    # 状态 Tab 行
    tool_row1 = QHBoxLayout()
    main_window.order_mgmt_status_filter = "pending_ship"
    btn_all = QPushButton("全部(0)")
    btn_pending_ship = QPushButton("待发货(0)")
    btn_pending_pay = QPushButton("待付款(0)")
    btn_shipped = QPushButton("已发货(0)")
    btn_refunding = QPushButton("退款中(0)")
    btn_success = QPushButton("已成功(0)")
    btn_closed = QPushButton("已关闭(0)")
    main_window.order_mgmt_btn_all = btn_all
    main_window.order_mgmt_btn_pending_ship = btn_pending_ship
    main_window.order_mgmt_btn_pending_pay = btn_pending_pay
    main_window.order_mgmt_btn_shipped = btn_shipped
    main_window.order_mgmt_btn_refunding = btn_refunding
    main_window.order_mgmt_btn_success = btn_success
    main_window.order_mgmt_btn_closed = btn_closed
    for b in (btn_all, btn_pending_ship, btn_pending_pay, btn_shipped, btn_refunding, btn_success, btn_closed):
        b.setStyleSheet("QPushButton { padding: 6px 12px; }")
    btn_pending_ship.setStyleSheet("QPushButton { background: #ff9800; color: white; padding: 6px 12px; }")

    def _set_order_status(s):
        main_window.order_mgmt_status_filter = s
        for bt, v in [(btn_all, "all"), (btn_pending_ship, "pending_ship"), (btn_pending_pay, "pending_pay"), (btn_shipped, "shipped"),
                      (btn_refunding, "refunding"), (btn_success, "success"), (btn_closed, "closed")]:
            bt.setStyleSheet("QPushButton { background: #2196F3; color: white; padding: 6px 12px; }" if v == s else "QPushButton { padding: 6px 12px; }")
        _refill_order_mgmt_table(main_window)

    btn_all.clicked.connect(lambda: _set_order_status("all"))
    btn_pending_ship.clicked.connect(lambda: _set_order_status("pending_ship"))
    btn_pending_pay.clicked.connect(lambda: _set_order_status("pending_pay"))
    btn_shipped.clicked.connect(lambda: _set_order_status("shipped"))
    btn_refunding.clicked.connect(lambda: _set_order_status("refunding"))
    btn_success.clicked.connect(lambda: _set_order_status("success"))
    btn_closed.clicked.connect(lambda: _set_order_status("closed"))
    _set_order_status("pending_ship")  # 初始选中「待发货」，订单量少、首屏加载更快
    tool_row1.addWidget(btn_all)
    tool_row1.addWidget(btn_pending_ship)
    tool_row1.addWidget(btn_pending_pay)
    tool_row1.addWidget(btn_shipped)
    tool_row1.addWidget(btn_refunding)
    tool_row1.addWidget(btn_success)
    tool_row1.addWidget(btn_closed)

    # 同步订单（拉取 API）、刷新、导出
    btn_sync = QPushButton("同步订单")
    btn_sync.setStyleSheet("QPushButton { background: #2196F3; color: white; padding: 6px 12px; }")
    btn_refresh = QPushButton("刷新")
    btn_refresh.setStyleSheet("QPushButton { padding: 6px 12px; }")
    btn_export = QPushButton("导出")
    btn_export.setStyleSheet("QPushButton { padding: 6px 12px; }")

    def _on_sync():
        if getattr(main_window, "order_mgmt_log", None):
            main_window.order_mgmt_log.append("同步开始：将拉取全部页直至末页并写入数据库，请勿切换店铺标签。")
        def after():
            if not main_window._need_cookie():
                return
            setattr(main_window, "order_mgmt_sync_mode", True)
            setattr(main_window, "order_mgmt_sync_buffer", [])
            # 同步开始时固定当前店铺 unb，避免拉取过程中切标签导致写库/刷新用错 key
            setattr(main_window, "order_mgmt_sync_user_key", (main_window._get_order_mgmt_user_key() or "").strip())
            # 固定取 cookie 时的 webview 与 cookie，供多页拉取共用，避免第 2 页及以后用 _current_webview() 错页
            bar = getattr(main_window, "_im_tab_bar", None)
            users = getattr(main_window, "_im_users", None) or []
            im_index = bar.currentIndex() if bar is not None and hasattr(bar, "currentIndex") else getattr(main_window, "_current_im_index", 0)
            if im_index < 0 or im_index >= len(users):
                im_index = 0
            cookie_dict = main_window._get_current_user_cookie_dict() or {}
            webview = main_window._webview_at_index(im_index) if callable(getattr(main_window, "_webview_at_index", None)) else None
            setattr(main_window, "order_mgmt_sync_cookie_dict", cookie_dict)
            setattr(main_window, "order_mgmt_sync_webview", webview)
            main_window._fetch_sell_order_for_order_mgmt(1)
        main_window._get_web_cookie_then(after)
    def _on_refresh():
        main_window._load_order_mgmt_from_db()
    def _on_export():
        """导出订单：勾选的行导出为 CSV；若未勾选则导出当前页所有订单。"""
        checked = _order_mgmt_get_checked_order_rows(main_window)
        cache = getattr(main_window, "order_mgmt_orders_cache", []) or []
        tbl = getattr(main_window, "order_mgmt_table", None)
        if not tbl or not cache:
            if getattr(main_window, "order_mgmt_log", None):
                main_window.order_mgmt_log.append("[导出] 无订单数据")
            return
        if checked:
            orders_to_export = [o for _, o in checked]
        else:
            order_ids = set()
            for row in range(tbl.rowCount()):
                it = tbl.item(row, 1)
                if it:
                    oid = (it.text() or "").strip()
                    if oid and not oid.startswith("地址:"):
                        order_ids.add(oid)
            orders_to_export = [o for o in cache if str(o.get("orderId") or "") in order_ids]
        if not orders_to_export:
            if getattr(main_window, "order_mgmt_log", None):
                main_window.order_mgmt_log.append("[导出] 无选中订单（勾选后导出选中，未勾选则导出本页全部）")
            return
        path, _ = QFileDialog.getSaveFileName(main_window, "导出订单", "", "CSV (*.csv);;All Files (*)")
        if not path:
            return
        import csv
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(["订单号", "创建时间", "商品代码", "买家", "商品信息", "上家商品id", "总价", "数量", "状态", "实付", "地址", "电话", "收货人"])
                for o in orders_to_export:
                    w.writerow([
                        o.get("orderId") or "",
                        o.get("tradeTimeStr") or "",
                        o.get("itemId") or "",
                        o.get("shopName") or "",
                        (o.get("title") or "")[:200],
                        o.get("sourceItemId") or "-",
                        o.get("amount") or "",
                        "1",
                        o.get("payStatusStr") or "",
                        o.get("amount") or "",
                        o.get("receiverAddress") or "",
                        o.get("receiverPhone") or "",
                        o.get("receiverName") or "",
                    ])
            if getattr(main_window, "order_mgmt_log", None):
                main_window.order_mgmt_log.append("[导出] 已导出 %d 条订单到 %s" % (len(orders_to_export), path))
        except Exception as e:
            if getattr(main_window, "order_mgmt_log", None):
                main_window.order_mgmt_log.append("[导出] 失败: %s" % e)

    btn_sync.clicked.connect(_on_sync)
    btn_refresh.clicked.connect(_on_refresh)
    btn_export.clicked.connect(_on_export)
    tool_row1.addWidget(btn_sync)
    tool_row1.addWidget(btn_refresh)
    tool_row1.addWidget(btn_export)

    # 分页
    btn_prev = QPushButton("上一页")
    btn_next = QPushButton("下一页")
    lbl_page = QLabel("第 1/1 页")
    main_window.order_mgmt_btn_prev = btn_prev
    main_window.order_mgmt_btn_next = btn_next
    main_window.order_mgmt_lbl_page = lbl_page
    for b in (btn_prev, btn_next):
        b.setStyleSheet("QPushButton { padding: 6px 12px; }")
    def _on_prev_page():
        p = getattr(main_window, "order_mgmt_page", 1)
        if p <= 1:
            return
        def after():
            if not main_window._need_cookie():
                return
            main_window._fetch_sell_order_for_order_mgmt(p - 1)
        main_window._get_web_cookie_then(after)
    def _on_next_page():
        if not getattr(main_window, "order_mgmt_has_next", False):
            return
        p = getattr(main_window, "order_mgmt_page", 1)
        def after():
            if not main_window._need_cookie():
                return
            main_window._fetch_sell_order_for_order_mgmt(p + 1)
        main_window._get_web_cookie_then(after)
    btn_prev.clicked.connect(_on_prev_page)
    btn_next.clicked.connect(_on_next_page)
    tool_row1.addWidget(btn_prev)
    tool_row1.addWidget(btn_next)
    tool_row1.addWidget(lbl_page)
    combo_page_size = QComboBox()
    combo_page_size.setMinimumWidth(100)
    combo_page_size.addItems(["每页 20 条", "每页 50 条", "每页 100 条"])
    main_window.order_mgmt_page_size = 20
    combo_page_size.currentIndexChanged.connect(lambda i: setattr(main_window, "order_mgmt_page_size", [20, 50, 100][min(i, 2)]))
    tool_row1.addWidget(combo_page_size)
    tool_row1.addStretch(1)

    # 精确查询：订单号
    main_window.order_mgmt_order_id_input = QLineEdit()
    main_window.order_mgmt_order_id_input.setPlaceholderText("精确查询：订单号")
    main_window.order_mgmt_order_id_input.setMaximumWidth(220)
    main_window.order_mgmt_order_id_input.setClearButtonEnabled(True)
    main_window.order_mgmt_order_id_input.textChanged.connect(lambda: _refill_order_mgmt_table(main_window))
    tool_row1.addWidget(QLabel("订单号："))
    tool_row1.addWidget(main_window.order_mgmt_order_id_input)
    layout.addLayout(tool_row1)

    # 初始化分页与缓存（主窗口会在 _on_order_mgmt_sell_result 中更新）
    main_window.order_mgmt_page = 1
    main_window.order_mgmt_has_next = False
    main_window.order_mgmt_orders_cache = []
    # 采购默认地址：订单管理里点「一键采购上家商品」后写入，采购下单时使用
    if not hasattr(main_window, "procurement_default_address"):
        main_window.procurement_default_address = {}

    # 表格：全选、订单号、创建时间、商品代码（与功能区我卖出一致）、买家、商品信息、上家商品id、总价、数量、状态、实付、操作
    main_window.order_mgmt_table = QTableWidget()
    main_window.order_mgmt_table.setColumnCount(12)
    main_window.order_mgmt_table.setHorizontalHeaderLabels([
        "全选", "订单号", "创建时间", "商品代码", "买家", "商品信息", "上家商品id", "总价", "数量", "状态", "实付", "操作"
    ])
    main_window.order_mgmt_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
    main_window.order_mgmt_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    main_window.order_mgmt_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    main_window.order_mgmt_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    main_window.order_mgmt_table.setRowCount(0)
    # 右键复制 + Ctrl+C（与本店商品管理一致）
    main_window.order_mgmt_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    main_window.order_mgmt_table.customContextMenuRequested.connect(
        lambda p: _order_mgmt_show_context_menu(main_window, p)
    )
    _copy_shortcut = QShortcut(QKeySequence.StandardKey.Copy, main_window.order_mgmt_table)
    _copy_shortcut.activated.connect(lambda: _order_mgmt_copy_cells(main_window))
    # 双击「全选」列表头：当前非全选则全选，再双击则取消全选
    def _on_order_mgmt_header_double_clicked(logical_index: int):
        if logical_index != 0:
            return
        tbl = main_window.order_mgmt_table
        n_checked, n_data = 0, 0
        for row in range(tbl.rowCount()):
            it1 = tbl.item(row, 1)
            if not it1 or (it1.text() or "").strip().startswith("地址:"):
                continue
            n_data += 1
            w = tbl.cellWidget(row, 0)
            cb = _order_mgmt_checkbox_from_cell0(w)
            if cb and cb.isChecked():
                n_checked += 1
        if n_data:
            _order_mgmt_select_all(main_window, n_checked < n_data)
    main_window.order_mgmt_table.horizontalHeader().sectionDoubleClicked.connect(_on_order_mgmt_header_double_clicked)

    # 与本店商品管理一致：双击「商品信息」列打开商品链接（用 webbrowser.open）
    _GOOFISH_ITEM_URL = "https://www.goofish.com/item?&id={item_id}"

    def _on_order_table_cell_double_clicked(row: int, col: int):
        """双击「买家」列(4)跳转聊天；双击「商品信息」列(5)用本店商品id 打开链接；双击「上家商品id」列(6)用上家商品id 打开链接。"""
        tbl = main_window.order_mgmt_table
        it0 = tbl.item(row, 0)
        if it0 and (it0.text() or "").strip().startswith("地址:"):
            return
        it1 = tbl.item(row, 1)
        if not it1:
            return
        if col == 4:
            order_id = (it1.text() or "").strip()
            cache = getattr(main_window, "order_mgmt_orders_cache", []) or []
            order = None
            for o in cache:
                if str(o.get("orderId") or "") == order_id:
                    order = o
                    break
            if not order:
                return
            buyer_uid = (order.get("buyerUserId") or order.get("buyerId") or "").strip()
            item_id = str(order.get("itemId") or "").strip()
            if not buyer_uid:
                if getattr(main_window, "order_mgmt_log", None):
                    main_window.order_mgmt_log.append("该订单无买家ID，请先点击「同步订单」从闲鱼拉取最新数据后再试。")
                return
            if not item_id:
                if getattr(main_window, "order_mgmt_log", None):
                    main_window.order_mgmt_log.append("该订单无商品ID，无法定位会话。请先点击「同步订单」后再试。")
                return
            # 闲鱼 IM 需 itemId+peerUserId 才能打开指定会话；带 _t 强制完整加载以便前端根据 URL 插入/选中会话
            import time
            chat_url = "https://www.goofish.com/im?spm=&itemId=" + item_id + "&peerUserId=" + buyer_uid + "&_t=" + str(int(time.time() * 1000))
            try:
                if getattr(main_window, "order_mgmt_log", None):
                    main_window.order_mgmt_log.append("正在打开与买家「%s」的聊天（商品 %s）…" % (order.get("shopName") or buyer_uid, item_id))
                if getattr(main_window, "main_stack", None) is not None:
                    main_window.main_stack.setCurrentIndex(0)
                # 使用与当前订单列表同账号的 webview，避免用错标签页
                v = None
                last_key = getattr(main_window, "_order_mgmt_last_user_key", None) or (main_window._get_order_mgmt_user_key() if hasattr(main_window, "_get_order_mgmt_user_key") else None)
                if last_key and hasattr(main_window, "_webview_at_index") and hasattr(main_window, "_im_users"):
                    users = getattr(main_window, "_im_users", None) or []
                    for i in range(len(users)):
                        unb = (users[i].get("cookie_dict") or {}).get("unb") or ""
                        if (unb or "").strip() == (last_key or "").strip():
                            v = main_window._webview_at_index(i) if callable(main_window._webview_at_index) else None
                            if getattr(main_window, "_im_tab_bar", None) and 0 <= i < main_window._im_tab_bar.count() - 1:
                                main_window._im_tab_bar.setCurrentIndex(i)
                            break
                if not v and hasattr(main_window, "_current_webview") and callable(main_window._current_webview):
                    v = main_window._current_webview()
                if v:
                    v.load(QUrl(chat_url))
                elif hasattr(main_window, "_current_webview_load") and callable(main_window._current_webview_load):
                    main_window._current_webview_load(chat_url)
                def _inject_open_chat():
                    w = v if v and v.page() else (main_window._current_webview() if hasattr(main_window, "_current_webview") and callable(main_window._current_webview) else None)
                    if w and w.page():
                        js = "try { window.__xianyu_open_chat = " + json.dumps({"itemId": item_id, "peerUserId": buyer_uid}) + "; } catch(e) {}"
                        w.page().runJavaScript(js, lambda _: None)
                QTimer.singleShot(1800, _inject_open_chat)
                if getattr(main_window, "order_mgmt_log", None):
                    main_window.order_mgmt_log.append("已跳转到与买家「%s」的聊天窗口（商品 %s）。" % (order.get("shopName") or buyer_uid, item_id))
            except Exception as e:
                if getattr(main_window, "order_mgmt_log", None):
                    main_window.order_mgmt_log.append("跳转聊天失败: %s" % e)
            return
        if col not in (5, 6):
            return
        if col == 5:
            it_id = tbl.item(row, 3)
            item_id = (it_id.text() or "").strip() if it_id else ""
            if not item_id:
                order_id = (it1.text() or "").strip()
                cache = getattr(main_window, "order_mgmt_orders_cache", []) or []
                for o in cache:
                    if str(o.get("orderId") or "") == order_id:
                        item_id = str(o.get("itemId") or "").strip()
                        break
            if not item_id:
                return
        else:
            it_src = tbl.item(row, 6)
            item_id = (it_src.text() or "").strip() if it_src else ""
            if not item_id or item_id == "-":
                return
        try:
            webbrowser.open(_GOOFISH_ITEM_URL.format(item_id=item_id))
        except Exception as e:
            if getattr(main_window, "order_mgmt_log", None):
                main_window.order_mgmt_log.append("打开链接失败: %s" % e)

    main_window.order_mgmt_table.cellDoubleClicked.connect(_on_order_table_cell_double_clicked)

    class _LinkCursorFilter(QObject):
        def __init__(self, table):
            super().__init__(table)
            self._tbl = table
        def eventFilter(self, obj, ev):
            if obj != self._tbl.viewport():
                return False
            if ev.type() == QEvent.Type.MouseMove:
                idx = self._tbl.indexAt(ev.position().toPoint())
                if idx.isValid() and idx.column() in (4, 5, 6):
                    it0 = self._tbl.item(idx.row(), 0)
                    if it0 and (it0.text() or "").strip().startswith("地址:"):
                        pass
                    else:
                        if idx.column() == 4:
                            self._tbl.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
                            return False
                        if idx.column() == 5:
                            self._tbl.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
                            return False
                        if idx.column() == 6:
                            it6 = self._tbl.item(idx.row(), 6)
                            if it6 and (it6.text() or "").strip() and (it6.text() or "").strip() != "-":
                                self._tbl.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
                                return False
                self._tbl.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            elif ev.type() == QEvent.Type.Leave:
                self._tbl.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            return False
    main_window.order_mgmt_table.viewport().installEventFilter(
        _LinkCursorFilter(main_window.order_mgmt_table)
    )
    layout.addWidget(main_window.order_mgmt_table, 1)

    # 操作日志
    log_group = QGroupBox()
    log_layout = QVBoxLayout(log_group)
    log_header = QHBoxLayout()
    log_header.addWidget(QLabel("操作日志"))
    log_header.addStretch(1)
    btn_clear_log = QPushButton("清空日志")
    main_window.order_mgmt_log = QTextEdit()
    main_window.order_mgmt_log.setReadOnly(True)
    main_window.order_mgmt_log.setMaximumHeight(120)
    btn_clear_log.clicked.connect(lambda: main_window.order_mgmt_log.clear())
    log_header.addWidget(btn_clear_log)
    log_layout.addLayout(log_header)
    log_layout.addWidget(main_window.order_mgmt_log)
    layout.addWidget(log_group)

    # 提示
    main_window.order_mgmt_log.append("卖出订单管理页已加载。切换到此页将自动从数据库加载订单；点击「同步订单」可从闲鱼接口拉取最新并写入数据库。")

    return widget


# ---------- 已买商品（套用订单管理页面与逻辑，数据源为 mtop.idle.web.trade.bought.list） ----------

def _on_bought_detail_clicked(main_window, order):
    """已买商品页「详情」：展开/收起一行收货信息。若列表无地址则调订单详情 API 拉取后再显示。"""
    tbl = getattr(main_window, "bought_mgmt_table", None)
    if not tbl:
        return
    order_id = str(order.get("orderId") or "")
    if not order_id:
        return
    r = -1
    for row in range(tbl.rowCount()):
        it = tbl.item(row, 1)
        if it and (it.text() or "").strip() == order_id:
            r = row
            break
    if r < 0:
        return
    if r + 1 < tbl.rowCount():
        it0 = tbl.item(r + 1, 0)
        if it0:
            t0 = (it0.text() or "").strip()
            if t0.startswith("地址:") or t0.startswith("正在获取收货地址"):
                tbl.removeRow(r + 1)
                return
    addr = str(order.get("receiverAddress") or order.get("receiver_address") or "").strip()
    phone = str(order.get("receiverPhone") or order.get("receiver_phone") or "").strip()
    name = str(order.get("receiverName") or order.get("receiver_name") or "").strip()
    has_cached = bool(addr or phone or name)

    if has_cached:
        detail_text = "地址: %s  电话: %s  收货人: %s" % (addr or "—", phone or "—", name or "—")
        tbl.insertRow(r + 1)
        cell = QTableWidgetItem(detail_text)
        cell.setBackground(Qt.GlobalColor.lightGray)
        tbl.setItem(r + 1, 0, cell)
        tbl.setSpan(r + 1, 0, 1, tbl.columnCount())
        return

    # 无收货信息：在 IM 页面内用 JS 同源 fetch 拉订单详情（与图2修改地址方案一致），避免 Python Cookie 过期
    tbl.insertRow(r + 1)
    cell_loading = QTableWidgetItem("正在获取收货地址…")
    cell_loading.setBackground(Qt.GlobalColor.lightGray)
    tbl.setItem(r + 1, 0, cell_loading)
    tbl.setSpan(r + 1, 0, 1, tbl.columnCount())

    def on_detail_result(success, data_or_error):
        if success and isinstance(data_or_error, dict):
            addr = (data_or_error.get("address") or "").strip()
            phone = (data_or_error.get("receiverPhone") or "").strip()
            name = (data_or_error.get("receiverName") or "").strip()
            order["receiverAddress"] = addr
            order["receiverPhone"] = phone
            order["receiverName"] = name
            _set_bought_detail_row_text(tbl, order_id, "地址: %s  电话: %s  收货人: %s" % (addr or "—", phone or "—", name or "—"))
        else:
            err = data_or_error if isinstance(data_or_error, str) else "未知"
            _set_bought_detail_row_text(tbl, order_id, "地址: —  电话: —  收货人: —  （%s）" % err)

    if hasattr(main_window, "do_fetch_order_detail_via_page_fetch") and callable(main_window.do_fetch_order_detail_via_page_fetch):
        main_window.do_fetch_order_detail_via_page_fetch(order_id, on_detail_result)
    else:
        _set_bought_detail_row_text(tbl, order_id, "地址: —  电话: —  收货人: —  （获取失败：功能不可用）")


def _set_bought_detail_row_text(tbl, order_id, text):
    """根据 order_id 找到订单行，将其下一行（详情行）的单元格设为 text。"""
    r = -1
    for row in range(tbl.rowCount()):
        it = tbl.item(row, 1)
        if it and (it.text() or "").strip() == order_id:
            r = row
            break
    if r < 0 or r + 1 >= tbl.rowCount():
        return
    it0 = tbl.item(r + 1, 0)
    if not it0:
        it0 = QTableWidgetItem("")
        tbl.setItem(r + 1, 0, it0)
    it0.setText(text)


def _refill_bought_mgmt_table(main_window):
    """根据 bought_mgmt_orders_cache、状态筛选、订单号搜索 重新填充已买商品表格。"""
    tbl = getattr(main_window, "bought_mgmt_table", None)
    if not tbl:
        return
    orders = getattr(main_window, "bought_mgmt_orders_cache", []) or []
    status_filter = getattr(main_window, "bought_mgmt_status_filter", "all")
    order_id_keyword = (getattr(main_window, "bought_mgmt_order_id_input", None) and main_window.bought_mgmt_order_id_input.text() or "").strip()
    filtered = []
    for o in orders:
        if order_id_keyword and order_id_keyword not in str(o.get("orderId") or ""):
            continue
        ps = (o.get("payStatusStr") or "").strip()
        if status_filter == "all":
            filtered.append(o)
        elif status_filter == "pending_ship" and ("已经付款" in ps or "已經付款" in ps or "待发货" in ps or "待發貨" in ps or ("已付款" in ps and "发货" not in ps and "还没付款" not in ps and "還沒付款" not in ps)):
            filtered.append(o)
        elif status_filter == "pending_pay" and ("还没付款" in ps or "還沒付款" in ps):
            filtered.append(o)
        elif status_filter == "shipped" and "已发货" in ps:
            filtered.append(o)
        elif status_filter == "refunding" and "退款" in ps:
            filtered.append(o)
        elif status_filter == "success" and ("成功" in ps or "已完成" in ps):
            filtered.append(o)
        elif status_filter == "closed" and ("关闭" in ps or "取消" in ps):
            filtered.append(o)
    tbl.setRowCount(0)
    tbl.setRowCount(len(filtered))
    for i, o in enumerate(filtered):
        tbl.setCellWidget(i, 0, QCheckBox())
        tbl.setItem(i, 1, QTableWidgetItem(str(o.get("orderId") or "")))
        tbl.setItem(i, 2, QTableWidgetItem(str(o.get("tradeTimeStr") or "")))
        tbl.setItem(i, 3, QTableWidgetItem(str(o.get("itemId") or "")))
        tbl.setItem(i, 4, QTableWidgetItem(str(o.get("shopName") or "")))
        title = (o.get("title") or "")[:80]
        if len(o.get("title") or "") > 80:
            title += "..."
        title_item = QTableWidgetItem(title)
        title_item.setForeground(QBrush(QColor(0, 0, 238)))
        f = title_item.font()
        f.setUnderline(True)
        title_item.setFont(f)
        title_item.setToolTip("双击打开商品链接")
        tbl.setItem(i, 5, title_item)
        src_id = str(o.get("sourceItemId") or "-").strip()
        tbl.setItem(i, 6, QTableWidgetItem(src_id if src_id else "-"))
        tbl.setItem(i, 7, QTableWidgetItem(str(o.get("amount") or "")))
        tbl.setItem(i, 8, QTableWidgetItem("1"))
        tbl.setItem(i, 9, QTableWidgetItem(str(o.get("payStatusStr") or "")))
        tbl.setItem(i, 10, QTableWidgetItem(str(o.get("amount") or "")))
        btn = QPushButton("详情")
        btn.setStyleSheet("QPushButton { padding: 2px 8px; }")
        btn.clicked.connect(lambda checked, o=o: _on_bought_detail_clicked(main_window, o))
        tbl.setCellWidget(i, 11, btn)


def build_bought_mgmt_tab(main_window):
    """构建已买商品标签页，与订单管理同布局，数据源为 mtop.idle.web.trade.bought.list。"""
    widget = QWidget()
    layout = QVBoxLayout(widget)

    lbl_tip = QLabel(
        "已买商品：默认从数据库加载；只有点击「同步」才会从闲鱼接口拉取并写入数据库。点击「刷新」仅重新从数据库加载。"
    )
    lbl_tip.setWordWrap(True)
    lbl_tip.setMaximumHeight(48)
    layout.addWidget(lbl_tip)

    tool_row1 = QHBoxLayout()
    main_window.bought_mgmt_status_filter = "all"
    btn_all = QPushButton("全部(0)")
    btn_pending_ship = QPushButton("待发货(0)")
    btn_pending_pay = QPushButton("待付款(0)")
    btn_shipped = QPushButton("已发货(0)")
    btn_refunding = QPushButton("退款中(0)")
    btn_success = QPushButton("已成功(0)")
    btn_closed = QPushButton("已关闭(0)")
    main_window.bought_mgmt_btn_all = btn_all
    main_window.bought_mgmt_btn_pending_ship = btn_pending_ship
    main_window.bought_mgmt_btn_pending_pay = btn_pending_pay
    main_window.bought_mgmt_btn_shipped = btn_shipped
    main_window.bought_mgmt_btn_refunding = btn_refunding
    main_window.bought_mgmt_btn_success = btn_success
    main_window.bought_mgmt_btn_closed = btn_closed
    for b in (btn_all, btn_pending_ship, btn_pending_pay, btn_shipped, btn_refunding, btn_success, btn_closed):
        b.setStyleSheet("QPushButton { padding: 6px 12px; }")

    def _set_status(s):
        main_window.bought_mgmt_status_filter = s
        for bt, v in [(btn_all, "all"), (btn_pending_ship, "pending_ship"), (btn_pending_pay, "pending_pay"), (btn_shipped, "shipped"),
                      (btn_refunding, "refunding"), (btn_success, "success"), (btn_closed, "closed")]:
            bt.setStyleSheet("QPushButton { background: #2196F3; color: white; padding: 6px 12px; }" if v == s else "QPushButton { padding: 6px 12px; }")
        _refill_bought_mgmt_table(main_window)

    btn_all.clicked.connect(lambda: _set_status("all"))
    btn_pending_ship.clicked.connect(lambda: _set_status("pending_ship"))
    btn_pending_pay.clicked.connect(lambda: _set_status("pending_pay"))
    btn_shipped.clicked.connect(lambda: _set_status("shipped"))
    btn_refunding.clicked.connect(lambda: _set_status("refunding"))
    btn_success.clicked.connect(lambda: _set_status("success"))
    btn_closed.clicked.connect(lambda: _set_status("closed"))
    _set_status("all")
    tool_row1.addWidget(btn_all)
    tool_row1.addWidget(btn_pending_ship)
    tool_row1.addWidget(btn_pending_pay)
    tool_row1.addWidget(btn_shipped)
    tool_row1.addWidget(btn_refunding)
    tool_row1.addWidget(btn_success)
    tool_row1.addWidget(btn_closed)

    btn_sync = QPushButton("同步")
    btn_sync.setStyleSheet("QPushButton { background: #2196F3; color: white; padding: 6px 12px; }")
    btn_refresh = QPushButton("刷新")
    btn_refresh.setStyleSheet("QPushButton { padding: 6px 12px; }")
    btn_export = QPushButton("导出")
    btn_export.setStyleSheet("QPushButton { padding: 6px 12px; }")

    def _on_sync():
        if getattr(main_window, "bought_mgmt_log", None):
            main_window.bought_mgmt_log.append("同步开始：将拉取全部页已买商品并写入数据库，请勿切换店铺。")
        def after():
            if not main_window._need_cookie():
                return
            setattr(main_window, "bought_mgmt_sync_mode", True)
            setattr(main_window, "bought_mgmt_sync_buffer", [])
            main_window._fetch_bought_list_for_bought_mgmt(1)
        main_window._get_web_cookie_then(after)

    def _on_refresh():
        main_window._load_bought_mgmt_from_db()

    btn_sync.clicked.connect(_on_sync)
    btn_refresh.clicked.connect(_on_refresh)
    def _on_bought_export():
        if getattr(main_window, "bought_mgmt_log", None):
            main_window.bought_mgmt_log.append("[导出] 请勾选行后右键复制，或使用订单管理页导出。")
    btn_export.clicked.connect(_on_bought_export)
    tool_row1.addWidget(btn_sync)
    tool_row1.addWidget(btn_refresh)
    tool_row1.addWidget(btn_export)

    btn_prev = QPushButton("上一页")
    btn_next = QPushButton("下一页")
    lbl_page = QLabel("第 1 页（数据库）")
    main_window.bought_mgmt_btn_prev = btn_prev
    main_window.bought_mgmt_btn_next = btn_next
    main_window.bought_mgmt_lbl_page = lbl_page
    for b in (btn_prev, btn_next):
        b.setStyleSheet("QPushButton { padding: 6px 12px; }")
    btn_prev.setEnabled(False)
    btn_next.setEnabled(False)
    tool_row1.addWidget(btn_prev)
    tool_row1.addWidget(btn_next)
    tool_row1.addWidget(lbl_page)
    tool_row1.addStretch(1)

    main_window.bought_mgmt_order_id_input = QLineEdit()
    main_window.bought_mgmt_order_id_input.setPlaceholderText("精确查询：订单号")
    main_window.bought_mgmt_order_id_input.setMaximumWidth(220)
    main_window.bought_mgmt_order_id_input.setClearButtonEnabled(True)
    main_window.bought_mgmt_order_id_input.textChanged.connect(lambda: _refill_bought_mgmt_table(main_window))
    tool_row1.addWidget(QLabel("订单号："))
    tool_row1.addWidget(main_window.bought_mgmt_order_id_input)
    layout.addLayout(tool_row1)

    main_window.bought_mgmt_page = 1
    main_window.bought_mgmt_has_next = False
    main_window.bought_mgmt_orders_cache = []

    main_window.bought_mgmt_table = QTableWidget()
    main_window.bought_mgmt_table.setColumnCount(12)
    main_window.bought_mgmt_table.setHorizontalHeaderLabels([
        "全选", "订单号", "创建时间", "商品代码", "卖家", "商品信息", "上家商品id", "总价", "数量", "状态", "实付", "操作"
    ])
    main_window.bought_mgmt_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
    main_window.bought_mgmt_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    main_window.bought_mgmt_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    main_window.bought_mgmt_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    main_window.bought_mgmt_table.setRowCount(0)
    layout.addWidget(main_window.bought_mgmt_table, 1)

    log_group = QGroupBox()
    log_layout = QVBoxLayout(log_group)
    log_header = QHBoxLayout()
    log_header.addWidget(QLabel("操作日志"))
    log_header.addStretch(1)
    btn_clear_log = QPushButton("清空日志")
    main_window.bought_mgmt_log = QTextEdit()
    main_window.bought_mgmt_log.setReadOnly(True)
    main_window.bought_mgmt_log.setMaximumHeight(120)
    btn_clear_log.clicked.connect(lambda: main_window.bought_mgmt_log.clear())
    log_header.addWidget(btn_clear_log)
    log_layout.addLayout(log_header)
    log_layout.addWidget(main_window.bought_mgmt_log)
    layout.addWidget(log_group)

    main_window.bought_mgmt_log.append("已买商品页已加载。切换到此页将自动从数据库加载；点击「同步」可从闲鱼接口拉取已买列表并写入数据库。")

    return widget
