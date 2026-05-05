# -*- coding: utf-8 -*-
"""已发布页「编辑」弹窗：获取编辑数据、修改标题/描述/价格/图片顺序，提交编辑。不切换功能区，逻辑复用主窗口 IM 页同源请求。"""
from __future__ import annotations

import copy

from PyQt6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QTextEdit,
    QPushButton,
    QCheckBox,
    QComboBox,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QGroupBox,
    QDialogButtonBox,
    QFileDialog,
    QWidget,
)
from PyQt6.QtCore import Qt, QSize, QUrl, QTimer
from PyQt6.QtGui import QPixmap, QImage, QIcon
try:
    from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkReply
    _QT_NETWORK_AVAILABLE = True
except ImportError:
    QNetworkAccessManager = QNetworkRequest = QNetworkReply = None
    _QT_NETWORK_AVAILABLE = False

# 缩略图尺寸（一排 3 个满铺，做大一点）
_THUMB_W, _THUMB_H = 150, 150


def _make_placeholder_pixmap():
    """生成灰色占位图。"""
    img = QImage(_THUMB_W, _THUMB_H, QImage.Format.Format_RGB32)
    img.fill(0xFFE0E0E0)
    return QPixmap.fromImage(img)


def _placeholder_icon():
    """占位用图标（未加载时显示）。"""
    return QIcon(_make_placeholder_pixmap())


def _bytes_to_thumb_pixmap(data: bytes, size: tuple = (_THUMB_W, _THUMB_H)):
    """将图片二进制转为缩略图 QPixmap，失败回传 None。"""
    if not data:
        return None
    qimg = QImage()
    if not qimg.loadFromData(data):
        return None
    w, h = size
    scaled = qimg.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return QPixmap.fromImage(scaled)


