#!/usr/bin/env python3
"""
全局设置页：多账号管理、鉴权、系统用户信息维护、全局综合设置。
"""

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QGroupBox,
    QScrollArea, QFrame, QMessageBox, QTableWidget, QTableWidgetItem,
    QHeaderView, QSizePolicy, QDialog, QPlainTextEdit, QComboBox,
    QDialogButtonBox, QLineEdit, QFormLayout, QCheckBox,
)
from PyQt6.QtCore import Qt, QUrl, QTimer, QByteArray, QBuffer, QIODevice
from PyQt6.QtGui import QPixmap, QImage, QBrush, QColor

try:
    from PyQt6.QtNetwork import QNetworkCookie
except Exception:
    QNetworkCookie = None

try:
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript
except Exception:
    QWebEngineView = None
    QWebEnginePage = None
    QWebEngineProfile = None
    QWebEngineScript = None

try:
    from loguru import logger
except Exception:
    logger = None

def _qr_log(msg, *args, **kwargs):
    if logger:
        if args:
            try:
                msg = msg % args
            except (TypeError, ValueError):
                msg = msg + " " + " ".join(repr(a) for a in args)
        logger.warning("[登录二维码] " + str(msg), **kwargs)


def _get_current_user_id():
    """当前登录用户的 user_id，未登录返回 None。"""
    try:
        from auth_local import get_current_user
        cur = get_current_user()
        return cur.get("user_id") if cur else None
    except Exception:
        return None


def _sync_im_users_to_db(main_window):
    """将当前已登录的 IM 店铺（_im_users）按标签顺序同步到数据库；先按 sync_key 匹配，无则按 unb 复用同用户已有店铺避免重复行。"""
    user_id = _get_current_user_id()
    if user_id is None:
        return
    users = getattr(main_window, "_im_users", None) or []
    if not users:
        return
    try:
        from db import db_manager
        dev = db_manager.get_current_device()
        device_id = dev.get("id") if dev else None
        current_shops = db_manager.get_shops_by_user_id(user_id)
        for i, u in enumerate(users):
            cookie_dict = u.get("cookie_dict") or {}
            unb = (u.get("page_unb") or cookie_dict.get("unb") or "").strip()
            if not unb:
                unb = "im_tab_%d" % i
            # 未登录（unb 为占位符）时，不写入数据库、不显示；只有取得真实 uid 后才同步
            if unb.startswith("im_tab_"):
                continue
            nickname = (u.get("nickname") or "").strip() or "店铺"
            cookie_str = "; ".join("%s=%s" % (k, v) for k, v in cookie_dict.items() if v)
            cookie_id = "shop_%s" % unb
            if cookie_str:
                db_manager.save_cookie(cookie_id, cookie_str, user_id)
            sync_key = "tab_%d" % i
            existing_by_sync = [s for s in current_shops if (s.get("sync_key") or "").strip() == sync_key]
            if existing_by_sync:
                db_manager.update_shop(existing_by_sync[0]["id"], user_id, nickname=nickname, cookie_id=cookie_id, unb=unb, device_id=device_id)
            else:
                existing_by_unb = [s for s in current_shops if (s.get("unb") or "").strip() == unb]
                if existing_by_unb:
                    db_manager.update_shop(existing_by_unb[0]["id"], user_id, nickname=nickname, cookie_id=cookie_id, sync_key=sync_key, device_id=device_id)
                else:
                    is_default = len(current_shops) == 0
                    sid = db_manager.insert_shop(user_id, unb, nickname=nickname, cookie_id=cookie_id, is_default=is_default, sync_key=sync_key, device_id=device_id)
                    if sid:
                        current_shops.append({"sync_key": sync_key, "unb": unb})
        try:
            import auth_local
            auth_local.refresh_visible_unbs()
        except Exception:
            pass
    except Exception:
        pass


def _im_users_index_by_unb(main_window, unb):
    """根据 unb 在 _im_users 中的索引，找不到返回 None。"""
    users = getattr(main_window, "_im_users", None) or []
    for i, u in enumerate(users):
        u_unb = (u.get("page_unb") or (u.get("cookie_dict") or {}).get("unb") or "").strip()
        if u_unb == unb:
            return i
    return None


_MINI_LOGIN_URL = "https://passport.goofish.com/mini_login.htm?lang=zh_cn&appName=xianyu&appEntrance=web"
_GOOFISH_IM_URL = "https://www.goofish.com/im"


def _make_qr_pixmap_local(url_str):
    """用本地 qrcode 库生成二维码图，返回 QPixmap 或 None（不依赖外网 API）。"""
    if not url_str or not isinstance(url_str, str) or not url_str.strip():
        return None
    try:
        import qrcode
        from io import BytesIO
        qr = qrcode.QRCode(version=1, box_size=4, border=2)
        qr.add_data(url_str.strip())
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        buf = BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        qimg = QImage()
        if not qimg.loadFromData(buf.getvalue()):
            return None
        return QPixmap.fromImage(qimg)
    except Exception as e:
        _qr_log("本地生成二维码异常: %s", e)
        return None


