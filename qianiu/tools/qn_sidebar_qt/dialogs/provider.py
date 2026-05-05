"""AI Provider 添加/编辑 对话框 + 连通性测试 worker。"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QVBoxLayout,
)

from .. import config as cfg
from .. import theme as T


class ProviderTestWorker(QThread):
    done = Signal(bool, str)   # ok, msg(成功显示 reply,失败显示 error)

    def __init__(self, provider: dict):
        super().__init__()
        self.p = provider

    def run(self):
        try:
            base = self.p["base_url"].rstrip("/")
            url = f"{base}/chat/completions"
            payload = json.dumps({
                "model": self.p["model"],
                "messages": [{"role": "user", "content": "回复一个字 OK"}],
                "max_tokens": 20,
                "stream": False,
            }).encode()
            req = urllib.request.Request(
                url, data=payload, method="POST",
                headers={
                    "Authorization": f"Bearer {self.p['api_key']}",
                    "Content-Type": "application/json",
                    # Cloudflare WAF 拦默认 Python-urllib UA(error 1010),必须自己设
                    "User-Agent": "qn-sidebar/1.0",
                },
            )
            with urllib.request.urlopen(req, timeout=20) as r:
                body = json.loads(r.read().decode("utf-8", errors="replace"))
            msg = (body.get("choices") or [{}])[0].get("message", {}).get("content", "")
            if not msg:
                self.done.emit(False, f"API 没返回 content。原始: {str(body)[:200]}")
            else:
                self.done.emit(True, msg.strip()[:80])
        except urllib.error.HTTPError as e:
            try:
                err_body = e.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                err_body = ""
            # CF WAF 错误码常见提示
            hint = ""
            if "error code: 1010" in err_body or e.code == 403 and "cloudflare" in err_body.lower():
                hint = " (Cloudflare WAF 拦截 — UA 已设,如仍失败检查域名 / IP 是否被站长 ban)"
            elif e.code == 401:
                hint = " (key 错误 / 未授权 — 检查 API Key 是否复制完整)"
            elif e.code == 404:
                hint = " (路径不存在 — 检查 Base URL,FastGPT 是 /api/v1)"
            self.done.emit(False, f"HTTP {e.code} {e.reason}{hint}")
        except Exception as e:
            self.done.emit(False, f"{type(e).__name__}: {e}")


class ProviderDialog(QDialog):
    """添加/编辑一个 AI provider。"""

    def __init__(self, parent=None, existing: dict | None = None):
        super().__init__(parent)
        self.setWindowTitle("AI Provider — 编辑" if existing else "AI Provider — 添加")
        self.resize(500, 360)
        self._test_worker: ProviderTestWorker | None = None

        v = QVBoxLayout(self)
        v.setSpacing(10)

        # ---- 预设快选 ----
        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("预设:"))
        self.preset = QComboBox()
        self.preset.addItem("(自定义)", None)
        for name, p in cfg.PROVIDER_PRESETS.items():
            self.preset.addItem(name, p)
        self.preset.currentIndexChanged.connect(self._apply_preset)
        preset_row.addWidget(self.preset, 1)
        v.addLayout(preset_row)

        # ---- 表单 ----
        form = QFormLayout()
        form.setSpacing(8)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("DeepSeek 主号")
        form.addRow("名称:", self.name_edit)

        self.base_edit = QLineEdit()
        self.base_edit.setPlaceholderText("https://api.deepseek.com/v1")
        form.addRow("Base URL:", self.base_edit)

        # api_key + show/hide
        key_row = QHBoxLayout()
        self.key_edit = QLineEdit()
        self.key_edit.setPlaceholderText("sk-...")
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        key_row.addWidget(self.key_edit, 1)
        self.show_btn = QPushButton("👁")
        self.show_btn.setFixedWidth(34)
        self.show_btn.setCheckable(True)
        self.show_btn.toggled.connect(
            lambda c: self.key_edit.setEchoMode(
                QLineEdit.EchoMode.Normal if c else QLineEdit.EchoMode.Password
            )
        )
        key_row.addWidget(self.show_btn)
        form.addRow("API Key:", key_row)

        self.model_edit = QLineEdit()
        self.model_edit.setPlaceholderText("deepseek-chat")
        form.addRow("Model:", self.model_edit)

        v.addLayout(form)

        # ---- 测试 ----
        test_row = QHBoxLayout()
        self.test_btn = QPushButton("🧪 测试连接")
        self.test_btn.setProperty("secondary", True)
        self.test_btn.clicked.connect(self._test)
        test_row.addWidget(self.test_btn)
        self.test_result = QLabel("")
        self.test_result.setWordWrap(True)
        self.test_result.setStyleSheet(f"color: {T.TEXT_MUTED}; font-size: 11px;")
        test_row.addWidget(self.test_result, 1)
        v.addLayout(test_row)

        # ---- 按钮 ----
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

        # ---- 填充已有 ----
        if existing:
            self.name_edit.setText(existing.get("name", ""))
            self.base_edit.setText(existing.get("base_url", ""))
            self.key_edit.setText(existing.get("api_key", ""))
            self.model_edit.setText(existing.get("model", ""))

    def _apply_preset(self, idx: int):
        data = self.preset.itemData(idx)
        if not data:
            return
        # 自动填,但不覆盖用户已输入的 name 和 key
        if not self.name_edit.text().strip():
            self.name_edit.setText(self.preset.itemText(idx))
        self.base_edit.setText(data["base_url"])
        self.model_edit.setText(data["model"])

    def _test(self):
        p = self.value()
        if not all((p["name"], p["base_url"], p["api_key"], p["model"])):
            self.test_result.setText("⚠ 先填齐 name/base_url/key/model")
            self.test_result.setStyleSheet(f"color: {T.WARN}; font-size: 11px;")
            return
        self.test_btn.setEnabled(False)
        self.test_result.setText("测试中…")
        self.test_result.setStyleSheet(f"color: {T.INFO}; font-size: 11px;")
        self._test_worker = ProviderTestWorker(p)
        self._test_worker.done.connect(self._on_test_done)
        self._test_worker.start()

    def _on_test_done(self, ok: bool, msg: str):
        self.test_btn.setEnabled(True)
        if ok:
            self.test_result.setText(f"✅ 连通,回复:{msg}")
            self.test_result.setStyleSheet(f"color: {T.SUCCESS}; font-size: 11px;")
        else:
            self.test_result.setText(f"❌ {msg}")
            self.test_result.setStyleSheet(f"color: {T.ERROR}; font-size: 11px;")

    def value(self) -> dict:
        return {
            "name":     self.name_edit.text().strip(),
            "base_url": self.base_edit.text().strip().rstrip("/"),
            "api_key":  self.key_edit.text().strip(),
            "model":    self.model_edit.text().strip(),
        }