def _schedule_thumbnails_network(dialog: QDialog, url_item_pairs: list):
    """用 Qt QNetworkAccessManager 异步拉图，完成后设为 QListWidgetItem 的 icon。"""
    if not url_item_pairs or not _QT_NETWORK_AVAILABLE:
        return
    nam = getattr(dialog, "_edit_thumb_network", None)
    if nam is None:
        nam = QNetworkAccessManager(dialog)
        dialog._edit_thumb_network = nam
    user_agent = b"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"

    def on_finish(reply, item: QListWidgetItem):
        try:
            if reply.error() != QNetworkReply.NetworkError.NoError:
                reply.deleteLater()
                return
            data = reply.readAll().data()
            reply.deleteLater()
            if not data or not item:
                return
            pix = _bytes_to_thumb_pixmap(data)
            if pix:
                item.setIcon(QIcon(pix))
        except RuntimeError:
            pass

    for url, item in url_item_pairs:
        url = (url or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        req = QNetworkRequest(QUrl(url))
        req.setRawHeader(b"User-Agent", user_agent)
        req.setRawHeader(b"Referer", b"https://goofish.com/")
        reply = nam.get(req)
        reply.finished.connect(lambda r=reply, i=item: on_finish(r, i))


def _load_one_thumbnail(dialog: QDialog, image_url: str, item: QListWidgetItem):
    """加载单张缩略图并设为 item 的 icon。"""
    _schedule_thumbnails_network(dialog, [(image_url, item)])


def _apply_form_to_data(data: dict, title: str, desc: str, price_cent: int, orig_cent: int,
                        quantity: int, can_bargain: bool, only_self: bool, free_ship: bool,
                        post_price_cent: int, item_status_choice: str, image_list: list) -> dict:
    """用表单值和图片列表更新 data 副本，供提交。"""
    data = copy.deepcopy(data)
    if not data.get("itemTextDTO"):
        data["itemTextDTO"] = {}
    data["itemTextDTO"]["title"] = title
    data["itemTextDTO"]["desc"] = desc
    if not data.get("itemPriceDTO"):
        data["itemPriceDTO"] = {}
    data["itemPriceDTO"]["priceInCent"] = price_cent
    data["itemPriceDTO"]["origPriceInCent"] = orig_cent
    data["quantity"] = quantity
    data["canBargain"] = can_bargain
    data["supportBargainPrice"] = can_bargain
    if not data.get("itemPostFeeDTO"):
        data["itemPostFeeDTO"] = {}
    if only_self:
        data["itemPostFeeDTO"]["onlyTakeSelf"] = "true"
        data["itemPostFeeDTO"]["canFreeShipping"] = "false"
        data["itemPostFeeDTO"]["supportFreight"] = "false"
        data["itemPostFeeDTO"]["postPriceInCent"] = 0
    elif free_ship:
        data["itemPostFeeDTO"]["onlyTakeSelf"] = "false"
        data["itemPostFeeDTO"]["canFreeShipping"] = "true"
        data["itemPostFeeDTO"]["supportFreight"] = "true"
        data["itemPostFeeDTO"]["postPriceInCent"] = 0
    else:
        data["itemPostFeeDTO"]["onlyTakeSelf"] = "false"
        data["itemPostFeeDTO"]["canFreeShipping"] = "false"
        data["itemPostFeeDTO"]["supportFreight"] = "true"
        data["itemPostFeeDTO"]["postPriceInCent"] = post_price_cent
    data["itemPostFeeDTO"]["idleTemplateId"] = data["itemPostFeeDTO"].get("idleTemplateId", "0")
    data["itemPostFeeDTO"]["templateId"] = data["itemPostFeeDTO"].get("templateId", "0")
    if item_status_choice == "上架":
        data["itemStatus"] = 1
    elif item_status_choice == "下架":
        data["itemStatus"] = 0
    data["imageInfoDOList"] = image_list
    return data


def show_edit_item_dialog(main_window, item_id: str):
    """打开编辑商品弹窗。item_id 为本店商品 ID。"""
    if not item_id or not str(item_id).strip():
        return
    d = QDialog(main_window)
    d.setWindowTitle("编辑商品")
    d.setMinimumSize(560, 520)
    layout = QVBoxLayout(d)

    # 商品ID
    id_row = QHBoxLayout()
    id_row.addWidget(QLabel("商品ID:"))
    id_edit = QLineEdit()
    id_edit.setReadOnly(True)
    id_edit.setText(str(item_id).strip())
    id_row.addWidget(id_edit)
    layout.addLayout(id_row)

    # 重新获取（主流程为打开弹窗时自动获取，此按钮用于失败重试）
    btn_fetch = QPushButton("重新获取编辑数据")
    btn_fetch.setToolTip("从闲鱼拉取当前商品可编辑数据（需已打开 IM 聊天页）")
    layout.addWidget(btn_fetch)

    # 可编辑表单
    form_group = QGroupBox("商品信息")
    form_layout = QVBoxLayout(form_group)
    form_row1 = QHBoxLayout()
    form_row1.addWidget(QLabel("标题:"))
    title_edit = QLineEdit()
    title_edit.setPlaceholderText("获取编辑数据后自动填入")
    form_row1.addWidget(title_edit, 1)
    form_layout.addLayout(form_row1)
    form_layout.addWidget(QLabel("描述:"))
    desc_edit = QTextEdit()
    desc_edit.setMaximumHeight(80)
    desc_edit.setPlaceholderText("获取编辑数据后自动填入")
    form_layout.addWidget(desc_edit)
    form_row2 = QHBoxLayout()
    form_row2.addWidget(QLabel("价格(元):"))
    price_edit = QLineEdit()
    price_edit.setMaximumWidth(80)
    form_row2.addWidget(price_edit)
    form_row2.addWidget(QLabel("原价(元):"))
    orig_edit = QLineEdit()
    orig_edit.setMaximumWidth(80)
    form_row2.addWidget(orig_edit)
    form_row2.addWidget(QLabel("库存:"))
    qty_edit = QLineEdit()
    qty_edit.setMaximumWidth(50)
    qty_edit.setText("1")
    form_row2.addWidget(qty_edit)
    form_row2.addStretch(1)
    form_layout.addLayout(form_row2)
    form_row3 = QHBoxLayout()
    can_bargain_cb = QCheckBox("可讲价")
    form_row3.addWidget(can_bargain_cb)
    free_ship_cb = QCheckBox("包邮")
    form_row3.addWidget(free_ship_cb)
    only_self_cb = QCheckBox("仅自提")
    form_row3.addWidget(only_self_cb)
    form_row3.addWidget(QLabel("运费(元):"))
    post_edit = QLineEdit()
    post_edit.setMaximumWidth(70)
    form_row3.addWidget(post_edit)
    form_row3.addWidget(QLabel("提交后状态:"))
    status_combo = QComboBox()
    status_combo.addItems(["维持现状", "上架", "下架"])
    form_row3.addWidget(status_combo)
    form_row3.addStretch(1)
    form_layout.addLayout(form_row3)
    layout.addWidget(form_group)

    # 商品图片（可删除、上移/下移调整顺序、支持上传添加）
    img_group = QGroupBox("商品图片（可删除、上移/下移调整顺序、支持上传添加）")
    img_layout = QVBoxLayout(img_group)
    img_list = QListWidget()
    img_list.setViewMode(QListWidget.ViewMode.IconMode)
    img_list.setIconSize(QSize(_THUMB_W, _THUMB_H))
    img_list.setSpacing(4)
    img_list.setMovement(QListWidget.Movement.Static)
    # 一排 3 个满铺：固定宽度 = 3*格子+间距，格子略大于缩略图
    _cell = _THUMB_W + 4
    _list_w = 3 * _cell + 4 * 2 + 20  # 3 格 + 间距 + 滚动条
    img_list.setGridSize(QSize(_cell, _cell))
    img_list.setFixedWidth(_list_w)
    img_list.setMaximumHeight(380)
    img_layout.addWidget(img_list)
    img_btn_row = QHBoxLayout()
    btn_img_add = QPushButton("添加图片")
    btn_img_add.setToolTip("选择本地图片上传到闲鱼并加入列表（需已打开 IM 聊天页）")
    btn_img_add.setEnabled(False)
    img_btn_row.addWidget(btn_img_add)
    btn_img_up = QPushButton("上移")
    btn_img_down = QPushButton("下移")
    btn_img_del = QPushButton("删除选中")
    img_btn_row.addWidget(btn_img_up)
    img_btn_row.addWidget(btn_img_down)
    img_btn_row.addWidget(btn_img_del)
    img_btn_row.addStretch(1)
    img_layout.addLayout(img_btn_row)
    layout.addWidget(img_group)

    status_label = QLabel("正在获取编辑数据…")
    status_label.setStyleSheet("color: #666;")
    layout.addWidget(status_label)

    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    )
    btn_ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
    btn_ok.setText("提交编辑")
    btn_cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
    layout.addWidget(buttons)

    # 缓存：editdetail 返回的完整 data；图片列表顺序与界面一致
    d._data = None
    d._image_list = []  # list of dict (imageInfoDOList 元素)

    def fill_form(data: dict):
        text_dto = data.get("itemTextDTO") or {}
        title_edit.setText((text_dto.get("title") or "").strip())
        desc_edit.setPlainText((text_dto.get("desc") or "").strip())
        price_dto = data.get("itemPriceDTO") or {}
        price_cent = price_dto.get("priceInCent") or price_dto.get("price") or 0
        try:
            price_yuan = int(price_cent) / 100.0
        except (TypeError, ValueError):
            price_yuan = 0
        price_edit.setText("%.2f" % price_yuan if price_yuan else "")
        orig_cent = price_dto.get("origPriceInCent") or price_dto.get("origPrice") or price_cent
        try:
            orig_yuan = int(orig_cent) / 100.0
        except (TypeError, ValueError):
            orig_yuan = 0
        orig_edit.setText("%.2f" % orig_yuan if orig_yuan else "")
        qty = data.get("quantity")
        try:
            qty = int(qty) if qty is not None else 1
        except (TypeError, ValueError):
            qty = 1
        qty_edit.setText(str(qty))
        can_bargain_cb.setChecked(
            str(data.get("canBargain") or data.get("supportBargainPrice") or "").strip().lower() in ("true", "1", "yes")
        )
        post_fee_dto = data.get("itemPostFeeDTO") or {}
        def _bool(v):
            return str(v or "").strip().lower() in ("true", "1", "yes")
        free_ship_cb.setChecked(_bool(post_fee_dto.get("canFreeShipping")))
        only_self_cb.setChecked(_bool(post_fee_dto.get("onlyTakeSelf")))
        post_cent = post_fee_dto.get("postPriceInCent") or post_fee_dto.get("postPrice") or 0
        try:
            post_yuan = int(post_cent) / 100.0
        except (TypeError, ValueError):
            post_yuan = 0
        post_edit.setText("%.2f" % post_yuan if post_yuan else "")
        imgs = data.get("imageInfoDOList") or []
        d._image_list = [copy.deepcopy(x) for x in imgs]
        img_list.clear()
        url_item_pairs = []
        for i, img in enumerate(d._image_list):
            url = (img.get("picUrl") or img.get("url") or "").strip()
            item = QListWidgetItem(_placeholder_icon(), "")
            item.setData(Qt.ItemDataRole.UserRole, i)
            img_list.addItem(item)
            url_item_pairs.append((url, item))
        _schedule_thumbnails_network(d, url_item_pairs)
        btn_img_add.setEnabled(True)

    def on_fetch_clicked():
        btn_fetch.setEnabled(False)
        status_label.setText("正在获取编辑数据…")
        if not getattr(main_window, "_edit_test_fetch_detail_for_dialog", None):
            status_label.setText("当前版本不支持弹窗拉取，请使用功能区「编辑商品测试」。")
            btn_fetch.setEnabled(True)
            return

        def on_done(success, data_or_error):
            btn_fetch.setEnabled(True)
            if success:
                d._data = data_or_error
                fill_form(data_or_error)
                status_label.setText("已获取，可修改后点击「提交编辑」。")
            else:
                status_label.setText("获取失败: %s" % (data_or_error or ""))

        main_window._edit_test_fetch_detail_for_dialog(str(item_id).strip(), on_done)

    btn_fetch.clicked.connect(on_fetch_clicked)

    def sync_image_list_order():
        """按列表控件当前顺序更新 d._image_list（用于删除或移动后提交顺序正确）"""
        order = []
        for i in range(img_list.count()):
            item = img_list.item(i)
            idx = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(idx, int) and 0 <= idx < len(d._image_list):
                order.append(d._image_list[idx])
        if order:
            d._image_list = order
        for i in range(img_list.count()):
            img_list.item(i).setData(Qt.ItemDataRole.UserRole, i)

    def on_img_up():
        row = img_list.currentRow()
        if row <= 0:
            return
        item = img_list.takeItem(row)
        img_list.insertItem(row - 1, item)
        img_list.setCurrentRow(row - 1)
        sync_image_list_order()

    def on_img_down():
        row = img_list.currentRow()
        if row < 0 or row >= img_list.count() - 1:
            return
        item = img_list.takeItem(row)
        img_list.insertItem(row + 1, item)
        img_list.setCurrentRow(row + 1)
        sync_image_list_order()

    def on_img_del():
        row = img_list.currentRow()
        if row < 0:
            return
        img_list.takeItem(row)
        sync_image_list_order()

    btn_img_up.clicked.connect(on_img_up)
    btn_img_down.clicked.connect(on_img_down)
    btn_img_del.clicked.connect(on_img_del)

    def on_img_add():
        if not d._data:
            QMessageBox.warning(d, "提示", "请先获取编辑数据后再添加图片。")
            return
        path, _ = QFileDialog.getOpenFileName(
            d, "选择要上传的图片", "", "图片 (*.png *.jpg *.jpeg *.gif *.webp);;所有文件 (*.*)"
        )
        if not path or not path.strip():
            return
        if not getattr(main_window, "_upload_image_for_edit", None):
            QMessageBox.warning(d, "提示", "当前版本不支持图片上传。")
            return
        status_label.setText("正在上传图片…")
        btn_img_add.setEnabled(False)

        def on_upload_done(url_or_none, error_msg):
            btn_img_add.setEnabled(True)
            if url_or_none:
                entry = {
                    "picUrl": url_or_none,
                    "url": url_or_none,
                    "major": False,
                    "widthSize": "360",
                    "heightSize": "326",
                    "type": 0,
                    "extraInfo": {"raw": "false", "isT": "false", "isH": "false"},
                }
                d._image_list.append(entry)
                idx = len(d._image_list) - 1
                item = QListWidgetItem(_placeholder_icon(), "")
                item.setData(Qt.ItemDataRole.UserRole, idx)
                img_list.addItem(item)
                _load_one_thumbnail(d, url_or_none, item)
                status_label.setText("已添加 1 张图片，可修改后点击「提交编辑」。")
            else:
                status_label.setText("上传失败: %s" % (error_msg or ""))
                QMessageBox.warning(d, "提示", "上传失败: %s" % (error_msg or "未知错误"))

        main_window._upload_image_for_edit(path.strip(), on_upload_done)

    btn_img_add.clicked.connect(on_img_add)

    def on_submit():
        if not d._data:
            QMessageBox.warning(d, "提示", "尚未获取到编辑数据，请稍候或点击「重新获取编辑数据」后再提交。")
            return
        title = title_edit.text().strip()
        desc = desc_edit.toPlainText().strip()
        try:
            price_yuan = float(price_edit.text().strip()) if price_edit.text().strip() else 0
            price_cent = int(round(price_yuan * 100))
        except (TypeError, ValueError):
            price_cent = 0
        try:
            orig_cent = int(round(float(orig_edit.text().strip()) * 100)) if orig_edit.text().strip() else price_cent
        except (TypeError, ValueError):
            orig_cent = price_cent
        try:
            qty = int(qty_edit.text().strip()) if qty_edit.text().strip() else 1
        except (TypeError, ValueError):
            qty = 1
        try:
            post_yuan = float(post_edit.text().strip()) if post_edit.text().strip() else 0
            post_price_cent = int(round(post_yuan * 100))
        except (TypeError, ValueError):
            post_price_cent = 0
        sync_image_list_order()
        data = _apply_form_to_data(
            d._data,
            title=title,
            desc=desc,
            price_cent=price_cent,
            orig_cent=orig_cent,
            quantity=qty,
            can_bargain=can_bargain_cb.isChecked(),
            only_self=only_self_cb.isChecked(),
            free_ship=free_ship_cb.isChecked(),
            post_price_cent=post_price_cent,
            item_status_choice=status_combo.currentText().strip(),
            image_list=d._image_list,
        )
        btn_ok.setEnabled(False)
        status_label.setText("正在提交…")

        def on_result(success, msg):
            btn_ok.setEnabled(True)
            status_label.setText(msg)
            if success:
                QMessageBox.information(d, "提示", msg)
                d.accept()

        if not getattr(main_window, "_edit_test_submit_with_data", None):
            status_label.setText("当前版本不支持弹窗提交。")
            btn_ok.setEnabled(True)
            return
        main_window._edit_test_submit_with_data(data, on_result)

    def on_cancel():
        d.reject()

    buttons.accepted.connect(on_submit)
    buttons.rejected.connect(on_cancel)

    # 打开弹窗时自动获取编辑数据，无需再点「获取编辑数据」
    QTimer.singleShot(150, on_fetch_clicked)

    d.exec()
