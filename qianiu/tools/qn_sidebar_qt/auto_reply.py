"""AI 自动回复 worker — sidebar 后台线程,自动接管 [待回复] 买家。

工作循环:
  while running:
    if not shops[shop].ai_enabled: sleep(2); continue
    pending = store.buyers_pending_reply(shop)
    for each buyer:
      if buyer ai_paused (转人工): skip
      if 距上次回复 < rate_per_buyer_min_s: skip
      respond(shop, buyer, last_msg, send=True)  # 真调 AI + 真发
    sleep(3)

调用栈:
  AutoReplyWorker.run()
    → qn_ai_brain.respond(send=True)
        → call_active_provider(shop=shop)         # per-shop 绑定的 FastGPT App
        → qn_outbound_uia.send_text(buyer, reply) # UIA SetValue + PostMessage VK_RETURN
        → store.record_outbound                    # 落库,该 buyer 不再 pending
"""
from __future__ import annotations

import sys
import time
import traceback
from typing import Any

from PySide6.QtCore import QThread, Signal

from . import config as cfg


# 轮询间隔(秒)— 太频繁烧 CPU,太慢漏消息
POLL_INTERVAL_S = 3
# 只接管最近 N 秒内的新 inbound(防止 sidebar 启动时把陈年消息全 AI 一遍)
MAX_INBOUND_AGE_S = 300
# 每条消息最低长度(过滤纯表情 / 误触)
MIN_MSG_LEN = 1


class AutoReplyWorker(QThread):
    """后台 AI 自动回复。每个 shop 一个 worker。"""

    replied = Signal(str, str, str)        # (shop, buyer, reply 摘要)
    error = Signal(str, str)                # (buyer, err_msg)

    def __init__(self, store, shop: str, parent=None):
        super().__init__(parent)
        self.store = store
        self.shop = shop
        self._running = True
        self._last_reply_ts: dict[str, float] = {}     # buyer → unix ts
        # 处理过的 inbound 时间戳,防止同一条消息因 race 重复回
        self._handled_inbound_ts: dict[str, int] = {}  # buyer → ts

    def stop(self):
        self._running = False
        self.wait(3000)

    def run(self):
        while self._running:
            try:
                self._tick()
            except Exception as e:
                print(f"[auto_reply] tick err: {e}\n{traceback.format_exc()}",
                       file=sys.stderr)
            # 中断检查:支持快速 stop
            for _ in range(POLL_INTERVAL_S * 10):
                if not self._running:
                    return
                self.msleep(100)

    def _tick(self):
        sc = cfg.shop_config(self.shop)
        if not sc.get("ai_enabled"):
            return
        # 检查 provider 是否配上了(避免每次 tick 都因没 provider 报错刷屏)
        p = cfg.get_active_provider_for_shop(self.shop)
        if not p:
            return

        rate_min_s = int(sc.get("rate_per_buyer_min_s", 10) or 10)

        try:
            pending = self.store.buyers_pending_reply(
                shop=self.shop,
                since_hours=1,
                max_idle_seconds=MAX_INBOUND_AGE_S,
            )
        except Exception as e:
            print(f"[auto_reply] pending query err: {e}", file=sys.stderr)
            return

        if not pending:
            return

        # 延迟 import,避免 sidebar 启动 cost
        from qn_ai_brain import respond  # noqa

        now = time.time()
        for row in pending:
            if not self._running:
                return
            buyer = row.get("buyer") or ""
            msg = (row.get("last_inbound_text") or "").strip()
            ts = int(row.get("last_inbound_ts") or 0)
            if not buyer or not msg or len(msg) < MIN_MSG_LEN:
                continue
            # 已处理过这条 inbound(可能 send_text 没成功但 record_outbound 也没成功 → 防卡死)
            if self._handled_inbound_ts.get(buyer) == ts:
                continue
            # 速率限制
            last_ts = self._last_reply_ts.get(buyer, 0)
            if now - last_ts < rate_min_s:
                continue
            # 调 AI(send=True 真发 + 走 actions)
            try:
                r: dict[str, Any] = respond(
                    self.shop, buyer, msg,
                    store=self.store, send=True,
                )
            except Exception as e:
                self.error.emit(buyer, f"{type(e).__name__}: {e}")
                continue

            self._handled_inbound_ts[buyer] = ts

            if r.get("error"):
                # ai_paused 是正常状态,不算错;其它错误抛上去
                if "ai_paused" not in r["error"] and "暂停 AI" not in r["error"]:
                    self.error.emit(buyer, r["error"])
                continue
            if r.get("sent"):
                self._last_reply_ts[buyer] = now
                preview = (r.get("reply") or "")[:30]
                self.replied.emit(self.shop, buyer, preview)
