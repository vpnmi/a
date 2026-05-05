"""待回复 Tab — list + detail 用 QStackedWidget 切换。
detail 页:back + buyer chip + chat preview + action bar + reply input。
出站 / 邀请下单都在这里调。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QEvent, QThread, Signal
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QMessageBox,
    QPlainTextEdit, QPushButton, QScrollArea, QStackedWidget, QTextEdit,
    QVBoxLayout, QWidget,
)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from .. import theme as T
from ..widgets import Avatar, Badge, BuyerCard, HSep, IconButton


# ---------------- background workers ----------------

class _SendTextWorker(QThread):
    done = Signal(bool, str)  # ok, err_msg

    def __init__(self, buyer: str, text: str):
        super().__init__()
        self.buyer, self.text = buyer, text

    def run(self):
        try:
            from qn_outbound_uia import send_text
            ok = send_text(self.buyer, self.text)
            self.done.emit(bool(ok), "" if ok else "send_text 返回 False")
        except Exception as e:
            self.done.emit(False, f"{type(e).__name__}: {e}")


class _SendMediaWorker(QThread):
    done = Signal(bool, str)

    def __init__(self, buyer: str, kind: str, path_or_url: str):
        super().__init__()
        self.buyer, self.kind, self.payload = buyer, kind, path_or_url

    def run(self):
        try:
            if self.kind == "image":
                from qn_outbound_uia import send_image as fn
            elif self.kind == "file":
                from qn_outbound_uia import send_file as fn
            elif self.kind == "url":
                from qn_outbound_uia import send_url as fn
            else:
                self.done.emit(False, f"unknown kind {self.kind}")
                return
            ok = fn(self.buyer, self.payload)
            self.done.emit(bool(ok), "" if ok else f"send_{self.kind} 返回 False")
        except Exception as e:
            self.done.emit(False, f"{type(e).__name__}: {e}")


class _InviteOrderWorker(QThread):
    done = Signal(bool, str, dict)

    def __init__(self, buyer: str, item_id: int, sku_kw: str, remark: str):
        super().__init__()
        self.buyer = buyer
        self.item_id = item_id
        self.sku_kw = sku_kw
        self.remark = remark

    def run(self):
        try:
            from qn_mtop import invite_order_smart
            r = invite_order_smart(
                buyer=self.buyer, item_id=self.item_id,
                sku_keyword=self.sku_kw or None, quantity=1, remark=self.remark or "",
            )
            ret = r.get("ret", [""])[0] if isinstance(r, dict) else str(r)
            ok = "SUCCESS" in ret
            self.done.emit(ok, ret, r if isinstance(r, dict) else {})
        except Exception as e:
            self.done.emit(False, f"{type(e).__name__}: {e}", {})


class _AiDraftWorker(QThread):
    done = Signal(dict)   # respond() 返回的 dict

    def __init__(self, shop: str, buyer: str, user_msg: str, user_msg_raw_meta: str = ""):
        super().__init__()
        self.shop = shop
        self.buyer = buyer
        self.user_msg = user_msg
        self.user_msg_raw_meta = user_msg_raw_meta

    def run(self):
        try:
            import qn_ai_brain
            r = qn_ai_brain.respond(self.shop, self.buyer, self.user_msg,
                                       send=False,
                                       user_msg_raw_meta=self.user_msg_raw_meta)
            self.done.emit(r)
        except Exception as e:
            self.done.emit({"error": f"{type(e).__name__}: {e}"})


# ---------------- list page ----------------

class _ListPage(QWidget):
    buyer_selected = Signal(str)
    refresh_requested = Signal()

    def __init__(self, store, shop: str, parent=None):
        super().__init__(parent)
        self.store = store
        self.shop = shop
        self._cards: dict[str, BuyerCard] = {}
        self._selected_buyer: Optional[str] = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        head = QFrame()
        head.setStyleSheet(f"background: {T.PANEL};")
        h_lay = QHBoxLayout(head)
        h_lay.setContentsMargins(12, 8, 12, 8)
        self.count_lbl = QLabel("⏰ 待回复 0")
        f = self.count_lbl.font(); f.setBold(True); f.setPointSize(10)
        self.count_lbl.setFont(f)
        self.count_lbl.setStyleSheet(f"color: {T.ERROR};")
        h_lay.addWidget(self.count_lbl)
        h_lay.addStretch(1)
        self.idle_summary_lbl = QLabel("")
        self.idle_summary_lbl.setStyleSheet(f"color: {T.TEXT_MUTED}; font-size: 11px;")
        h_lay.addWidget(self.idle_summary_lbl)
        refresh_btn = QPushButton("↻")
        refresh_btn.setFixedSize(26, 26)
        refresh_btn.setCursor(Qt.PointingHandCursor)
        refresh_btn.setToolTip("立即刷新")
        refresh_btn.clicked.connect(self.refresh_requested.emit)
        h_lay.addWidget(refresh_btn)
        outer.addWidget(head)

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
        self.list_lay.addStretch(1)
        self.scroll.setWidget(self.list_host)
        outer.addWidget(self.scroll, 1)

    def set_shop(self, shop: str):
        if shop != self.shop:
            self.shop = shop
            self._selected_buyer = None
            self.refresh()

    def refresh(self):
        try:
            pending = self.store.buyers_pending_reply(shop=self.shop, since_hours=72)
        except Exception as e:
            self.count_lbl.setText(f"⏰ 待回复 (err)")
            self.count_lbl.setToolTip(str(e))
            return

        self.count_lbl.setText(f"⏰ 待回复 {len(pending)}")
        n_urgent = sum(1 for p in pending if p["idle_seconds"] >= 30 * 60)
        n_warn   = sum(1 for p in pending if 5 * 60 <= p["idle_seconds"] < 30 * 60)
        self.idle_summary_lbl.setText(f"🔴 {n_urgent}  🟡 {n_warn}" if pending else "")

        while self.list_lay.count() > 0:
            it = self.list_lay.takeAt(0)
            w = it.widget()
            if w: w.deleteLater()
        self._cards.clear()

        if not pending:
            empty = QLabel("📭  暂无待回复\n等千牛新消息或点 ↻ 刷新")
            empty.setAlignment(Qt.AlignCenter)
            empty.setStyleSheet(f"color: {T.TEXT_MUTED}; padding: 40px 0; line-height: 22px;")
            self.list_lay.addWidget(empty)
            self.list_lay.addStretch(1)
            return

        for p in pending:
            card = BuyerCard(
                buyer=p["buyer"], idle_human=p["idle_human"],
                idle_seconds=p["idle_seconds"], last_text=p["last_inbound_text"],
                unread=p.get("unread_count", 1),
            )
            card.selected.connect(self.buyer_selected.emit)
            self.list_lay.addWidget(card)
            self._cards[p["buyer"]] = card
        self.list_lay.addStretch(1)


# ---------------- detail page ----------------

class _DetailPage(QWidget):
    back_requested = Signal()
    sent = Signal()  # 任何成功发送后发出 → 主刷新

    def __init__(self, store, shop: str, parent=None):
        super().__init__(parent)
        self.store = store
        self.shop = shop
        self.buyer: Optional[str] = None
        self._send_worker: QThread | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---- top chip: back + buyer info ----
        top = QFrame()
        top.setStyleSheet(f"background: {T.PANEL};")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(8, 6, 12, 6)
        back = QPushButton("← 返回")
        back.setCursor(Qt.PointingHandCursor)
        back.setStyleSheet(f"""
            QPushButton {{ background: transparent; border: none; color: {T.TEXT_DIM};
                          padding: 4px 8px; }}
            QPushButton:hover {{ color: {T.PRIMARY}; }}
        """)
        back.clicked.connect(self.back_requested.emit)
        tl.addWidget(back)
        self.avatar = Avatar("?", size=28)
        tl.addWidget(self.avatar)
        self.nick_lbl = QLabel("(未选)")
        f = self.nick_lbl.font(); f.setBold(True); f.setPointSize(10)
        self.nick_lbl.setFont(f)
        tl.addWidget(self.nick_lbl)
        self.idle_badge = Badge("")
        tl.addWidget(self.idle_badge)
        self.pause_badge = Badge("⏸ AI 暂停"); self.pause_badge.set_kind("muted")
        self.pause_badge.hide()
        tl.addWidget(self.pause_badge)
        tl.addStretch(1)
        outer.addWidget(top)

        # ---- chat preview ----
        self.chat = QTextEdit()
        self.chat.setReadOnly(True)
        self.chat.setStyleSheet(f"""
            QTextEdit {{
                background: {T.BG};
                border: none;
                padding: 8px 8px;
                font-size: 13px;
            }}
        """)
        outer.addWidget(self.chat, 1)

        # ---- action bar ----
        action = QFrame()
        action.setStyleSheet(f"background: {T.PANEL}; border-top: 1px solid {T.BORDER};")
        al = QHBoxLayout(action)
        al.setContentsMargins(6, 6, 6, 6)
        al.setSpacing(4)
        self.btn_img    = self._action_btn("🖼", "图", lambda: self._send_media("image"))
        self.btn_file   = self._action_btn("📁", "文件", lambda: self._send_media("file"))
        self.btn_url    = self._action_btn("🔗", "URL",  self._send_url_dialog)
        self.btn_invite = self._action_btn("🛒", "邀请",  self._invite_dialog)
        self.btn_pause  = self._action_btn("⏸", "暂停AI",  self._toggle_pause)
        for b in (self.btn_img, self.btn_file, self.btn_url, self.btn_invite, self.btn_pause):
            al.addWidget(b)
        al.addStretch(1)
        outer.addWidget(action)

        # ---- reply input ----
        reply = QFrame()
        reply.setStyleSheet(f"background: {T.BG}; border-top: 1px solid {T.BORDER};")
        rl = QHBoxLayout(reply)
        rl.setContentsMargins(8, 8, 8, 8)
        rl.setSpacing(6)
        # AI 草稿按钮 - 左
        self.ai_draft_btn = QPushButton("🤖\nAI\n草稿")
        self.ai_draft_btn.setProperty("secondary", True)
        self.ai_draft_btn.setCursor(Qt.PointingHandCursor)
        self.ai_draft_btn.setFixedSize(48, 60)
        self.ai_draft_btn.setToolTip("用 AI 生成回复草稿(填到输入框,你审一下再发)")
        self.ai_draft_btn.clicked.connect(self._ai_draft)
        rl.addWidget(self.ai_draft_btn)
        self.reply_edit = QPlainTextEdit()
        self.reply_edit.setPlaceholderText("输入回复… (Ctrl+Enter 发送)")
        self.reply_edit.setFixedHeight(60)
        self.reply_edit.installEventFilter(self)
        rl.addWidget(self.reply_edit, 1)
        self.send_btn = QPushButton("📤 发送")
        self.send_btn.setProperty("primary", True)
        self.send_btn.setCursor(Qt.PointingHandCursor)
        self.send_btn.setFixedHeight(60)
        self.send_btn.clicked.connect(self._send_text)
        rl.addWidget(self.send_btn)
        outer.addWidget(reply)

    def _action_btn(self, icon: str, label: str, slot) -> QPushButton:
        btn = QPushButton(f"{icon}\n{label}")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFixedSize(54, 44)
        btn.clicked.connect(slot)
        btn.setStyleSheet(f"""
            QPushButton {{
                background: {T.CARD}; color: {T.TEXT};
                border: 1px solid {T.BORDER}; border-radius: 6px;
                font-size: 11px; padding: 0;
            }}
            QPushButton:hover {{ background: {T.CARD_HOVER}; border-color: {T.PRIMARY}; }}
            QPushButton:disabled {{ color: {T.TEXT_MUTED}; }}
        """)
        return btn

    def eventFilter(self, obj, e):
        if obj is self.reply_edit and e.type() == QEvent.Type.KeyPress:
            if e.key() in (Qt.Key_Return, Qt.Key_Enter) and (e.modifiers() & Qt.ControlModifier):
                self._send_text()
                return True
        return super().eventFilter(obj, e)

    # ---- public ----

    def set_buyer(self, buyer: str, idle_human: str = ""):
        self.buyer = buyer
        self.avatar.set_nick(buyer)
        self.nick_lbl.setText(buyer)
        self.idle_badge.setText(f"⏱ {idle_human}" if idle_human else "")
        self.idle_badge.setVisible(bool(idle_human))
        self._refresh_chat()
        self._refresh_pause_state()

    def set_shop(self, shop: str):
        self.shop = shop

    # ---- internal ----

    def _refresh_chat(self):
        if not self.buyer:
            return
        try:
            turns = self.store.recent_turns(shop=self.shop, buyer=self.buyer, k=20)
        except Exception:
            turns = []
        self.chat.clear()
        from PySide6.QtGui import QTextCharFormat, QColor, QTextCursor
        cursor = self.chat.textCursor()
        for t in turns:
            role = t.get("role", "")
            content = (t.get("content") or "").strip()
            if not content:
                continue
            if role == "user":
                color, prefix = T.USER_BUBBLE_FG, "买家"
            elif role == "assistant":
                color, prefix = T.AI_BUBBLE_FG, "AI  "
            else:
                color, prefix = T.SYS_BUBBLE_FG, "sys "
            fmt_label = QTextCharFormat()
            fmt_label.setForeground(QColor(T.TEXT_MUTED))
            fmt_msg = QTextCharFormat()
            fmt_msg.setForeground(QColor(color))
            cursor.insertText(f"{prefix}  ", fmt_label)
            cursor.insertText(content + "\n\n", fmt_msg)
        self.chat.moveCursor(QTextCursor.End)

    def _refresh_pause_state(self):
        if not self.buyer:
            return
        st = self.store.session_state(shop=self.shop, buyer=self.buyer)
        paused = bool(st.get("ai_paused", False))
        self.pause_badge.setVisible(paused)
        self.btn_pause.setText("▶\n恢复AI" if paused else "⏸\n暂停AI")

    def _toggle_pause(self):
        if not self.buyer:
            return
        st = self.store.session_state(shop=self.shop, buyer=self.buyer)
        self.store.pause_ai(self.shop, self.buyer, paused=not st.get("ai_paused", False))
        self._refresh_pause_state()

    # ---- send ----

    def _busy(self, msg: str):
        self.send_btn.setText(msg)
        self.send_btn.setEnabled(False)

    def _idle(self):
        self.send_btn.setText("📤 发送")
        self.send_btn.setEnabled(True)

    def _send_text(self):
        if not self.buyer:
            return
        text = self.reply_edit.toPlainText().strip()
        if not text:
            return
        self._busy("发送中…")
        self._send_worker = _SendTextWorker(self.buyer, text)
        self._send_worker.done.connect(self._on_text_done)
        self._send_worker.start()

    def _on_text_done(self, ok: bool, err: str):
        self._idle()
        if ok and self.buyer:
            text = self.reply_edit.toPlainText().strip()
            try:
                self.store.record_outbound(shop=self.shop, buyer=self.buyer,
                                            text=text, ai_decision="manual")
            except Exception:
                pass
            self.reply_edit.clear()
            self._refresh_chat()
            self.sent.emit()
        else:
            QMessageBox.critical(self, "发送失败",
                                  err or "可能原因:千牛对话窗未激活 / ChatView 在屏幕外")

    def _send_media(self, kind: str):
        if not self.buyer:
            return
        types = (
            [("Image", "*.jpg *.jpeg *.png *.gif *.webp *.bmp *.psd")] if kind == "image"
            else [("File", "*.*")]
        )
        path, _ = QFileDialog.getOpenFileName(
            self, f"选择要发送的{kind}",
            "", ";;".join(f"{n} ({p})" for n, p in types) + ";;All (*.*)",
        )
        if not path:
            return
        self._busy(f"发{kind}…")
        self._send_worker = _SendMediaWorker(self.buyer, kind, path)
        self._send_worker.done.connect(lambda ok, err: self._on_media_done(ok, err, kind, path))
        self._send_worker.start()

    def _on_media_done(self, ok: bool, err: str, kind: str, path: str):
        self._idle()
        if ok and self.buyer:
            try:
                self.store.record_outbound(shop=self.shop, buyer=self.buyer,
                                            text=f"[{kind}] {Path(path).name}",
                                            ai_decision=f"manual_{kind}")
            except Exception: pass
            self._refresh_chat()
            self.sent.emit()
        else:
            QMessageBox.critical(self, f"发{kind}失败", err)

    def _send_url_dialog(self):
        if not self.buyer:
            return
        url, ok = QInputDialog.getText(self, "发 URL",
                                        "URL(自动下载并按类型路由 image/file):")
        if not ok or not url.strip():
            return
        self._busy("下 URL…")
        self._send_worker = _SendMediaWorker(self.buyer, "url", url.strip())
        self._send_worker.done.connect(lambda ok_, err: self._on_media_done(ok_, err, "url", url.strip()))
        self._send_worker.start()

    def _invite_dialog(self):
        if not self.buyer:
            return
        item_id, ok = QInputDialog.getText(self, "邀请下单 [1/3]", "商品 ID:")
        if not ok or not item_id.strip():
            return
        try:
            iid = int(item_id.strip())
        except ValueError:
            QMessageBox.critical(self, "格式错", "商品 ID 必须是数字"); return
        sku_kw, ok = QInputDialog.getText(self, "邀请下单 [2/3]",
                                           "SKU 关键字(月卡/季卡,空=最低价):")
        if not ok: return
        remark, ok = QInputDialog.getText(self, "邀请下单 [3/3]", "备注:",
                                            text="为您挑选的套餐,请下单")
        if not ok: return
        self._busy("邀请下单中…")
        self._send_worker = _InviteOrderWorker(self.buyer, iid, sku_kw.strip(), remark.strip())
        self._send_worker.done.connect(self._on_invite_done)
        self._send_worker.start()

    def _ai_draft(self):
        """🤖 AI 草稿 — 拿最近一条买家消息(含 raw_meta 找图片路径)生成 draft。"""
        if not self.buyer:
            return
        try:
            turns = self.store.recent_turns(shop=self.shop, buyer=self.buyer, k=20)
        except Exception:
            turns = []
        last_user = None
        last_meta = ""
        for t in reversed(turns):
            if t.get("role") == "user" and (t.get("content") or "").strip():
                last_user = t["content"]
                last_meta = t.get("raw_meta") or ""
                break
        if not last_user:
            QMessageBox.warning(self, "AI 草稿", "找不到最近的买家消息(还没收到入站?)")
            return

        self.ai_draft_btn.setEnabled(False)
        self.ai_draft_btn.setText("🤖\n…")
        self._send_worker = _AiDraftWorker(self.shop, self.buyer, last_user, last_meta)
        self._send_worker.done.connect(self._on_ai_draft_done)
        self._send_worker.start()

    def _on_ai_draft_done(self, r: dict):
        self.ai_draft_btn.setEnabled(True)
        self.ai_draft_btn.setText("🤖\nAI\n草稿")
        if r.get("error"):
            QMessageBox.critical(self, "AI 草稿失败", r["error"])
            return
        reply = r.get("reply") or ""
        if not reply:
            QMessageBox.information(self, "AI 草稿", "AI 生成空白(可能 ACTION:HUMAN 直接转人工)")
            return
        # 填到输入框,让用户审
        self.reply_edit.setPlainText(reply)
        self.reply_edit.setFocus()
        # 提示 actions
        actions = r.get("actions") or []
        if actions:
            tips = ", ".join(a["action"] for a in actions)
            QMessageBox.information(
                self, "AI 草稿(含 ACTION)",
                f"AI 想触发: {tips}\n\n文本已填进输入框,确认要执行就点 [📤 发送]"
            )

    def _on_invite_done(self, ok: bool, ret: str, raw: dict):
        self._idle()
        if ok and self.buyer:
            try:
                self.store.record_outbound(shop=self.shop, buyer=self.buyer,
                                            text=f"[邀请下单] {ret}",
                                            ai_decision="manual_invite")
            except Exception: pass
            QMessageBox.information(self, "✅ 邀请下单已发送", ret)
            self._refresh_chat()
            self.sent.emit()
        else:
            QMessageBox.critical(self, "❌ 邀请失败", ret)


# ---------------- main pending tab (stacked) ----------------

class PendingTab(QWidget):
    def __init__(self, store, shop: str, parent=None):
        super().__init__(parent)
        self.store = store
        self.shop = shop

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack)

        self.list_page = _ListPage(store, shop)
        self.detail_page = _DetailPage(store, shop)
        self.stack.addWidget(self.list_page)
        self.stack.addWidget(self.detail_page)

        self.list_page.buyer_selected.connect(self._open_detail)
        self.list_page.refresh_requested.connect(self.refresh)
        self.detail_page.back_requested.connect(self._back_to_list)
        self.detail_page.sent.connect(self.refresh)

    def set_shop(self, shop: str):
        self.shop = shop
        self.list_page.set_shop(shop)
        self.detail_page.set_shop(shop)
        self._back_to_list()

    def refresh(self):
        if self.stack.currentIndex() == 0:
            self.list_page.refresh()
        else:
            self.detail_page._refresh_chat()
            self.detail_page._refresh_pause_state()

    def _open_detail(self, buyer: str):
        # 拉 idle_human 信息
        idle_human = ""
        try:
            for p in self.store.buyers_pending_reply(shop=self.shop, since_hours=72):
                if p["buyer"] == buyer:
                    idle_human = p["idle_human"]
                    break
        except Exception:
            pass
        self.detail_page.set_buyer(buyer, idle_human)
        self.stack.setCurrentIndex(1)

    def _back_to_list(self):
        self.stack.setCurrentIndex(0)
        self.list_page.refresh()
