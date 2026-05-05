"""知识库 Tab —— FastGPT 快捷入口。

混合架构:KB / RAG / Prompt 全在 FastGPT 网页里管(https://kf.tejiaapi.com,
经 cloudflared tunnel 反代回本机 localhost:3300 的 fastgpt-app 容器)。
本 tab 就是个快捷面板,几个按钮直达 FastGPT 关键页面。
"""
from __future__ import annotations

import sys
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from .. import config as cfg
from .. import theme as T


FASTGPT_BASE = "https://kf.tejiaapi.com"


class _PingWorker(QThread):
    done = Signal(bool, str)  # (alive, msg)

    def run(self):
        try:
            # User-Agent 必须设 — Cloudflare WAF 默认拦截无 UA / Python-urllib UA 的请求(403 Forbidden)
            req = urllib.request.Request(
                f"{FASTGPT_BASE}/api/common/system/getInitData",
                headers={"User-Agent": "qn-sidebar/1.0"},
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                if r.status == 200:
                    self.done.emit(True, "运行中")
                else:
                    self.done.emit(False, f"HTTP {r.status}")
        except urllib.error.URLError as e:
            self.done.emit(False, f"未运行 ({e.reason})" if hasattr(e, 'reason') else "未运行")
        except Exception as e:
            self.done.emit(False, f"{type(e).__name__}: {e}")


class KnowledgeTab(QWidget):
    def __init__(self, shop: str, parent=None):
        super().__init__(parent)
        self.shop = shop

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---- 顶部 status ----
        bar = QFrame()
        bar.setStyleSheet(f"background: {T.PANEL};")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(10, 8, 10, 8)
        title = QLabel("📚 知识库 & AI 大脑")
        f = title.font(); f.setBold(True); f.setPointSize(10)
        title.setFont(f)
        bl.addWidget(title)
        bl.addStretch(1)
        self.status_lbl = QLabel("⏳ 检测中…")
        self.status_lbl.setStyleSheet(f"color: {T.TEXT_MUTED}; font-size: 11px;")
        bl.addWidget(self.status_lbl)
        outer.addWidget(bar)

        # ---- 滚动区 ----
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet(f"background: {T.BG};")
        host = QWidget()
        host.setStyleSheet(f"background: {T.BG};")
        h = QVBoxLayout(host)
        h.setContentsMargins(12, 12, 12, 12)
        h.setSpacing(12)

        # ---- 主入口卡 ----
        main_card = QFrame()
        main_card.setStyleSheet(
            f"background: {T.CARD}; border: 1px solid {T.BORDER}; border-radius: 8px;"
        )
        ml = QVBoxLayout(main_card)
        ml.setContentsMargins(14, 14, 14, 14)
        ml.setSpacing(8)

        ml.addWidget(self._heading("🌐  在浏览器里管知识 / Prompt / 试运行", "12pt"))

        self.provider_lbl = QLabel(self._provider_summary())
        self.provider_lbl.setStyleSheet(f"color: {T.TEXT_DIM}; font-size: 11px;")
        self.provider_lbl.setWordWrap(True)
        ml.addWidget(self.provider_lbl)

        big_btn = QPushButton("🚀  打开 FastGPT 后台")
        big_btn.setProperty("primary", True)
        big_btn.setCursor(Qt.PointingHandCursor)
        big_btn.setMinimumHeight(46)
        big_btn.clicked.connect(lambda: webbrowser.open(FASTGPT_BASE))
        ml.addWidget(big_btn)

        # 快捷直达
        quick_row = QHBoxLayout()
        for label, url, tip in [
            ("📱 应用",  "/app/list",       "改 Prompt / 关联知识库"),
            ("📚 知识库", "/dataset/list",   "上传文档 / 加 FAQ"),
            ("🧠 模型",  "/account/model",  "管 deepseek / 加 embedding"),
            ("📊 日志",  "/account/usage",  "看用量 / 排错"),
        ]:
            btn = QPushButton(label)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _, u=url: webbrowser.open(f"{FASTGPT_BASE}{u}"))
            quick_row.addWidget(btn)
        qw = QWidget(); qw.setLayout(quick_row)
        ml.addWidget(qw)

        h.addWidget(main_card)

        # ---- 使用说明卡 ----
        h.addWidget(self._section_title("怎么用"))
        guide = QLabel(
            "<b>1. 在 FastGPT 改 Prompt:</b><br>"
            "&nbsp;&nbsp;&nbsp;应用 → 千牛客服 → 系统提示词 → 改完 [发布]<br>"
            "<br>"
            "<b>2. 上传商品 FAQ / 退款政策:</b><br>"
            "&nbsp;&nbsp;&nbsp;知识库 → 新建 → 上传 PDF/Word/Excel → 应用关联 KB<br>"
            "<br>"
            "<b>3. 试运行:</b><br>"
            "&nbsp;&nbsp;&nbsp;在 FastGPT 应用编辑页右边对话框直接测,通过再发布<br>"
            "<br>"
            "<b>4. 在吸附栏用:</b><br>"
            "&nbsp;&nbsp;&nbsp;[💬 待回复] 选买家 → [🤖 AI 草稿] 生成回复 → 审 → 发送"
        )
        guide.setStyleSheet(f"color: {T.TEXT_DIM}; font-size: 12px;")
        guide.setWordWrap(True)
        guide.setStyleSheet(
            f"color: {T.TEXT_DIM}; font-size: 12px; "
            f"background: {T.CARD}; border: 1px solid {T.BORDER}; "
            f"padding: 10px; border-radius: 6px;"
        )
        h.addWidget(guide)

        # ---- 默认账号说明 ----
        login_lbl = QLabel(
            "🔐 默认登录:<b>root / 1234</b>(首次进自己改密码)"
        )
        login_lbl.setStyleSheet(
            f"color: {T.TEXT_MUTED}; font-size: 11px; padding: 4px;"
        )
        h.addWidget(login_lbl)

        h.addStretch(1)
        scroll.setWidget(host)
        outer.addWidget(scroll)

        # 起一次 ping 看 FastGPT 是否运行
        self._ping()

    # ============== helpers ==============

    def _heading(self, text: str, size: str = "11pt") -> QLabel:
        l = QLabel(text)
        l.setStyleSheet(f"color: {T.TEXT}; font-size: {size}; font-weight: 600;")
        return l

    def _section_title(self, txt: str) -> QLabel:
        l = QLabel(txt)
        f = l.font(); f.setBold(True); f.setPointSize(10)
        l.setFont(f)
        l.setStyleSheet(f"color: {T.PRIMARY}; padding: 4px 0 2px;")
        return l

    def _provider_summary(self) -> str:
        # 走 per-shop resolve(本店绑定 → fallback 全局 active)
        p = cfg.get_active_provider_for_shop(self.shop)
        if not p:
            return "⚠ 本店没配 AI provider —— 去 ⚙ 设置 添加 + 绑定"
        bu = (p.get("base_url") or "").lower()
        is_fastgpt = ("kf.tejiaapi.com" in bu or "localhost:3300" in bu
                      or "fastgpt" in (p.get("name") or "").lower())
        prefix = "✅ 本店已接入 FastGPT" if is_fastgpt else "ℹ 本店当前 provider 不是 FastGPT"
        # 标明是绑定还是 fallback
        sc = cfg.shop_config(self.shop)
        bound = sc.get("ai_provider") or ""
        tag = "(本店绑定)" if bound == p.get("name") else "(跟随全局)"
        return (f"{prefix}<br>"
                f"<span style='font-family:Consolas;font-size:11px;'>"
                f"{p.get('name','?')} · {p.get('model','?')} {tag}"
                f"</span>")

    def set_shop(self, shop: str):
        self.shop = shop
        if hasattr(self, "provider_lbl"):
            self.provider_lbl.setText(self._provider_summary())

    def refresh_provider_summary(self):
        if hasattr(self, "provider_lbl"):
            self.provider_lbl.setText(self._provider_summary())

    # ============== ping ==============

    def _ping(self):
        self._w = _PingWorker()
        self._w.done.connect(self._on_ping)
        self._w.start()

    def _on_ping(self, alive: bool, msg: str):
        if alive:
            self.status_lbl.setText("● FastGPT 运行中")
            self.status_lbl.setStyleSheet(f"color: {T.SUCCESS}; font-size: 11px;")
        else:
            self.status_lbl.setText(f"○ FastGPT {msg}")
            self.status_lbl.setStyleSheet(f"color: {T.ERROR}; font-size: 11px;")
