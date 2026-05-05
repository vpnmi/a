"""出售中商品 Tab — 列本店 on_sale 商品,支持搜索 / 分页 / 推 KB。"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from .. import config as cfg
from .. import theme as T


class _LoadProductsWorker(QThread):
    done = Signal(dict)   # {ok, total, products, error?}

    def __init__(self, cookie_text: str, *, page: int, size: int, keyword: str = "",
                 tab: str = "on_sale"):
        super().__init__()
        self.cookie_text = cookie_text
        self.page = page
        self.size = size
        self.keyword = keyword
        self.tab = tab

    def run(self):
        try:
            from qn_taobao_products import list_on_sale
            r = list_on_sale(self.cookie_text, page=self.page, page_size=self.size,
                              keyword=self.keyword, tab=self.tab)
            self.done.emit(r)
        except Exception as e:
            self.done.emit({"ok": False, "error": f"{type(e).__name__}: {e}",
                              "products": [], "total": 0})


class _SyncProductsWorker(QThread):
    """拉所有商品 + 按分类同步到 FastGPT KB(走 qn_kb_product_sync.sync_products)。"""
    done = Signal(dict)

    def __init__(self, cookie_text: str):
        super().__init__()
        self.cookie_text = cookie_text

    def run(self):
        try:
            import os
            os.environ.setdefault("FASTGPT_BASE", "https://kf.tejiaapi.com")
            from qn_kb_product_sync import sync_products
            r = sync_products(self.cookie_text)
            self.done.emit(r)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.done.emit({"error": f"{type(e).__name__}: {e}"})


class ProductsTab(QWidget):
    def __init__(self, shop: str, parent=None):
        super().__init__(parent)
        self.shop = shop
        self._worker: QThread | None = None
        self._page = 1
        self._page_size = 20

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---- header ----
        head = QFrame()
        head.setStyleSheet(f"background: {T.PANEL};")
        hl = QHBoxLayout(head)
        hl.setContentsMargins(10, 8, 10, 8)
        title = QLabel("📦 出售中商品")
        f = title.font(); f.setBold(True); f.setPointSize(11); title.setFont(f)
        hl.addWidget(title)
        self.count_lbl = QLabel("共 0 件")
        self.count_lbl.setStyleSheet(f"color: {T.TEXT_MUTED}; font-size: 11px;")
        hl.addWidget(self.count_lbl)
        hl.addStretch(1)
        self.refresh_btn = QPushButton("↻ 刷新")
        self.refresh_btn.setCursor(Qt.PointingHandCursor)
        self.refresh_btn.clicked.connect(self._reload)
        hl.addWidget(self.refresh_btn)
        outer.addWidget(head)

        # ---- search bar ----
        sb = QFrame()
        sb.setStyleSheet(f"background: {T.PANEL}; border-bottom: 1px solid {T.BORDER};")
        sl = QHBoxLayout(sb)
        sl.setContentsMargins(10, 4, 10, 8)
        sl.setSpacing(6)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("商品名 / ID 关键词搜索…")
        self.search_edit.returnPressed.connect(self._on_search)
        sl.addWidget(self.search_edit, 1)
        search_btn = QPushButton("🔍")
        search_btn.setFixedSize(32, 28)
        search_btn.clicked.connect(self._on_search)
        sl.addWidget(search_btn)
        outer.addWidget(sb)

        # ---- list ----
        self.list_w = QListWidget()
        self.list_w.setStyleSheet(f"""
            QListWidget {{ background: {T.BG}; border: none; }}
            QListWidget::item {{ padding: 8px 12px; border-bottom: 1px solid {T.BORDER}; }}
            QListWidget::item:selected {{ background: {T.CARD_HOVER}; color: {T.TEXT}; }}
        """)
        self.list_w.itemDoubleClicked.connect(self._on_dbl)
        outer.addWidget(self.list_w, 1)

        # ---- footer (paging + actions) ----
        ft = QFrame()
        ft.setStyleSheet(f"background: {T.PANEL}; border-top: 1px solid {T.BORDER};")
        fl = QHBoxLayout(ft)
        fl.setContentsMargins(10, 6, 10, 6)
        fl.setSpacing(6)
        self.prev_btn = QPushButton("‹ 上页")
        self.prev_btn.setCursor(Qt.PointingHandCursor)
        self.prev_btn.clicked.connect(self._prev)
        fl.addWidget(self.prev_btn)
        self.page_lbl = QLabel("第 1 页")
        fl.addWidget(self.page_lbl)
        self.next_btn = QPushButton("下页 ›")
        self.next_btn.setCursor(Qt.PointingHandCursor)
        self.next_btn.clicked.connect(self._next)
        fl.addWidget(self.next_btn)
        fl.addStretch(1)
        self.copy_id_btn = QPushButton("📋 复制 ID")
        self.copy_id_btn.setCursor(Qt.PointingHandCursor)
        self.copy_id_btn.setToolTip("复制选中商品的 item_id")
        self.copy_id_btn.clicked.connect(self._copy_id)
        fl.addWidget(self.copy_id_btn)
        self.push_kb_btn = QPushButton("📚 推 KB")
        self.push_kb_btn.setCursor(Qt.PointingHandCursor)
        self.push_kb_btn.setToolTip("把当前页商品推到 FastGPT 知识库 (人工标准答案库)")
        self.push_kb_btn.clicked.connect(self._push_kb)
        fl.addWidget(self.push_kb_btn)
        outer.addWidget(ft)

        # 初始 hint
        self._set_status("点 [↻ 刷新] 加载本店商品(需先在 [📦 订单] tab 粘 Cookie)")

    # ---------------- public ----------------
    def set_shop(self, shop: str):
        self.shop = shop
        self.list_w.clear()
        self._page = 1
        self.page_lbl.setText("第 1 页")
        self.count_lbl.setText("共 0 件")
        self._set_status(f"切到 {shop} — 点 [↻ 刷新]")

    # ---------------- internal ----------------

    def _set_status(self, text: str):
        self.list_w.clear()
        it = QListWidgetItem(text)
        it.setFlags(Qt.NoItemFlags)
        it.setForeground(Qt.gray)
        self.list_w.addItem(it)

    def _get_cookie(self) -> str:
        return cfg.shop_config(self.shop).get("cookie_text", "") or ""

    def _reload(self):
        cookie = self._get_cookie()
        if not cookie:
            QMessageBox.warning(self, "缺 cookie",
                "本店还没设 cookie。\n请到 [📦 订单] tab,点 [📋 粘 Cookie] 设置一次。")
            return
        if self._worker and self._worker.isRunning():
            return
        self.refresh_btn.setText("⏳…")
        self.refresh_btn.setEnabled(False)
        self._set_status("加载中…")
        self._worker = _LoadProductsWorker(
            cookie, page=self._page, size=self._page_size,
            keyword=self.search_edit.text().strip(), tab="on_sale",
        )
        self._worker.done.connect(self._on_loaded)
        self._worker.start()

    def _on_loaded(self, r: dict):
        self.refresh_btn.setText("↻ 刷新")
        self.refresh_btn.setEnabled(True)
        if not r.get("ok"):
            raw = r.get("raw") or {}
            ret_msgs = raw.get("ret") or []
            err = (r.get("error")
                   or " | ".join(str(x) for x in ret_msgs)
                   or "响应无 SUCCESS")
            # 把 raw 也 dump 一份到 stderr,方便 Cursor 终端看
            try:
                import json as _j, sys as _s
                print(f"[products] mtop raw resp:\n{_j.dumps(raw, ensure_ascii=False)[:2000]}",
                       file=_s.stderr)
            except Exception:
                pass
            self._set_status(f"❌ 加载失败: {err[:300]}")
            return
        products = r.get("products") or []
        self.count_lbl.setText(f"共 {r.get('total', len(products))} 件")
        self.list_w.clear()
        if not products:
            self._set_status("(本页无商品)")
            return
        for p in products:
            iid = p.get("item_id") or "?"
            title = p.get("title") or "(无标题)"
            price = p.get("price") or "-"
            stock = p.get("stock") or "-"
            text = f"[{iid}] {title}\n    ¥{price}  库存 {stock}"
            it = QListWidgetItem(text)
            it.setData(Qt.UserRole, p)
            self.list_w.addItem(it)

    def _on_search(self):
        self._page = 1
        self.page_lbl.setText("第 1 页")
        self._reload()

    def _prev(self):
        if self._page > 1:
            self._page -= 1
            self.page_lbl.setText(f"第 {self._page} 页")
            self._reload()

    def _next(self):
        self._page += 1
        self.page_lbl.setText(f"第 {self._page} 页")
        self._reload()

    def _on_dbl(self, it: QListWidgetItem):
        p = it.data(Qt.UserRole) or {}
        url = p.get("url") or f"https://item.taobao.com/item.htm?id={p.get('item_id','')}"
        if url:
            import webbrowser
            webbrowser.open(url)

    def _copy_id(self):
        it = self.list_w.currentItem()
        if not it:
            return
        p = it.data(Qt.UserRole) or {}
        iid = p.get("item_id")
        if not iid:
            return
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.clipboard().setText(iid)
        self.copy_id_btn.setText("✅")
        from PySide6.QtCore import QTimer
        QTimer.singleShot(1000, lambda: self.copy_id_btn.setText("📋 复制 ID"))

    def _push_kb(self):
        """把本店所有出售中商品全量同步到 FastGPT KB,按分类自动归到对应 folder。

        逻辑详见 tools/qn_kb_product_sync.py,分类规则在 qn_kb_product_categories.json。
        - 拉所有页的商品(不只是当前页)
        - 删除旧 [auto] 前缀文件,重建当前商品列表
        - 你手写的 [user] / 普通文件**不动**
        """
        cookie = self._get_cookie()
        if not cookie:
            QMessageBox.warning(self, "缺 cookie",
                "本店没设 cookie。请到 [📦 订单] tab 粘 Cookie 一次。")
            return
        ok = QMessageBox.question(
            self, "同步商品到 KB",
            "拉本店所有出售中商品 → 按分类规则推到 FastGPT KB。\n\n"
            "• 每商品 = 1 个 [auto] 前缀文件\n"
            "• 同步前先删旧 [auto] 文件(不动你手写的)\n"
            "• 分类规则在 tools/qn_kb_product_categories.json,改这个 JSON 调整\n\n"
            "继续?",
            QMessageBox.Yes | QMessageBox.No,
        )
        if ok != QMessageBox.Yes:
            return
        # 用线程跑,不卡 UI
        self.push_kb_btn.setEnabled(False)
        self.push_kb_btn.setText("⏳ 同步中…")
        self._sync_thread = _SyncProductsWorker(cookie)
        self._sync_thread.done.connect(self._on_sync_done)
        self._sync_thread.start()

    def _on_sync_done(self, result: dict):
        self.push_kb_btn.setEnabled(True)
        self.push_kb_btn.setText("📚 推 KB")
        if "error" in result:
            QMessageBox.critical(self, "同步失败", result["error"])
            return
        by = result.get("by_folder") or {}
        msg = (f"✓ 同步完成\n\n"
               f"拉到商品: {result.get('fetched', 0)}\n"
               f"删旧 [auto]: {result.get('deleted_old', 0)}\n"
               f"新建 [auto]: {result.get('created_new', 0)}\n"
               f"保留自定义问答: {result.get('custom_preserved', 0)} 条\n\n"
               f"按分类:\n"
               + "\n".join(f"  📁 {k}: {v} 件" for k, v in by.items()))
        errs = result.get("errors") or []
        if errs:
            msg += f"\n\n⚠️ {len(errs)} 个错误(看终端)"
            for e in errs[:5]:
                print(f"[sync error] {e}")
        QMessageBox.information(self, "同步结果", msg)