def _make_qr_pixmap(code_content):
    """根据 codeContent 生成二维码图：优先本地 qrcode 库，失败则用外网 API。返回 QPixmap 或 None。"""
    if not code_content or not (isinstance(code_content, str) and code_content.strip().startswith("http")):
        return None
    pix = _make_qr_pixmap_local(code_content.strip())
    if pix and not pix.isNull():
        return pix
    try:
        from urllib.request import urlopen, Request
        from urllib.parse import quote
        url_to_encode = code_content.strip()
        api_url = "https://api.qrserver.com/v1/create-qr-code/?size=200x200&data=" + quote(url_to_encode, safe="")
        req = Request(api_url, headers={"User-Agent": "Mozilla/5.0"})
        img_data = urlopen(req, timeout=10).read()
        qimg = QImage()
        if not qimg.loadFromData(img_data):
            return None
        pix = QPixmap.fromImage(qimg)
        if pix.isNull():
            return None
        scale = min(200 / pix.width(), 200 / pix.height(), 1.0) if pix.width() and pix.height() else 1.0
        if scale < 1.0:
            pix = pix.scaled(int(pix.width() * scale), int(pix.height() * scale), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        return pix
    except Exception as e:
        _qr_log("生成二维码异常: %s", e)
        return None


def _fetch_and_show_login_qr(main_window, im_idx, qr_label):
    """双击离线：从 IM 页面读取已生成的 generate.do 响应（不弹窗、不自己请求），取 codeContent 显示二维码。"""
    users = getattr(main_window, "_im_users", None) or []
    if im_idx is None or im_idx < 0 or im_idx >= len(users):
        _qr_log("该账号无对应标签页 im_idx=%s len(users)=%s", im_idx, len(users))
        if qr_label:
            qr_label.setText("该账号无对应标签页，请先定位")
        return
    u = users[im_idx]
    view = u.get("view")
    if not view or not view.page():
        _qr_log("该账号页面不可用 im_idx=%s view=%s", im_idx, "no view" if not view else "no page")
        if qr_label:
            qr_label.setText("该账号页面不可用")
        return
    if qr_label:
        qr_label.setText("正在获取…")
        qr_label.setPixmap(QPixmap())
    _fetch_qr_from_im_page(main_window, im_idx, qr_label)


def _parse_generate_do(result):
    """从 generate.do 的 JSON 字符串中解析出 codeContent URL，失败返回 None。"""
    if not result or not isinstance(result, str) or not result.strip().startswith("{"):
        return None
    try:
        import json as _json
        data = _json.loads(result)
        c = (data.get("content") or {}).get("data") or {}
        url = (c.get("codeContent") or "").strip()
        if url and "qrcodeCheck" in url:
            return url.replace("&amp;", "&")
    except Exception:
        pass
    return None


def _fetch_qr_from_im_page(main_window, im_idx, qr_label):
    """从当前账号 IM 页面（或其中 iframe）已请求到的 generate.do 响应里读取 JSON，取 codeContent 生成二维码；无则先在该标签加载 mini_login 再读。不另开弹窗请求。"""
    if not (QWebEngineView and QWebEnginePage):
        if qr_label:
            qr_label.setText("缺少 WebEngine")
        return
    users = getattr(main_window, "_im_users", None) or []
    if im_idx is None or im_idx < 0 or im_idx >= len(users):
        if qr_label:
            qr_label.setText("该账号无对应标签页")
        return
    acc_view = users[im_idx].get("view")
    if not acc_view or not acc_view.page():
        if qr_label:
            qr_label.setText("该账号页面不可用")
        return

    dlg_panel = QDialog(main_window)
    dlg_panel.setModal(False)
    dlg_panel.setWindowTitle("扫码登录 - 操作")
    dlg_panel.setMinimumSize(320, 480)
    layout_panel = QVBoxLayout(dlg_panel)
    qr_label_panel = QLabel("正在获取…")
    qr_label_panel.setFixedSize(220, 220)
    qr_label_panel.setAlignment(Qt.AlignmentFlag.AlignCenter)
    qr_label_panel.setStyleSheet("background:#f5f5f5; border:1px solid #ddd;")
    layout_panel.addWidget(qr_label_panel)
    layout_panel.addWidget(QLabel("读取到的 JSON："))
    json_text = QPlainTextEdit()
    json_text.setPlaceholderText("generate.do 返回的 JSON 将显示在这里（从 IM 页面读取）")
    json_text.setReadOnly(True)
    json_text.setMinimumHeight(120)
    json_text.setMaximumHeight(200)
    json_text.setStyleSheet("font-family: monospace; font-size: 11px;")
    layout_panel.addWidget(json_text)
    btn_reload = QPushButton("已扫码，刷新 IM")
    layout_panel.addWidget(btn_reload)
    btn_close = QPushButton("关闭")
    layout_panel.addWidget(btn_close)

    im_url = getattr(main_window, "IM_URL", _GOOFISH_IM_URL)

    def _reload_im():
        if acc_view and acc_view.page():
            acc_view.load(QUrl(im_url))
            _qr_log("已刷新 IM 标签 im_idx=%s", im_idx)

    def _try_show_qr(raw_json):
        raw_json = (raw_json if isinstance(raw_json, str) else "") or ""
        if raw_json.strip():
            json_text.setPlainText(raw_json.strip())
        code_content = _parse_generate_do(raw_json)
        if code_content:
            pix = _make_qr_pixmap(code_content)
            if pix and not pix.isNull():
                qr_label_panel.setPixmap(pix.scaled(220, 220, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
                _qr_log("从 IM 页面读取到 codeContent，已生成二维码 im_idx=%s", im_idx)
            else:
                qr_label_panel.setText("二维码生成失败")
        else:
            qr_label_panel.setText("未取到 codeContent\n请先在 IM 页打开登录/扫码入口")

    def _read_and_show(retry_count=0):
        def _on_read(result):
            raw = (result if isinstance(result, str) else "") or ""
            if raw.strip():
                _qr_log("读到 __xianyuGenerateDoBody 长度=%s im_idx=%s", len(raw), im_idx)
                _try_show_qr(raw)
                return
            if retry_count < 3:
                _qr_log("未读到 generate.do，1s 后重试 (%s/3) im_idx=%s", retry_count + 1, im_idx)
                QTimer.singleShot(1000, lambda: _read_and_show(retry_count + 1))
            else:
                _qr_log("重试 3 次后仍未读到 generate.do im_idx=%s", im_idx)
                qr_label_panel.setText("未读到 generate.do 响应\n请在该账号 IM 页打开登录/扫码后再试")

        acc_view.page().runJavaScript("window.__xianyuGenerateDoBody || null;", _on_read)

    def _on_mini_loaded(ok):
        try:
            acc_view.page().loadFinished.disconnect(_on_mini_loaded)
        except Exception:
            pass
        _qr_log("登录页加载完成，1.5s 后读取 __xianyuGenerateDoBody im_idx=%s", im_idx)
        QTimer.singleShot(1500, _read_and_show)

    def _maybe_load_mini_login():
        def _on_first_read(result):
            raw = (result if isinstance(result, str) else "") or ""
            if raw.strip():
                _qr_log("首次即读到 __xianyuGenerateDoBody 长度=%s im_idx=%s", len(raw), im_idx)
                _try_show_qr(raw)
                dlg_panel.show()
                dlg_panel.raise_()
                return
            _qr_log("当前页未读到 generate.do，在该标签加载 mini_login 再读 im_idx=%s", im_idx)
            acc_view.page().loadFinished.connect(_on_mini_loaded)
            acc_view.load(QUrl(_MINI_LOGIN_URL))
            dlg_panel.show()
            qr_label_panel.setText("正在打开登录页…")

        _qr_log("开始从 IM 页面读取 generate.do im_idx=%s", im_idx)
        acc_view.page().runJavaScript("window.__xianyuGenerateDoBody || null;", _on_first_read)

    btn_close.clicked.connect(dlg_panel.close)
    btn_reload.clicked.connect(_reload_im)

    _maybe_load_mini_login()
    dlg_panel.exec()


def _show_device_management_dialog(main_window):
    """设备管理对话框：列表全部设备，可分配/取消分配给用户。仅超管可用。"""
    from db import db_manager
    dlg = QDialog(main_window)
    dlg.setWindowTitle("设备管理")
    dlg.setMinimumSize(720, 400)
    layout = QVBoxLayout(dlg)
    table = QTableWidget()
    table.setColumnCount(7)
    table.setHorizontalHeaderLabels(["ID", "设备名", "设备标识", "状态", "所属用户", "备注", "操作"])
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    layout.addWidget(table)
    btn_refresh = QPushButton("刷新")
    layout.addWidget(btn_refresh)

    def _fill_table():
        table.setRowCount(0)
        devices = db_manager.list_all_devices()
        users = {u["id"]: u["username"] for u in db_manager.get_all_users()}
        for row, d in enumerate(devices):
            table.insertRow(row)
            table.setItem(row, 0, QTableWidgetItem(str(d.get("id", ""))))
            table.setItem(row, 1, QTableWidgetItem((d.get("device_name") or "").strip() or "—"))
            _ident = (d.get("device_identifier") or "").strip()
            table.setItem(row, 2, QTableWidgetItem(_ident[:40] + "…" if len(_ident) > 40 else (_ident or "—")))
            table.setItem(row, 3, QTableWidgetItem((d.get("status") or "").strip() or "—"))
            uid = d.get("user_id")
            table.setItem(row, 4, QTableWidgetItem(users.get(uid, str(uid) if uid else "未分配")))
            table.setItem(row, 5, QTableWidgetItem((d.get("remark") or "").strip() or "—"))
            device_id = d.get("id")
            btn_assign = QPushButton("分配" if (uid is None) else "改派")
            btn_assign.setProperty("device_id", device_id)
            btn_assign.setProperty("current_user_id", uid)
            btn_cancel = QPushButton("取消分配")
            btn_cancel.setProperty("device_id", device_id)
            btn_cancel.setVisible(uid is not None)
            cell = QWidget()
            cell_layout = QHBoxLayout(cell)
            cell_layout.setContentsMargins(2, 2, 2, 2)
            cell_layout.addWidget(btn_assign)
            cell_layout.addWidget(btn_cancel)
            table.setCellWidget(row, 6, cell)

            def _on_assign(dev_id, cur_uid):
                sub = QDialog(dlg)
                sub.setWindowTitle("分配给用户")
                sub_layout = QVBoxLayout(sub)
                sub_layout.addWidget(QLabel("选择用户："))
                combo = QComboBox()
                for u in db_manager.get_all_users():
                    combo.addItem("%s (%s)" % (u.get("username", ""), u.get("role", "")), u.get("id"))
                sub_layout.addWidget(combo)
                bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
                bb.accepted.connect(sub.accept)
                bb.rejected.connect(sub.reject)
                sub_layout.addWidget(bb)
                if sub.exec() == QDialog.DialogCode.Accepted and combo.currentData() is not None:
                    if db_manager.assign_device_to_user(dev_id, combo.currentData()):
                        QMessageBox.information(dlg, "成功", "已分配设备给该用户。")
                        _fill_table()
                    else:
                        QMessageBox.warning(dlg, "失败", "分配失败。")

            def _on_cancel(dev_id):
                if db_manager.assign_device_to_user(dev_id, None):
                    QMessageBox.information(dlg, "成功", "已取消分配。")
                    _fill_table()
                else:
                    QMessageBox.warning(dlg, "失败", "取消分配失败。")

            btn_assign.clicked.connect(lambda checked, did=device_id, cu=uid: _on_assign(did, cu))
            btn_cancel.clicked.connect(lambda checked, did=device_id: _on_cancel(did))

    _fill_table()
    btn_refresh.clicked.connect(_fill_table)
    dlg.exec()


def _role_display(role):
    r = (role or "").strip()
    if r == "super_admin":
        return "超管"
    if r == "agent":
        return "代理商"
    if r == "user":
        return "注册用户"
    return r or "—"


def _show_user_management_dialog(main_window):
    """用户管理对话框：列表全部用户、角色与上级关系，超管可创建下级用户。仅超管可用。"""
    from db import db_manager
    from auth_local import get_current_user
    cur = get_current_user()
    if not cur or (cur.get("role") or "").strip() != "super_admin":
        QMessageBox.warning(main_window, "权限不足", "仅超级管理员可打开用户管理。")
        return
    creator_id = cur.get("user_id")
    creator_role = cur.get("role")

    dlg = QDialog(main_window)
    dlg.setWindowTitle("用户管理")
    dlg.setMinimumSize(800, 420)
    layout = QVBoxLayout(dlg)
    table = QTableWidget()
    table.setColumnCount(8)
    table.setHorizontalHeaderLabels(["ID", "用户名", "邮箱", "角色", "上级用户", "状态", "创建时间", "操作"])
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    layout.addWidget(table)
    btn_row = QHBoxLayout()
    btn_refresh = QPushButton("刷新")
    btn_create = QPushButton("创建用户")
    btn_row.addWidget(btn_refresh)
    btn_row.addWidget(btn_create)
    btn_row.addStretch()
    layout.addLayout(btn_row)

    def _fill_table():
        table.setRowCount(0)
        users = db_manager.get_all_users_for_admin()
        id_to_username = {u["id"]: u["username"] for u in users}
        for row, u in enumerate(users):
            table.insertRow(row)
            table.setItem(row, 0, QTableWidgetItem(str(u.get("id", ""))))
            table.setItem(row, 1, QTableWidgetItem((u.get("username") or "").strip() or "—"))
            table.setItem(row, 2, QTableWidgetItem((u.get("email") or "").strip() or "—"))
            role = (u.get("role") or "").strip()
            uid = u.get("id")
            role_item = QTableWidgetItem(_role_display(role))
            if role != "super_admin":
                role_item.setData(Qt.ItemDataRole.UserRole, {"uid": uid, "role": role})
                role_item.setToolTip("点击切换角色")
                role_item.setForeground(QBrush(QColor(0, 102, 204)))
            table.setItem(row, 3, role_item)
            pid = u.get("parent_user_id")
            table.setItem(row, 4, QTableWidgetItem(id_to_username.get(pid, "—") if pid else "—"))
            active = u.get("is_active")
            if active is None:
                active = True
            table.setItem(row, 5, QTableWidgetItem("正常" if active else "禁用"))
            created = u.get("created_at")
            table.setItem(row, 6, QTableWidgetItem(str(created)[:19] if created else "—"))
            if role != "super_admin":
                btn_parent = QPushButton("改上级")
                btn_parent.setStyleSheet("QPushButton { padding: 2px 8px; }")
                cell_w = QWidget()
                cell_ly = QHBoxLayout(cell_w)
                cell_ly.setContentsMargins(2, 0, 2, 0)
                cell_ly.addWidget(btn_parent)
                table.setCellWidget(row, 7, cell_w)

                def _on_change_parent(uid_, role_):
                    sub = QDialog(dlg)
                    sub.setWindowTitle("修改上级")
                    sub.setMinimumWidth(320)
                    sub_ly = QVBoxLayout(sub)
                    sub_ly.addWidget(QLabel("选择新的上级用户："))
                    combo = QComboBox()
                    combo.addItem("— 无（注册用户不选则归 admin）—", None)
                    for uu in db_manager.get_all_users_for_admin():
                        if uu.get("id") == uid_:
                            continue
                        rr = (uu.get("role") or "").strip()
                        if role_ == "agent" and rr == "super_admin":
                            combo.addItem("%s (超管)" % (uu.get("username") or ""), uu.get("id"))
                        elif role_ == "user" and rr in ("super_admin", "agent"):
                            combo.addItem("%s (%s)" % (uu.get("username") or "", _role_display(rr)), uu.get("id"))
                    sub_ly.addWidget(combo)
                    bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
                    bb.accepted.connect(sub.accept)
                    bb.rejected.connect(sub.reject)
                    sub_ly.addWidget(bb)
                    if sub.exec() == QDialog.DialogCode.Accepted:
                        new_pid = combo.currentData()
                        if db_manager.update_user_parent(uid_, new_pid):
                            QMessageBox.information(dlg, "成功", "上级已更新。")
                            _fill_table()
                        else:
                            QMessageBox.warning(dlg, "失败", "更新失败，请检查层级是否合规。")

                btn_parent.clicked.connect(lambda checked, uid_=uid, role_=role: _on_change_parent(uid_, role_))
            else:
                table.setItem(row, 7, QTableWidgetItem("—"))

    def _on_role_cell_clicked(row, col):
        if col != 3:
            return
        role_item = table.item(row, 3)
        if not role_item:
            return
        data = role_item.data(Qt.ItemDataRole.UserRole)
        if not data:
            return
        uid_, old_role_ = data.get("uid"), data.get("role")
        sub = QDialog(dlg)
        sub.setWindowTitle("切换角色")
        sub.setMinimumWidth(280)
        sub_ly = QVBoxLayout(sub)
        sub_ly.addWidget(QLabel("选择新角色："))
        combo = QComboBox()
        combo.addItem("注册用户", "user")
        combo.addItem("代理商", "agent")
        combo.addItem("超级管理员", "super_admin")
        idx = 0 if old_role_ == "user" else (1 if old_role_ == "agent" else 2)
        combo.setCurrentIndex(idx)
        sub_ly.addWidget(combo)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(sub.accept)
        bb.rejected.connect(sub.reject)
        sub_ly.addWidget(bb)
        if sub.exec() == QDialog.DialogCode.Accepted:
            new_role = combo.currentData()
            if db_manager.update_user_role(uid_, new_role, creator_id, creator_role):
                QMessageBox.information(dlg, "成功", "角色已更新。")
                _fill_table()
            else:
                QMessageBox.warning(dlg, "失败", "更新失败。")

    table.cellClicked.connect(_on_role_cell_clicked)

    def _on_create():
        sub = QDialog(dlg)
        sub.setWindowTitle("创建用户")
        sub.setMinimumWidth(360)
        form = QFormLayout(sub)
        le_username = QLineEdit()
        le_username.setPlaceholderText("用户名，唯一")
        form.addRow("用户名:", le_username)
        le_email = QLineEdit()
        le_email.setPlaceholderText("邮箱，唯一")
        form.addRow("邮箱:", le_email)
        le_pwd = QLineEdit()
        le_pwd.setEchoMode(QLineEdit.EchoMode.Password)
        le_pwd.setPlaceholderText("密码")
        form.addRow("密码:", le_pwd)
        le_confirm = QLineEdit()
        le_confirm.setEchoMode(QLineEdit.EchoMode.Password)
        le_confirm.setPlaceholderText("再次输入密码")
        form.addRow("确认密码:", le_confirm)
        le_real_name = QLineEdit()
        le_real_name.setPlaceholderText("姓名")
        form.addRow("姓名:", le_real_name)
        le_phone = QLineEdit()
        le_phone.setPlaceholderText("手机号")
        form.addRow("手机号:", le_phone)
        combo_role = QComboBox()
        combo_role.addItem("注册用户", "user")
        combo_role.addItem("代理商", "agent")
        form.addRow("角色:", combo_role)
        combo_parent = QComboBox()
        combo_parent.addItem("— 不选则默认归 admin 管理 —", None)
        for u in db_manager.get_all_users_for_admin():
            rr = (u.get("role") or "").strip()
            if rr == "super_admin":
                combo_parent.addItem("%s (超管)" % (u.get("username") or ""), u.get("id"))
            elif rr == "agent":
                combo_parent.addItem("%s (代理商)" % (u.get("username") or ""), u.get("id"))
        form.addRow("上级用户:", combo_parent)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(sub.accept)
        bb.rejected.connect(sub.reject)
        form.addRow(bb)
        if sub.exec() != QDialog.DialogCode.Accepted:
            return
        username = (le_username.text() or "").strip()
        email = (le_email.text() or "").strip()
        password = le_pwd.text() or ""
        confirm = le_confirm.text() or ""
        role = combo_role.currentData() or "user"
        parent_id = combo_parent.currentData()
        real_name = (le_real_name.text() or "").strip()
        phone = (le_phone.text() or "").strip()
        if not username:
            QMessageBox.warning(dlg, "提示", "请输入用户名。")
            return
        if not email:
            QMessageBox.warning(dlg, "提示", "请输入邮箱。")
            return
        if not password:
            QMessageBox.warning(dlg, "提示", "请输入密码。")
            return
        if password != confirm:
            QMessageBox.warning(dlg, "提示", "两次密码不一致。")
            return
        if role == "agent":
            parent_id = creator_id
        ok = db_manager.create_user(username, email, password, role=role, parent_user_id=parent_id, creator_id=creator_id, creator_role=creator_role, real_name=real_name, phone=phone)
        if ok:
            QMessageBox.information(dlg, "成功", "用户已创建。")
            _fill_table()
        else:
            QMessageBox.warning(dlg, "失败", "创建失败，请检查用户名/邮箱是否已存在或层级是否合规。")

    _fill_table()
    btn_refresh.clicked.connect(_fill_table)
    btn_create.clicked.connect(_on_create)
    dlg.exec()


def _refresh_my_devices_shops_table(main_window):
    """刷新「我的设备与店铺」表格（修改归属等操作后调用）；参照商品列表：先 setRowCount 再 setItem，批量更新时暂停重绘。"""
    tbl = getattr(main_window, "settings_my_devices_shops_table", None)
    if tbl is None:
        return
    user_id = _get_current_user_id()
    if user_id is None:
        tbl.setRowCount(0)
        return
    try:
        from db import db_manager
        my_devices = db_manager.list_devices_for_user(user_id)
        shops = db_manager.get_shops_by_user_id(user_id)
        no_device_shops = [s for s in (shops or []) if s.get("device_id") is None]
        by_device = {}
        for d in (my_devices or []):
            did = d.get("id")
            by_device[did] = [s for s in (shops or []) if s.get("device_id") == did]
        col_headers = ["无设备分配"] + [(d.get("device_name") or "").strip() or ("设备%d" % d.get("id", 0)) for d in (my_devices or [])]
        col_lists = [no_device_shops] + [by_device.get(d.get("id"), []) for d in (my_devices or [])]
        n_cols = len(col_headers)
        n_rows = max(len(lst) for lst in col_lists) if col_lists else 0
        tbl.setUpdatesEnabled(False)
        try:
            tbl.setColumnCount(n_cols)
            tbl.setHorizontalHeaderLabels(col_headers)
            tbl.setRowCount(n_rows)
            for r in range(n_rows):
                for c, lst in enumerate(col_lists):
                    s = lst[r] if r < len(lst) else None
                    if s:
                        nick = (s.get("nickname") or "").strip() or "—"
                        tab_no = shop_no if shop_no is not None else (r + 1)
                        tbl.setItem(r, c, QTableWidgetItem("%s (标签%d)" % (nick, tab_no)))
                    else:
                        tbl.setItem(r, c, QTableWidgetItem(""))
        finally:
            tbl.setUpdatesEnabled(True)
    except Exception:
        pass


def _invalidate_settings_shops_cache(main_window):
    """解绑、调整归属等操作后调用，使下次进全局设置时重新同步并更新缓存。"""
    if hasattr(main_window, "_settings_shops_cache"):
        main_window._settings_shops_cache = None


def _load_shops_table_data(user_id):
    """子线程：查库返回店铺表所需数据。返回 dict(user_id, shops, device_name, id_to_username, id_to_device)。"""
    try:
        from db import db_manager
        from auth_local import set_visible_unbs_from_shops, get_current_user
        shops = []
        if user_id is not None:
            try:
                u = db_manager.get_user_by_id(user_id)
                role = (str(u.get("role") or u.get("Role") or "").strip().lower() or "user") if u else "user"
                parent = u.get("parent_user_id") if u else None
                shops = db_manager.get_visible_shops_with_nickname(user_id, role, parent) or []
                set_visible_unbs_from_shops(shops, user_id)
            except Exception:
                pass
        device_name = "—"
        try:
            dev = db_manager.get_current_device()
            device_name = (dev.get("device_name") or "本机").strip() if dev else "—"
        except Exception:
            pass
        id_to_username = {}
        id_to_device = {}
        try:
            uids = list(dict.fromkeys(s.get("user_id") for s in (shops or []) if s.get("user_id") is not None))
            cur = get_current_user()
            if cur and cur.get("user_id") is not None:
                uids = list(dict.fromkeys([cur["user_id"]] + uids))
            if uids:
                users_map = db_manager.get_users_by_ids(uids)
                id_to_username = {uid: (u.get("username") or "—").strip() for uid, u in users_map.items()}
            dids = list(dict.fromkeys(s.get("device_id") for s in (shops or []) if s.get("device_id") is not None))
            if dids:
                devices_map = db_manager.get_devices_by_ids(dids)
                id_to_device = {did: (d.get("device_name") or "—").strip() for did, d in devices_map.items()}
        except Exception:
            pass
        return {"user_id": user_id, "shops": shops, "device_name": device_name, "id_to_username": id_to_username, "id_to_device": id_to_device}
    except Exception:
        return {"user_id": user_id, "shops": [], "device_name": "—", "id_to_username": {}, "id_to_device": {}}


def _apply_shops_table_result(main_window, data):
    """主线程：将子线程查到的店铺数据填入表格。"""
    table = getattr(main_window, "settings_shops_table", None)
    if not table or not data:
        return
    user_id = data.get("user_id")
    shops = data.get("shops") or []
    device_name = data.get("device_name") or "—"
    id_to_username = data.get("id_to_username") or {}
    id_to_device = data.get("id_to_device") or {}
    table.setUpdatesEnabled(False)
    try:
        table.setRowCount(0)
        if user_id is None:
            table.setRowCount(1)
            table.setItem(0, 0, QTableWidgetItem("请先登录。"))
            table.setSpan(0, 0, 1, table.columnCount())
            return
        try:
            from ui_tab_im import get_im_online_by_tab_index
        except Exception:
            get_im_online_by_tab_index = lambda idx, **kw: False
        if shops:
            main_window._settings_shops_cache = {
                "user_id": user_id,
                "shops": shops,
                "device_name": device_name,
                "id_to_username": id_to_username,
                "id_to_device": id_to_device,
            }
        current_index = getattr(main_window, "_current_im_index", 0)
        if shops:
            table.setRowCount(len(shops))
            for row, s in enumerate(shops):
                sid = s.get("id")
                unb = (s.get("unb") or "").strip()
                shop_no = s.get("shop_no")
                tab_no = shop_no if shop_no is not None else (row + 1)
                item0 = QTableWidgetItem("标签%d" % tab_no)
                item0.setData(Qt.ItemDataRole.UserRole, sid)
                table.setItem(row, 0, item0)
                table.setItem(row, 1, QTableWidgetItem((s.get("nickname") or "").strip() or "—"))
                table.setItem(row, 2, QTableWidgetItem(unb or "—"))
                table.setItem(row, 3, QTableWidgetItem((s.get("remark") or "").strip() or "—"))
                is_default = s.get("is_default")
                table.setItem(row, 4, QTableWidgetItem("是" if is_default else "否"))
                sync_key = (s.get("sync_key") or "").strip()
                if sync_key and sync_key.startswith("tab_"):
                    try:
                        im_idx = int(sync_key[4:])
                    except ValueError:
                        im_idx = _im_users_index_by_unb(main_window, unb)
                else:
                    im_idx = _im_users_index_by_unb(main_window, unb)
                is_online = get_im_online_by_tab_index(im_idx) if im_idx is not None else False
                item_online = QTableWidgetItem("在线" if is_online else "离线")
                item_online.setData(Qt.ItemDataRole.UserRole, im_idx)
                table.setItem(row, 5, item_online)
                shop_device_name = id_to_device.get(s.get("device_id"), "—") if s.get("device_id") else "—"
                table.setItem(row, 6, QTableWidgetItem(shop_device_name))
                table.setItem(row, 7, QTableWidgetItem(id_to_username.get(s.get("user_id"), "—")))
                btn_go = QPushButton("定位")
                btn_go.setStyleSheet("QPushButton { padding: 2px 8px; }")
                btn_go.clicked.connect(lambda checked=False, idx=im_idx: _on_go_im_tab(main_window, idx) if idx is not None else None)
                if im_idx is None:
                    btn_go.setEnabled(False)
                btn_del = QPushButton("解绑")
                btn_del.setStyleSheet("QPushButton { padding: 2px 8px; color: #c00; }")
                btn_del.clicked.connect(lambda checked=False, shop_id=sid: _on_unbind_shop_from_db(main_window, shop_id))
                cell = QWidget()
                cell_layout = QHBoxLayout(cell)
                cell_layout.setContentsMargins(2, 0, 2, 0)
                cell_layout.addWidget(btn_go)
                cell_layout.addWidget(btn_del)
                table.setItem(row, 8, QTableWidgetItem("已转聊"))
                table.setCellWidget(row, 9, cell)
        else:
            # 严格对应数据库：当前用户在库中无店铺时只显示提示，不拿本机 IM 标签充数
            table.setRowCount(1)
            table.setItem(0, 0, QTableWidgetItem("当前用户在数据库中暂无店铺；请在消息页登录店铺，打开本页时会自动同步到数据库。"))
            table.setSpan(0, 0, 1, table.columnCount())
        try:
            from ui_tab_im import _update_im_tab_visibility
            _update_im_tab_visibility(main_window)
        except Exception:
            pass
    finally:
        table.setUpdatesEnabled(True)


def _refresh_shops_table(main_window):
    """多账号管理列表：子线程查库，主线程填表，避免打开/刷新全局设置时卡顿。"""
    table = getattr(main_window, "settings_shops_table", None)
    if not table:
        return
    user_id = _get_current_user_id()

    def _worker():
        data = _load_shops_table_data(user_id)
        if getattr(main_window, "settings_shops_table_result", None):
            main_window.settings_shops_table_result.emit(data)

    import threading
    threading.Thread(target=_worker, daemon=True).start()


def _on_unbind_shop_from_db(main_window, shop_id):
    """从数据库解绑店铺（并可选关闭对应 IM 标签）。"""
    user_id = _get_current_user_id()
    if user_id is None:
        return
    try:
        from db import db_manager
        shops = db_manager.get_shops_by_user_id(user_id)
        one = next((s for s in shops if s.get("id") == shop_id), None)
        unb = (one.get("unb") or "").strip() if one else ""
    except Exception:
        unb = ""
    if QMessageBox.question(main_window, "确认", "确定解绑该店铺？仅删除数据库记录，不删 Cookie。",
                            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                            QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
        return
    try:
        from db import db_manager
        if db_manager.delete_shop(shop_id, user_id):
            _invalidate_settings_shops_cache(main_window)
            im_idx = _im_users_index_by_unb(main_window, unb) if unb else None
            if im_idx is not None:
                close_fn = getattr(main_window, "_request_close_im_tab", None)
                if callable(close_fn) and len(getattr(main_window, "_im_users", None) or []) > 1:
                    close_fn(im_idx)
            _refresh_shops_table(main_window)
        else:
            QMessageBox.warning(main_window, "提示", "解绑失败")
    except Exception as e:
        QMessageBox.warning(main_window, "提示", "解绑失败: %s" % str(e))


def _on_go_im_tab(main_window, index):
    """切换到消息页并选中指定店铺标签。index 为 None 时不操作。"""
    if index is None:
        return
    bar = getattr(main_window, "_im_tab_bar", None)
    if bar is not None and 0 <= index < bar.count() - 1:
        bar.setCurrentIndex(index)
    if hasattr(main_window, "main_stack"):
        main_window.main_stack.setCurrentIndex(0)


def _on_close_im_tab(main_window, index):
    """关闭指定 IM 店铺标签（与消息页点 x 效果相同）。"""
    users = getattr(main_window, "_im_users", None) or []
    if len(users) <= 1:
        QMessageBox.warning(main_window, "提示", "至少保留一个店铺标签。")
        return
    if QMessageBox.question(main_window, "确认", "确定关闭该店铺标签？",
                            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                            QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
        return
    close_fn = getattr(main_window, "_request_close_im_tab", None)
    if callable(close_fn):
        close_fn(index)
        _refresh_shops_table(main_window)


def build_settings_tab(main_window):
    """构建全局设置页，返回 settings_widget。"""
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
    content = QWidget()
    layout = QVBoxLayout(content)
    layout.setSpacing(16)

    # 标题
    title = QLabel("全局设置")
    title.setStyleSheet("font-size: 18px; font-weight: bold; color: #333;")
    layout.addWidget(title)

    # 当前注册用户信息
    grp_current_user = QGroupBox("当前注册用户")
    grp_current_user.setStyleSheet("QGroupBox { font-weight: bold; }")
    cur_layout = QVBoxLayout(grp_current_user)
    try:
        device_name = getattr(main_window, "device_name", "") or ""
        if not device_name:
            try:
                from device_identity import get_device_display_name
                device_name = get_device_display_name()
            except Exception:
                device_name = "未知设备"
        def _format_sys_usage():
            try:
                import psutil
                cpu = psutil.cpu_percent(interval=None)
                mem = psutil.virtual_memory().percent
                return "CPU %d%% 内存 %d%%" % (int(cpu), int(mem))
            except Exception:
                return "—"
        sys_usage = _format_sys_usage()
        from auth_local import get_current_user, clear_current_user
        cur = get_current_user()
        # 软件版本号：读本地保存的「当前软件版本」（全局设置保存到本地文件，不存数据库）
        try:
            from version import get_local_app_version
            app_ver = get_local_app_version()
        except Exception:
            app_ver = getattr(main_window, "app_version", "")
        if cur:
            uid = cur.get("user_id") or 0
            username = cur.get("username", "")
            info = QLabel("软件版本号：%s\n用户 ID：%s\n用户名：%s\n当前电脑：%s  系统使用情况：%s" % (app_ver, "%03d" % uid, username, device_name, sys_usage))
            info.setStyleSheet("color: #333; padding: 8px 0;")
            info.setWordWrap(True)
            cur_layout.addWidget(info)
            main_window.settings_user_info_label = info
            main_window.settings_user_info_data = ("logged_in", app_ver, "%03d" % uid, username, device_name)
            btn_logout = QPushButton("退出登录")
            btn_logout.setStyleSheet("QPushButton { color: #c00; padding: 6px 12px; }")
            def _on_logout():
                clear_current_user()
                QMessageBox.information(main_window, "已退出", "已清除当前用户，请重启程序重新登录。")
                if hasattr(main_window, "close"):
                    main_window.close()
            btn_logout.clicked.connect(_on_logout)
            cur_layout.addWidget(btn_logout)
        else:
            no_login_label = QLabel("软件版本号：%s\n未登录（启动时应先登录；若未显示登录框请重启程序）。\n当前电脑：%s  系统使用情况：%s" % (app_ver, device_name, sys_usage))
            cur_layout.addWidget(no_login_label)
            main_window.settings_user_info_label = no_login_label
            main_window.settings_user_info_data = ("not_logged_in", app_ver, device_name)
        # 实时刷新系统使用情况（仅在当前为全局设置页时更新，约每 3 秒）
        def _refresh_sys_usage_display():
            lbl = getattr(main_window, "settings_user_info_label", None)
            data = getattr(main_window, "settings_user_info_data", None)
            if not lbl or not data or not getattr(main_window, "main_stack", None):
                return
            if main_window.main_stack.currentIndex() != 7:
                return
            usage = _format_sys_usage()
            if data[0] == "logged_in":
                _, ver, uid, username, dev = data
                lbl.setText("软件版本号：%s\n用户 ID：%s\n用户名：%s\n当前电脑：%s  系统使用情况：%s" % (ver, uid, username, dev, usage))
            else:
                _, ver, dev = data
                lbl.setText("软件版本号：%s\n未登录（启动时应先登录；若未显示登录框请重启程序）。\n当前电脑：%s  系统使用情况：%s" % (ver, dev, usage))
        _sys_usage_timer = QTimer(main_window)
        _sys_usage_timer.timeout.connect(_refresh_sys_usage_display)
        _sys_usage_timer.start(3000)
    except Exception as e:
        cur_layout.addWidget(QLabel("读取用户信息失败: %s" % str(e)))
    layout.addWidget(grp_current_user)

    # 各页面的功能说明（仅 admin/super_admin 可见，存 system_settings，key = page_help_{page_id}）
    try:
        from auth_local import get_current_user
        _cur = get_current_user()
        _is_admin = _cur and (_cur.get("role") or "").strip() == "super_admin"
        if _is_admin:
            PAGE_HELP_OPTIONS = [
                ("1688_collect", "1688采集"),
                ("collected_mgmt", "商品管理"),
                ("message", "消息"),
                ("function", "功能区"),
                ("collect", "商品采集"),
                ("browser_collect", "浏览器采集"),
                ("sold", "已售商品"),
                ("bought", "已买商品"),
                ("shop_data", "本店数据"),
                ("settings", "全局设置"),
                ("ai_service", "AI客服"),
            ]
            grp_page_help = QGroupBox("各页面的功能说明（仅管理员）")
            grp_page_help.setStyleSheet("QGroupBox { font-weight: bold; }")
            ph_layout = QVBoxLayout(grp_page_help)
            ph_layout.addWidget(QLabel("为各页面添加功能说明，在对应页面点击「功能说明」按钮时可查看。仅管理员可见本区块。"))
            ph_row = QHBoxLayout()
            ph_row.addWidget(QLabel("页面："))
            ph_combo = QComboBox()
            for _pid, _pname in PAGE_HELP_OPTIONS:
                ph_combo.addItem(_pname, _pid)
            ph_combo.setMinimumWidth(120)
            ph_row.addWidget(ph_combo)
            ph_row.addStretch()
            ph_layout.addLayout(ph_row)
            ph_edit = QPlainTextEdit()
            ph_edit.setPlaceholderText("输入该页面的功能说明文字，支持多行。保存后，用户在该页面点击「功能说明」即可看到。")
            ph_edit.setMinimumHeight(120)
            ph_edit.setMaximumHeight(200)
            ph_layout.addWidget(ph_edit)
            def _load_page_help():
                try:
                    from db import db_manager
                    idx = ph_combo.currentIndex()
                    if idx < 0 or idx >= len(PAGE_HELP_OPTIONS):
                        return
                    page_id = PAGE_HELP_OPTIONS[idx][0]
                    key = "page_help_" + page_id
                    raw = db_manager.get_system_setting(key)
                    ph_edit.setPlainText((raw or "").strip())
                except Exception:
                    ph_edit.setPlainText("")
            def _save_page_help():
                try:
                    from db import db_manager
                    idx = ph_combo.currentIndex()
                    if idx < 0 or idx >= len(PAGE_HELP_OPTIONS):
                        return
                    page_id = PAGE_HELP_OPTIONS[idx][0]
                    key = "page_help_" + page_id
                    text = ph_edit.toPlainText().strip()
                    db_manager.set_system_setting(key, text, "页面功能说明：" + PAGE_HELP_OPTIONS[idx][1])
                    QMessageBox.information(main_window, "保存成功", "已保存「%s」的功能说明。" % PAGE_HELP_OPTIONS[idx][1])
                except Exception as e:
                    QMessageBox.warning(main_window, "保存失败", str(e))
            ph_combo.currentIndexChanged.connect(lambda: _load_page_help())
            ph_btn_save = QPushButton("保存当前页面说明")
            ph_btn_save.clicked.connect(_save_page_help)
            ph_layout.addWidget(ph_btn_save)
            _load_page_help()
            layout.addWidget(grp_page_help)
    except Exception:
        pass

    # 版本发布（仅 super_admin 可见）：版本列表，每版本可设强制升级或仅提示下载
    try:
        from auth_local import get_current_user
        _cur = get_current_user()
        _is_admin = _cur and (_cur.get("role") or "").strip() == "super_admin"
        if _is_admin:
            from db import db_manager
            grp_version = QGroupBox("版本发布（仅管理员）")
            grp_version.setStyleSheet("QGroupBox { font-weight: bold; }")
            ver_layout = QVBoxLayout(grp_version)
            try:
                from version import get_local_app_version
                _saved_current = get_local_app_version()
            except Exception:
                _saved_current = getattr(main_window, "app_version", "")
            # 「当前客户端版本（本机）」= 本地保存的当前软件版本，用于与数据库已执行版本比对触发迁库
            _lbl_client_ver = QLabel("当前客户端版本（本机）：%s" % _saved_current)
            ver_layout.addWidget(_lbl_client_ver)
            main_window.settings_current_client_version_label = _lbl_client_ver
            # 当前软件版本：保存到本地文件，不写数据库；本地版本 > 数据库已执行版本则启动时迁库，迁完数据库同步为该版本
            row_current = QWidget()
            row_current_layout = QHBoxLayout(row_current)
            row_current_layout.setContentsMargins(0, 4, 0, 4)
            row_current_layout.addWidget(QLabel("当前软件版本（本地）："))
            edit_current_ver = QLineEdit()
            edit_current_ver.setPlaceholderText("如 1.0.7，保存到本机；比数据库已执行版本高则触发迁库")
            edit_current_ver.setText(_saved_current)
            edit_current_ver.setMinimumWidth(120)
            row_current_layout.addWidget(edit_current_ver)
            def _save_current_version():
                v = (edit_current_ver.text() or "").strip()
                try:
                    from version import set_local_app_version
                    ok = set_local_app_version(v)
                except Exception:
                    ok = False
                if ok:
                    # 立即更新「当前注册用户」里的软件版本号显示
                    data = getattr(main_window, "settings_user_info_data", None)
                    if data:
                        if data[0] == "logged_in":
                            main_window.settings_user_info_data = ("logged_in", v, data[2], data[3], data[4])
                        else:
                            main_window.settings_user_info_data = ("not_logged_in", v, data[2])
                        lbl = getattr(main_window, "settings_user_info_label", None)
                        if lbl:
                            nd = main_window.settings_user_info_data
                            try:
                                import psutil
                                usage = "CPU %d%% 内存 %d%%" % (int(psutil.cpu_percent(interval=None)), int(psutil.virtual_memory().percent))
                            except Exception:
                                usage = "—"
                            if nd[0] == "logged_in":
                                lbl.setText("软件版本号：%s\n用户 ID：%s\n用户名：%s\n当前电脑：%s  系统使用情况：%s" % (v, nd[2], nd[3], nd[4], usage))
                            else:
                                lbl.setText("软件版本号：%s\n未登录（启动时应先登录；若未显示登录框请重启程序）。\n当前电脑：%s  系统使用情况：%s" % (v, nd[2], usage))
                    # 同步更新「当前客户端版本（本机）」显示
                    _lbl_cv = getattr(main_window, "settings_current_client_version_label", None)
                    if _lbl_cv:
                        _lbl_cv.setText("当前客户端版本（本机）：%s" % v)
                    QMessageBox.information(main_window, "保存成功", "当前软件版本已保存到本机：%s。下次启动时若数据库已执行版本低于此值会执行迁库，迁完后数据库同步为该版本。" % v)
                else:
                    QMessageBox.warning(main_window, "保存失败", "写入本地文件失败，请重试。")
            btn_save_current = QPushButton("保存")
            btn_save_current.clicked.connect(_save_current_version)
            row_current_layout.addWidget(btn_save_current)
            row_current_layout.addStretch()
            ver_layout.addWidget(row_current)
            # 只存一条「数据库已执行版本」；软件版本即上方「当前软件版本」。调高软件版本号后各端下次启动会迁库并同步，完成后不再自检
            from db.db_schema_mysql import DB_SCHEMA_VERSION_APPLIED_KEY
            _db_ver_applied = (db_manager.get_system_setting(DB_SCHEMA_VERSION_APPLIED_KEY) or "").strip() or "—"
            row_db_ver = QWidget()
            row_db_ver_layout = QHBoxLayout(row_db_ver)
            row_db_ver_layout.setContentsMargins(0, 4, 0, 4)
            row_db_ver_layout.addWidget(QLabel("本机数据库已执行版本："))
            lbl_db_ver_applied = QLabel(_db_ver_applied)
            lbl_db_ver_applied.setStyleSheet("color: #666;")
            row_db_ver_layout.addWidget(lbl_db_ver_applied)
            row_db_ver_layout.addWidget(QLabel("（与上方本地版本一致则启动不迁库；加表/加字段后调高上方版本并保存到本机，下次启动即触发迁库）"))
            row_db_ver_layout.addStretch()
            ver_layout.addWidget(row_db_ver)
            ver_layout.addWidget(QLabel("下表仅管理各发布版本的升级策略（是否强制升级或仅提示下载），与上面「当前软件版本」命名无关。"))
            tbl_versions = QTableWidget()
            tbl_versions.setColumnCount(5)
            tbl_versions.setHorizontalHeaderLabels(["版本号", "下载地址", "升级策略", "备注", "操作"])
            tbl_versions.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
            ver_layout.addWidget(tbl_versions)

            def _refresh_version_table():
                rows = db_manager.list_app_versions()
                tbl_versions.setRowCount(len(rows))
                for r, row in enumerate(rows):
                    try:
                        raw_id = row.get("id") or row.get("ID")
                        vid = int(raw_id) if raw_id is not None else None
                        if vid is not None and vid <= 0:
                            vid = None
                    except (TypeError, ValueError, KeyError):
                        vid = None
                    tbl_versions.setItem(r, 0, QTableWidgetItem((row.get("version") or "").strip()))
                    tbl_versions.setItem(r, 1, QTableWidgetItem((row.get("download_url") or "").strip()))
                    policy = "强制升级" if row.get("force_upgrade") else "仅提示下载"
                    tbl_versions.setItem(r, 2, QTableWidgetItem(policy))
                    tbl_versions.setItem(r, 3, QTableWidgetItem((row.get("description") or "").strip()))
                    btn_edit = QPushButton("编辑")
                    btn_del = QPushButton("删除")
                    btn_cell = QWidget()
                    btn_cell_layout = QHBoxLayout(btn_cell)
                    btn_cell_layout.setContentsMargins(2, 0, 2, 0)
                    btn_cell_layout.addWidget(btn_edit)
                    btn_cell_layout.addWidget(btn_del)
                    tbl_versions.setCellWidget(r, 4, btn_cell)

                    def _on_edit(rid=vid, rdata=dict(row)):
                        dlg = QDialog(main_window)
                        dlg.setWindowTitle("编辑版本")
                        fl = QFormLayout(dlg)
                        e_ver = QLineEdit()
                        e_ver.setText((rdata.get("version") or "").strip())
                        e_ver.setPlaceholderText("如 1.0.1")
                        e_url = QLineEdit()
                        e_url.setText((rdata.get("download_url") or "").strip())
                        e_url.setPlaceholderText("下载地址")
                        chk_force = QCheckBox("强制升级（不勾选则为仅提示下载）")
                        chk_force.setChecked(bool(rdata.get("force_upgrade")))
                        e_desc = QLineEdit()
                        e_desc.setText((rdata.get("description") or "").strip())
                        e_desc.setPlaceholderText("备注")
                        fl.addRow("版本号：", e_ver)
                        fl.addRow("下载地址：", e_url)
                        fl.addRow("", chk_force)
                        fl.addRow("备注：", e_desc)
                        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
                        bb.accepted.connect(dlg.accept)
                        bb.rejected.connect(dlg.reject)
                        fl.addRow(bb)
                        if dlg.exec() == QDialog.DialogCode.Accepted:
                            if rid is None:
                                QMessageBox.warning(main_window, "失败", "无法获取记录 id，更新失败")
                                return
                            v = (e_ver.text() or "").strip()
                            if not v:
                                QMessageBox.warning(main_window, "提示", "版本号不能为空")
                                return
                            if db_manager.update_app_version(int(rid), v, e_url.text().strip(), 1 if chk_force.isChecked() else 0, e_desc.text().strip()):
                                QMessageBox.information(main_window, "成功", "已更新")
                                _refresh_version_table()
                            else:
                                QMessageBox.warning(main_window, "失败", "更新失败，请重试")

                    def _on_del(rid=vid):
                        if rid is None or int(rid) <= 0:
                            QMessageBox.warning(main_window, "失败", "无法获取有效记录 id，删除失败")
                            return
                        if QMessageBox.question(main_window, "确认", "确定删除该版本记录？", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                            return
                        if db_manager.delete_app_version(int(rid)):
                            _refresh_version_table()
                            QMessageBox.information(main_window, "成功", "已删除该版本记录")
                        else:
                            QMessageBox.warning(main_window, "失败", "删除失败，请重试")

                    btn_edit.clicked.connect(_on_edit)
                    btn_del.clicked.connect(_on_del)
            _refresh_version_table()

            def _on_add_version():
                dlg = QDialog(main_window)
                dlg.setWindowTitle("新增版本")
                fl = QFormLayout(dlg)
                e_ver = QLineEdit()
                e_ver.setPlaceholderText("如 1.0.1")
                e_url = QLineEdit()
                e_url.setPlaceholderText("下载地址")
                chk_force = QCheckBox("强制升级（不勾选则为仅提示下载）")
                e_desc = QLineEdit()
                e_desc.setPlaceholderText("备注")
                fl.addRow("版本号：", e_ver)
                fl.addRow("下载地址：", e_url)
                fl.addRow("", chk_force)
                fl.addRow("备注：", e_desc)
                bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
                bb.accepted.connect(dlg.accept)
                bb.rejected.connect(dlg.reject)
                fl.addRow(bb)
                if dlg.exec() == QDialog.DialogCode.Accepted:
                    v = (e_ver.text() or "").strip()
                    if not v:
                        QMessageBox.warning(main_window, "提示", "版本号不能为空")
                        return
                    if db_manager.add_app_version(v, e_url.text().strip(), 1 if chk_force.isChecked() else 0, e_desc.text().strip()):
                        QMessageBox.information(main_window, "成功", "已添加版本 %s，列表已刷新。" % v)
                        _refresh_version_table()
                    else:
                        QMessageBox.warning(main_window, "失败", "添加失败（可能版本号已存在或数据库异常），请重试")

            btn_add = QPushButton("新增版本")
            btn_add.clicked.connect(_on_add_version)
            ver_layout.addWidget(btn_add)
            layout.addWidget(grp_version)
    except Exception:
        pass

    # 我的设备与店铺（普通用户可见：无设备分配列兜底 + 各设备列显示绑定店铺）
    user_id = _get_current_user_id()
    if user_id is not None:
        try:
            from db import db_manager
            grp_my_devices_shops = QGroupBox("我的设备与店铺")
            grp_my_devices_shops.setStyleSheet("QGroupBox { font-weight: bold; }")
            my_layout = QVBoxLayout(grp_my_devices_shops)
            my_devices = db_manager.list_devices_for_user(user_id)
            shops = db_manager.get_shops_by_user_id(user_id)
            no_device_shops = [s for s in (shops or []) if s.get("device_id") is None]
            by_device = {}
            for d in (my_devices or []):
                did = d.get("id")
                by_device[did] = [s for s in (shops or []) if s.get("device_id") == did]
            col_headers = ["无设备分配"] + [(d.get("device_name") or "").strip() or ("设备%d" % d.get("id", 0)) for d in (my_devices or [])]
            col_lists = [no_device_shops] + [by_device.get(d.get("id"), []) for d in (my_devices or [])]
            n_cols = len(col_headers)
            n_rows = max(len(lst) for lst in col_lists) if col_lists else 0
            if n_cols == 0:
                my_layout.addWidget(QLabel("暂无设备与店铺数据。"))
                main_window.settings_my_devices_shops_table = None
            else:
                tbl = QTableWidget()
                tbl.setColumnCount(n_cols)
                tbl.setHorizontalHeaderLabels(col_headers)
                tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
                tbl.setMaximumHeight(220)
                tbl.setUpdatesEnabled(False)
                try:
                    tbl.setRowCount(n_rows)
                    for r in range(n_rows):
                        for c, lst in enumerate(col_lists):
                            s = lst[r] if r < len(lst) else None
                            if s:
                                nick = (s.get("nickname") or "").strip() or "—"
                                tab_no = shop_no if shop_no is not None else (r + 1)
                                tbl.setItem(r, c, QTableWidgetItem("%s (标签%d)" % (nick, tab_no)))
                            else:
                                tbl.setItem(r, c, QTableWidgetItem(""))
                finally:
                    tbl.setUpdatesEnabled(True)
                my_layout.addWidget(tbl)
                main_window.settings_my_devices_shops_table = tbl
            layout.addWidget(grp_my_devices_shops)
        except Exception:
            pass

    # 1. 多账号管理
    grp_account = QGroupBox("多账号管理")
    grp_account.setStyleSheet("QGroupBox { font-weight: bold; }")
    acc_layout = QVBoxLayout(grp_account)
    acc_layout.addWidget(QLabel("店铺以数据库为主，列表从数据库显示；在线状态来自本机 IM 或各端心跳上报。双击「离线」可获取登录二维码。"))
    acc_row = QHBoxLayout()
    # 店铺列表表
    main_window.settings_shops_table = QTableWidget()
    main_window.settings_shops_table.setColumnCount(10)
    main_window.settings_shops_table.setHorizontalHeaderLabels(["标签", "昵称", "unb", "备注", "默认", "是否在线", "所在设备", "用户归属", "已转聊", "操作"])
    main_window.settings_shops_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    main_window.settings_shops_table.setMaximumHeight(280)
    acc_row.addWidget(main_window.settings_shops_table)
    # 右侧：登录二维码展示区
    qr_frame = QFrame()
    qr_frame.setFrameShape(QFrame.Shape.StyledPanel)
    qr_frame.setStyleSheet("QFrame { background: #f5f5f5; border-radius: 8px; border: 1px solid #ddd; }")
    qr_frame.setFixedWidth(220)
    qr_frame.setMinimumHeight(200)
    qr_inner = QVBoxLayout(qr_frame)
    qr_inner.addWidget(QLabel("显示登录二维码"))
    main_window.settings_qr_label = QLabel("双击左侧「离线」获取")
    main_window.settings_qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    main_window.settings_qr_label.setStyleSheet("color: #666; font-size: 12px;")
    main_window.settings_qr_label.setMinimumSize(200, 200)
    main_window.settings_qr_label.setScaledContents(False)
    main_window.settings_qr_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
    qr_inner.addWidget(main_window.settings_qr_label, 1)
    acc_row.addWidget(qr_frame)
    acc_layout.addLayout(acc_row)

    def _on_offline_cell_double_clicked(row, col):
        table = getattr(main_window, "settings_shops_table", None)
        if not table:
            return
        if col == 7:
            from auth_local import get_current_user
            cur = get_current_user()
            if not cur or (cur.get("role") or "").strip() != "super_admin":
                QMessageBox.warning(main_window, "提示", "仅超级管理员可调整店铺归属。")
                return
            item0 = table.item(row, 0)
            shop_id = item0.data(Qt.ItemDataRole.UserRole) if item0 else None
            if shop_id is None:
                QMessageBox.warning(main_window, "提示", "该行无店铺 ID（或来自未入库的标签），无法调整归属。")
                return
            from db import db_manager
            sub = QDialog(main_window)
            sub.setWindowTitle("调整归属用户")
            sub.setMinimumWidth(320)
            sub_ly = QVBoxLayout(sub)
            sub_ly.addWidget(QLabel("选择新的归属用户："))
            combo = QComboBox()
            for u in db_manager.get_all_users():
                combo.addItem("%s (%s)" % (u.get("username", ""), _role_display(u.get("role"))), u.get("id"))
            sub_ly.addWidget(combo)
            bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            bb.accepted.connect(sub.accept)
            bb.rejected.connect(sub.reject)
            sub_ly.addWidget(bb)
            if sub.exec() == QDialog.DialogCode.Accepted and combo.currentData() is not None:
                if db_manager.set_shop_owner(shop_id, combo.currentData()):
                    QMessageBox.information(main_window, "成功", "归属已更新。")
                    _invalidate_settings_shops_cache(main_window)
                    _refresh_shops_table(main_window)
                    _refresh_my_devices_shops_table(main_window)
                else:
                    QMessageBox.warning(main_window, "失败", "更新归属失败。")
            return
        if col != 5:
            return
        qr_label = getattr(main_window, "settings_qr_label", None)
        if not qr_label:
            return
        item = table.item(row, 5)
        if not item or (item.text() or "").strip() != "离线":
            return
        im_idx = item.data(Qt.ItemDataRole.UserRole)
        if im_idx is None:
            _qr_log("双击离线但该行无 im_idx row=%s", row)
            qr_label.setText("该账号无对应标签页")
            return
        _fetch_and_show_login_qr(main_window, im_idx, qr_label)

    def _on_relay_cell_clicked(row, col):
        if col != 8:
            return
        table = getattr(main_window, "settings_shops_table", None)
        if not table:
            return
        item = table.item(row, 8)
        if not item:
            return
        t = (item.text() or "").strip()
        item.setText("未转聊" if t == "已转聊" else "已转聊")

    main_window.settings_shops_table.cellDoubleClicked.connect(_on_offline_cell_double_clicked)
    main_window.settings_shops_table.cellClicked.connect(_on_relay_cell_clicked)
    main_window._refresh_settings_shops = lambda: _refresh_shops_table(main_window)
    if getattr(main_window, "settings_shops_table_result", None):
        main_window.settings_shops_table_result.connect(lambda d: _apply_shops_table_result(main_window, d))
    _refresh_shops_table(main_window)
    layout.addWidget(grp_account)

    # 2. 鉴权
    grp_auth = QGroupBox("鉴权与 API")
    grp_auth.setStyleSheet("QGroupBox { font-weight: bold; }")
    auth_layout = QVBoxLayout(grp_auth)
    auth_layout.addWidget(QLabel("后续接入：OAuth、API Key、Webhook 校验等。（占位）"))
    layout.addWidget(grp_auth)

    # 3. 系统用户信息维护
    grp_user = QGroupBox("系统用户信息维护")
    grp_user.setStyleSheet("QGroupBox { font-weight: bold; }")
    user_layout = QVBoxLayout(grp_user)
    user_layout.addWidget(QLabel("查看与修正当前闲鱼用户信息：昵称、头像、店铺 ID 等。（逻辑后续接入）"))
    layout.addWidget(grp_user)

    # 4. 全局综合设置
    grp_global = QGroupBox("全局综合设置")
    grp_global.setStyleSheet("QGroupBox { font-weight: bold; }")
    global_layout = QVBoxLayout(grp_global)
    global_layout.addWidget(QLabel("主题、语言、日志级别、请求超时等。（逻辑后续接入）"))
    # 转聊总开关：关闭后不执行任何转聊逻辑，不再按商品判断是否转聊
    try:
        from db import db_manager
        _relay_global_key = "relay_global_enabled"
        row_relay = QHBoxLayout()
        chk_relay_global = QCheckBox("转聊总开关")
        chk_relay_global.setToolTip("关闭后，所有转聊逻辑不执行，不再按商品判断是否开启转聊。")
        try:
            raw = (db_manager.get_system_setting(_relay_global_key) or "").strip().lower()
            chk_relay_global.setChecked(raw in ("1", "true"))
        except Exception:
            chk_relay_global.setChecked(False)
        def _on_relay_global_toggled(checked):
            try:
                db = getattr(main_window, "get_current_db", None) and main_window.get_current_db() or db_manager
                db.set_system_setting(_relay_global_key, "1" if checked else "0", "转聊总开关：1=开启 0=关闭")
            except Exception as e:
                if main_window and getattr(main_window, "_log", None):
                    main_window._log("保存转聊总开关失败: %s" % (e,))
        chk_relay_global.toggled.connect(_on_relay_global_toggled)
        row_relay.addWidget(chk_relay_global)
        row_relay.addWidget(QLabel("关闭后不执行转聊逻辑，从根本上关闭转聊"))
        row_relay.addStretch()
        global_layout.addLayout(row_relay)
    except Exception:
        pass
    # 计数统计矫正：用真实 COUNT 重算全部/待发/失败/已发缓存，数字异常时点击还原
    try:
        from db import db_manager
        row_counts = QHBoxLayout()
        row_counts.addWidget(QLabel("计数缓存矫正：若商品管理页「全部/待发/已发/失败」数字异常，可点击下方按钮用真实统计重算并更新。"))
        row_counts.addStretch()
        global_layout.addLayout(row_counts)
        btn_recalc_counts = QPushButton("矫正计数")
        btn_recalc_counts.setToolTip("用真实 COUNT 重算全部/待发/失败/已发按钮数字，若数字异常时可点此还原")
        def _on_recalc_counts():
            try:
                db = getattr(main_window, "get_current_db", None) and main_window.get_current_db() or db_manager
                if getattr(db, "recalculate_count_stats", None):
                    db.recalculate_count_stats()
                    QMessageBox.information(main_window, "完成", "计数已矫正。请切换到商品管理页查看更新后的数字。")
                else:
                    QMessageBox.warning(main_window, "提示", "当前环境无矫正接口（recalculate_count_stats）。")
            except Exception as e:
                QMessageBox.warning(main_window, "矫正失败", "矫正计数失败：%s" % (e,))
        btn_recalc_counts.clicked.connect(_on_recalc_counts)
        global_layout.addWidget(btn_recalc_counts)
    except Exception:
        pass
    layout.addWidget(grp_global)

    # 5. 用户管理（仅超管可见）
    try:
        from auth_local import get_current_user
        cur = get_current_user()
        if cur and (cur.get("role") or "").strip() == "super_admin":
            grp_users = QGroupBox("用户管理")
            grp_users.setStyleSheet("QGroupBox { font-weight: bold; }")
            usr_layout = QVBoxLayout(grp_users)
            usr_layout.addWidget(QLabel("查看全部注册用户、角色与上下级关系；可创建代理商或注册用户。"))
            btn_users = QPushButton("打开用户管理")
            btn_users.clicked.connect(lambda: _show_user_management_dialog(main_window))
            usr_layout.addWidget(btn_users)
            layout.addWidget(grp_users)
            grp_devices = QGroupBox("设备管理")
            grp_devices.setStyleSheet("QGroupBox { font-weight: bold; }")
            dev_layout = QVBoxLayout(grp_devices)
            dev_layout.addWidget(QLabel("程序启动时本机设备会上报；将设备分配给用户后，该用户登录可见「我的电脑」并可选电脑登录店铺。"))
            btn_devices = QPushButton("打开设备管理")
            btn_devices.clicked.connect(lambda: _show_device_management_dialog(main_window))
            dev_layout.addWidget(btn_devices)
            layout.addWidget(grp_devices)
    except Exception:
        pass

    layout.addStretch()
    scroll.setWidget(content)
    return scroll
