"""
Qianniu inbound — UIA toast listener (drop-in replacement for qn_inbound.py).

Why this instead of Frida:
  - 9.97 broke libaccs+0x143f0; the function semantics changed and re-RE is
    open-ended. Toast notifications ride on the Win32 UIA tree which Qianniu
    has kept stable across versions for years, so this works today.

Trigger source: 千牛 desktop popup notifications (the small window that pops
up at the lower-right when a buyer sends a message). The existing listener at
千牛客服插件/qianniu_event_listener.py polls the UIA tree every 500ms and
extracts (customer_nick, message_preview, shop_nick) from each new toast.

This file thin-wraps that listener and:
  - persists to SessionStore using the same schema Frida-side qn_inbound.py uses
  - emits to an out_queue for live routing
  - dedupes on (shop, buyer, text, ts) since toast doesn't have mid

Run standalone:
    python tools/qn_inbound_uia.py

Or import as a library — same API surface as InboundWatcher in qn_inbound.py.
"""

from __future__ import annotations

import os
import queue
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

# 让脚本同时支持作为 module 导入和直接 cli 运行
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(ROOT / "千牛客服插件"))

from qn_session import SessionStore
from qianniu_event_listener import QianniuEventListener

DEFAULT_DB = "data/qn_sessions.db"
DEDUPE_WINDOW_SEC = 8


class UIAInboundWatcher:
    def __init__(
        self,
        out_queue: queue.Queue | None = None,
        db_path: str = DEFAULT_DB,
        my_shops: set[str] | None = None,
        default_shop: str | None = None,
    ):
        self.out_queue = out_queue
        self.store = SessionStore(db_path)
        self.my_shops = set(my_shops) if my_shops else None
        self.default_shop = default_shop
        self._recent: dict[str, float] = {}  # dedupe key → ts
        self._listener = QianniuEventListener(on_message_callback=self._on_toast)

    def start(self) -> None:
        self._listener.start()

    def stop(self) -> None:
        self._listener.stop()

    # ---------- toast → event ----------

    def _on_toast(self, info: dict) -> None:
        # info = {customer, message, time}
        # customer 字段可能是 "tb423108116229:乔峰" 之类带冒号 + 中文昵称
        # message 字段可能是消息预览(可能截断)
        if not info:
            return
        customer = (info.get("customer") or "").strip()
        message = (info.get("message") or "").strip()
        if not customer or not message:
            print(f"[uia-inbound] toast 信息不完整: {info}")
            return

        buyer = self._normalize_buyer(customer)
        shop = self._infer_shop(info)

        # 多店铺过滤
        if self.my_shops is not None and shop not in self.my_shops:
            print(f"[uia-inbound] skip not-my-shop: shop={shop} buyer={buyer}")
            return

        # 去重(toast 同一条消息可能在 0.5s 内被多次扫到)
        key = f"{shop}|{buyer}|{message}"
        now = time.time()
        last = self._recent.get(key, 0)
        if now - last < DEDUPE_WINDOW_SEC:
            return
        self._recent[key] = now
        # 防内存膨胀
        if len(self._recent) > 5000:
            cutoff = now - 600
            self._recent = {k: v for k, v in self._recent.items() if v >= cutoff}

        # 落库 + 转发
        self.store.record_inbound(
            shop=shop, buyer=buyer, mid=None, text=message,
            raw_meta=f"source=uia_toast ts={datetime.now().isoformat()}",
        )
        print(f"[inbound-uia] shop={shop}  buyer={buyer}  text={message[:80]}")

        if self.out_queue is not None:
            try:
                self.out_queue.put_nowait({
                    "shop": shop, "buyer": buyer, "mid": None,
                    "text": message, "ts": int(now), "source": "uia",
                })
            except queue.Full:
                print("[uia-inbound] out_queue full, dropping event")

    # ---------- helpers ----------

    @staticmethod
    def _normalize_buyer(raw: str) -> str:
        """Toast 里 customer 可能是 'tb423108116229:乔峰' 或 '乔峰' 等多种形态。
           保留 tbXXXXXXXX 数字段做主键(冒号前/后取数字段优先)。"""
        s = raw.lstrip("cntaobao").strip()
        if ":" in s:
            left, right = s.split(":", 1)
            # 优先用左侧数字 ID
            if left and any(c.isdigit() for c in left):
                return left.strip()
        return s.strip()

    def _infer_shop(self, info: dict) -> str:
        """toast 不一定带 shop nick;若用户配置了 default_shop 用它,否则尝试从 toast
           窗口标题/全文提取。最坏情况返回 'unknown' 让上层日志看到 + 路由放行。"""
        if self.default_shop:
            return self.default_shop
        # 未来可以从 toast 窗口标题或第三段文本提取,先放占位
        return "unknown"


if __name__ == "__main__":
    q = queue.Queue(maxsize=1024)
    my_shops_env = os.environ.get("QN_MY_SHOPS")
    my_shops = set(s.strip() for s in my_shops_env.split(",") if s.strip()) if my_shops_env else None
    default_shop = os.environ.get("QN_DEFAULT_SHOP", "学位211")

    print("=" * 60)
    print(" Qianniu UIA Inbound Watcher")
    print("=" * 60)
    print(f" DB:           {DEFAULT_DB}")
    print(f" my_shops:     {my_shops or 'ALL'}")
    print(f" default_shop: {default_shop}")
    print(f" press Ctrl-C to stop")
    print("=" * 60)
    print(" 现在请让买家给店铺发一条消息(等千牛弹窗出现)")
    print()

    w = UIAInboundWatcher(out_queue=q, my_shops=my_shops, default_shop=default_shop)
    w.start()

    try:
        while True:
            try:
                evt = q.get(timeout=1.0)
                print(f"[main][routed] {evt}")
            except queue.Empty:
                pass
    except KeyboardInterrupt:
        print("\n[main] stopping...")
        w.stop()
