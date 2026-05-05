"""订单 Tab — 全店订单批量(qn_orders),不依赖 UIA。
- Cookie 文件路径(per-shop,持久化到 config.json)
- 状态过滤 ComboBox
- 列表卡片:order_id / 状态徽章 / 买家(脱敏) / 商品 / 价 / 时间
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

# 让 qn_orders / qn_mtop 能 import
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from .. import config as cfg
from .. import theme as T
from ..widgets import Avatar, Badge


STATUS_LABELS = [
    ("all",                "全部(近3月)"),
    ("wait_pay",           "待付款"),
    ("confirmation",       "确认中"),
    ("wait_ship",          "待发货 ⭐"),
    ("ship_will_timeout",  "即将超时"),
    ("ship_timeout",       "已超时"),
]


class _LoadWorker(QThread):
    finished_ok = Signal(list)        # list[order_dict]
    finished_err = Signal(str)

    def __init__(self, cookie_text: str, cookie_file: str,
                  status: str, page_num: int):
        super().__init__()
        self.cookie_text = cookie_text
        self.cookie_file = cookie_file
        self.status = status
        self.page_num = page_num

    def run(self):
        try:
            from qn_orders import OrdersClient
            cookies = None
            # 优先 1:粘的 cookie 文本
            if self.cookie_text:
                from qn_mtop import parse_cookies_from_http_text
                cookies = parse_cookies_from_http_text(self.cookie_text)
            # 优先 2:cookie 文件
            if not cookies and self.cookie_file:
                from qn_mtop import load_cookies_from_file
                cookies = load_cookies_from_file(self.cookie_file)
            if not cookies:
                self.finished_err.emit("没设 cookie。点 [📋 粘 Cookie] 30秒搞定")
                return
            client = OrdersClient(cookies)
            orders = client.recent_orders(status=self.status, page_num=self.page_num)
            self.finished_ok.emit(orders)
        except Exception as e:
            self.finished_err.emit(f"{type(e).__name__}: {e}")


class _OrderCard(QFrame):
    def __init__(self, o: dict[str, Any], parent=None):
        super().__init__(parent)
        self.setStyleSheet(f"""
            QFrame#OrderCard {{
                background: {T.CARD};
                border-radius: 8px;
                border: 1px solid transparent;
            }}
            QFrame#OrderCard:hover {{ border-color: {T.PRIMARY}; }}
        """)
        self.setObjectName("OrderCard")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(4)

        # 顶行:订单号 + 状态徽章 + 价
        top = QHBoxLayout()
        oid = QLabel(f"#{o.get('order_id', '?')}")
        oid.setStyleSheet(f"color: {T.TEXT_DIM}; font-family: 'Consolas'; font-size: 11px;")
        top.addWidget(oid)
        top.addStretch(1)
        st = Badge(o.get("status_text") or "—")
        stt = (o.get("status_type") or "").lower()
        if "wait" in stt or "等待" in (o.get("status_text") or ""):
            st.set_kind("warn")
        elif "success" in stt or "成功" in (o.get("status_text") or ""):
            st.set_kind("success")
        else:
            st.set_kind("info")
        top.addWidget(st)
        fee = o.get("actual_fee")
        if fee:
            price = QLabel(f"¥ {fee}")
            price.setStyleSheet(f"color: {T.PRIMARY}; font-weight: 600;")
            top.addWidget(price)
        lay.addLayout(top)

        # 第二行:买家 + 时间
        sec = QHBoxLayout()
        buyer = (o.get("buyer_nick") or "?")
        bn = QLabel(f"👤 {buyer}")
        bn.setStyleSheet(f"color: {T.TEXT}; font-size: 12px;")
        sec.addWidget(bn)
        sec.addStretch(1)
        ct = o.get("created_at")
        if ct:
            tlbl = QLabel(str(ct))
            tlbl.setStyleSheet(f"color: {T.TEXT_MUTED}; font-size: 11px;")
            sec.addWidget(tlbl)
        lay.addLayout(sec)

        # 子订单
        for s in o.get("sub_orders", []):
            line = QLabel()
            title = (s.get("title") or "").strip()
            if len(title) > 30:
                title = title[:29] + "…"
            sku = "/".join(s.get("sku_text") or [])
            qty = s.get("quantity") or ""
            txt = f"  · {title}"
            if sku: txt += f"  [{sku}]"
            if qty: txt += f"  ×{qty}"
            line.setText(txt)
            line.setStyleSheet(f"color: {T.TEXT_DIM}; font-size: 11px;")
            line.setWordWrap(True)
            lay.addWidget(line)


class OrdersTab(QWidget):
    def __init__(self, shop: str, parent=None):
        super().__init__(parent)
        self.shop = shop
        self._worker: _LoadWorker | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---- toolbar ----
        bar = QFrame()
        bar.setStyleSheet(f"background: {T.PANEL};")
        bl = QVBoxLayout(bar)
        bl.setContentsMargins(10, 8, 10, 8)
        bl.setSpacing(6)

        # row1:status + load
        row1 = QHBoxLayout()
        self.status_combo = QComboBox()
        for code, label in STATUS_LABELS:
            self.status_combo.addItem(label, code)
        self.status_combo.setCurrentIndex(3)  # 默认 wait_ship
        row1.addWidget(self.status_combo, 1)
        self.load_btn = QPushButton("拉单")
        self.load_btn.setProperty("primary", True)
        self.load_btn.setCursor(Qt.PointingHandCursor)
        self.load_btn.clicked.connect(self._load)
        row1.addWidget(self.load_btn)
        bl.addLayout(row1)

        # row2:cookie file
        row2 = QHBoxLayout()
        self.cookie_lbl = QLabel("(未设 cookie)")
        self.cookie_lbl.setStyleSheet(f"color: {T.TEXT_MUTED}; font-size: 11px;")
        row2.addWidget(self.cookie_lbl, 1)
        paste_btn = QPushButton("📋 粘 Cookie")
        paste_btn.setProperty("secondary", True)
        paste_btn.setFixedHeight(24)
        paste_btn.setCursor(Qt.PointingHandCursor)
        paste_btn.setToolTip("从浏览器 F12 复制 Cookie header 粘上 (推荐,30秒搞定)")
        paste_btn.clicked.connect(self._paste_cookie)
        row2.addWidget(paste_btn)
        pick_btn = QPushButton("📂")
        pick_btn.setFixedSize(28, 24)
        pick_btn.setCursor(Qt.PointingHandCursor)
        pick_btn.setToolTip("选 cookie 文件 (SAZ extract / cURL 文本)")
        pick_btn.clicked.connect(self._pick_cookie)
        row2.addWidget(pick_btn)
        bl.addLayout(row2)

        # row3:status hint
        self.hint_lbl = QLabel("")
        self.hint_lbl.setStyleSheet(f"color: {T.TEXT_MUTED}; font-size: 11px;")
        bl.addWidget(self.hint_lbl)
        outer.addWidget(bar)

        # ---- list scroll ----
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet(f"background: {T.BG};")
        self.list_host = QWidget()
        self.list_host.setStyleSheet(f"background: {T.BG};")
        self.list_lay = QVBoxLayout(self.list_host)
        self.list_lay.setContentsMargins(8, 8, 8, 8)
        self.list_lay.setSpacing(6)
        self.empty_hint = QLabel("点 [拉单] 加载订单 (需先设 cookie)")
        self.empty_hint.setAlignment(Qt.AlignCenter)
        self.empty_hint.setStyleSheet(f"color: {T.TEXT_MUTED}; padding: 40px 0;")
        self.list_lay.addWidget(self.empty_hint)
        self.list_lay.addStretch(1)
        self.scroll.setWidget(self.list_host)
        outer.addWidget(self.scroll, 1)

        self._load_cookie_path_from_config()

    # ============== shop & cookie ==============

    def set_shop(self, shop: str):
        if shop != self.shop:
            self.shop = shop
            self._load_cookie_path_from_config()

    def _load_cookie_path_from_config(self):
        sc = cfg.shop_config(self.shop)
        # 优先 1: 粘的 cookie 文本(最快路径,推荐)
        text = sc.get("cookie_text")
        if text:
            try:
                from qn_mtop import parse_cookies_from_http_text
                ck = parse_cookies_from_http_text(text)
                token = ck.get("_tb_token_", "")
                self.cookie_lbl.setText(f"📋 粘贴 ({len(ck)} 条)")
                self.cookie_lbl.setStyleSheet(f"color: {T.SUCCESS}; font-size: 11px;")
                self.cookie_lbl.setToolTip(f"_tb_token_={token[:20]}... unb={ck.get('unb','?')}")
                return
            except Exception:
                pass
        # 优先 2: cookie 文件
        path = sc.get("cookie_file")
        if path and Path(path).exists():
            self.cookie_lbl.setText(f"🍪 {Path(path).name}")
            self.cookie_lbl.setStyleSheet(f"color: {T.SUCCESS}; font-size: 11px;")
            self.cookie_lbl.setToolTip(path)
            return
        # 都没设
        self.cookie_lbl.setText("(未设 cookie)")
        self.cookie_lbl.setStyleSheet(f"color: {T.TEXT_MUTED}; font-size: 11px;")
        self.cookie_lbl.setToolTip("点 [📋 粘 Cookie] 30 秒搞定")

    def _pick_cookie(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 cookie 文件 (SAZ extracted / cURL 文本)",
            "", "Text/Cookie (*.txt *.curl *.har);;All (*.*)",
        )
        if not path:
            return
        cfg.update_shop(self.shop, {"cookie_file": path})
        self._load_cookie_path_from_config()

    def _paste_cookie(self):
        """粘 cookie header 文本(从浏览器 F12 → Network → Cookie header 复制)。
           会解析后存到 shop config 的 cookie_text 字段。"""
        from PySide6.QtWidgets import QDialog, QPlainTextEdit, QDialogButtonBox, QVBoxLayout
        dlg = QDialog(self)
        dlg.setWindowTitle(f"粘 Cookie — {self.shop}")
        dlg.resize(680, 360)
        v = QVBoxLayout(dlg)
        hint = QLabel(
            "<b>怎么拿:</b><br>"
            "1. 浏览器登录 <code>qn.taobao.com</code> 后端<br>"
            "2. F12 打开 DevTools → Network tab<br>"
            "3. 刷新页面,任意请求 → Headers → 复制 <b>Cookie:</b> 那一整行<br>"
            "4. 粘到下面框里<br><br>"
            "<i>支持格式:</i> <code>name1=val1; name2=val2</code> 或 cURL 命令"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {T.TEXT_DIM}; font-size: 12px;")
        v.addWidget(hint)
        edit = QPlainTextEdit()
        edit.setPlaceholderText("粘 cookie 文本,例如:\n_tb_token_=xxx; cookie2=yyy; unb=12345; ...")
        # 自动从剪贴板预填(若剪贴板有 'cookie' 字样)
        from PySide6.QtGui import QGuiApplication
        clip = QGuiApplication.clipboard().text()
        if clip and ("=" in clip and ";" in clip and len(clip) > 50):
            edit.setPlainText(clip)
        v.addWidget(edit, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        v.addWidget(bb)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        text = edit.toPlainText().strip()
        if not text:
            return
        # 解析 + 验证
        try:
            from qn_mtop import parse_cookies_from_http_text
            cookies = parse_cookies_from_http_text(text)
        except Exception as e:
            QMessageBox.critical(self, "解析失败", str(e))
            return
        # 检查关键字段
        crit = [k for k in ("_tb_token_", "cookie2", "unb") if not cookies.get(k)]
        if crit:
            ok = QMessageBox.question(
                self, "缺关键字段",
                f"缺这些字段: {', '.join(crit)}\n\n继续保存?(可能拉不到订单)",
                QMessageBox.Yes | QMessageBox.No,
            )
            if ok != QMessageBox.Yes:
                return
        # 存到 shop config(先存 + 刷 UI,弹窗失败也不影响)
        cfg.update_shop(self.shop, {"cookie_text": text})
        self._load_cookie_path_from_config()
        try:
            QMessageBox.information(self, "✓ 保存成功",
                                      f"解析到 {len(cookies)} 条 cookies\n"
                                      f"_tb_token_ = {cookies.get('_tb_token_','')[:30]}...")
        except Exception:
            pass

    # ============== load ==============

    def _load(self):
        if self._worker and self._worker.isRunning():
            return
        sc = cfg.shop_config(self.shop)
        cookie_text = sc.get("cookie_text") or ""
        cookie_file = sc.get("cookie_file") or ""
        if not cookie_text and not cookie_file:
            self.hint_lbl.setText("⚠ 未设 cookie,点 [📋 粘 Cookie]")
            self.hint_lbl.setStyleSheet(f"color: {T.WARN}; font-size: 11px;")
            return
        self.hint_lbl.setText("加载中…")
        self.hint_lbl.setStyleSheet(f"color: {T.INFO}; font-size: 11px;")
        self.load_btn.setEnabled(False)
        status = self.status_combo.currentData()
        self._worker = _LoadWorker(cookie_text, cookie_file, status, page_num=1)
        self._worker.finished_ok.connect(self._on_loaded)
        self._worker.finished_err.connect(self._on_err)
        self._worker.start()

    def _on_loaded(self, orders: list[dict]):
        self.load_btn.setEnabled(True)
        # 清旧
        while self.list_lay.count() > 0:
            it = self.list_lay.takeAt(0)
            w = it.widget()
            if w: w.deleteLater()
        if not orders:
            empty = QLabel("(此状态无订单)")
            empty.setAlignment(Qt.AlignCenter)
            empty.setStyleSheet(f"color: {T.TEXT_MUTED}; padding: 40px 0;")
            self.list_lay.addWidget(empty)
            self.list_lay.addStretch(1)
            self.hint_lbl.setText(f"✅ 0 单")
            self.hint_lbl.setStyleSheet(f"color: {T.SUCCESS}; font-size: 11px;")
            return
        for o in orders:
            self.list_lay.addWidget(_OrderCard(o))
        self.list_lay.addStretch(1)
        self.hint_lbl.setText(f"✅ {len(orders)} 单")
        self.hint_lbl.setStyleSheet(f"color: {T.SUCCESS}; font-size: 11px;")

    def _on_err(self, msg: str):
        self.load_btn.setEnabled(True)
        self.hint_lbl.setText(f"❌ {msg}")
        self.hint_lbl.setStyleSheet(f"color: {T.ERROR}; font-size: 11px;")
