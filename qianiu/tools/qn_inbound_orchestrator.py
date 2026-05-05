"""
Qianniu inbound orchestrator — combines all detection sources, deduplicates,
emits a unified MessageEvent stream.

Sources (priority order):
  1. UIA ChatView poller (qn_inbound_uia_poll)        — full text, ~500ms
  2. Toast monitor       (qn_inbound_uia, optional)    — preview only, ~real-time
                                                         used only as "wake" signal
                                                         for buyers not in ChatView cache

Output:
  - SQLite (SessionStore) gets all messages with stable dedup keys
  - out_queue receives only NEW inbound text/product_card events for AI consumption
  - 千牛 process death → orchestrator pauses pollers, retries every 5s

CLI:
    python tools/qn_inbound_orchestrator.py
    QN_DEFAULT_SHOP=学位211 QN_MY_SENDERS="tb423108116229,AI省钱助手" python tools/qn_inbound_orchestrator.py
"""

from __future__ import annotations

import os
import queue
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).parent))
from qn_inbound_uia_poll import ChatViewPoller
from qn_session import SessionStore

HEALTHCHECK_SEC = 5.0


def qn_alive() -> bool:
    """检查千牛主进程是否存活(至少有一个 AliWorkbench/AliRender 在跑)。"""
    try:
        for p in psutil.process_iter(["name"]):
            n = (p.info.get("name") or "").lower()
            if "aliworkbench" in n or "alirender" in n:
                return True
    except Exception:
        pass
    return False


class InboundOrchestrator:
    def __init__(
        self,
        out_queue: queue.Queue | None = None,
        db_path: str = "data/qn_sessions.db",
        default_shop: str = "学位211",
        my_senders: set[str] | None = None,
    ):
        self.out_queue = out_queue
        self.db_path = db_path
        self.default_shop = default_shop
        self.my_senders = my_senders
        self._stop = threading.Event()
        self._poller: ChatViewPoller | None = None
        self._supervisor_thread: threading.Thread | None = None

    def start(self):
        self._stop.clear()
        self._supervisor_thread = threading.Thread(
            target=self._supervise, daemon=True, name="qn-supervisor",
        )
        self._supervisor_thread.start()

    def stop(self):
        self._stop.set()
        if self._poller:
            self._poller.stop()

    def _supervise(self):
        """守护循环:千牛活着就保持 poller,死了就停 + 等待重启。"""
        was_alive = False
        while not self._stop.is_set():
            alive = qn_alive()
            if alive and not was_alive:
                self._start_poller()
                was_alive = True
                self._log("千牛上线,poller 已启动")
            elif not alive and was_alive:
                self._stop_poller()
                was_alive = False
                self._log("千牛进程不在,poller 已停 — 等待重启")
            self._stop.wait(HEALTHCHECK_SEC)
        self._stop_poller()

    def _start_poller(self):
        if self._poller:
            return
        self._poller = ChatViewPoller(
            out_queue=self.out_queue,
            db_path=self.db_path,
            default_shop=self.default_shop,
            my_senders=self.my_senders,
        )
        self._poller.start()

    def _stop_poller(self):
        if self._poller:
            try: self._poller.stop()
            except Exception: pass
            self._poller = None

    def _log(self, msg: str):
        print(f"[{datetime.now().strftime('%H:%M:%S')}] [orchestrator] {msg}")


if __name__ == "__main__":
    q = queue.Queue(maxsize=2048)
    default_shop = os.environ.get("QN_DEFAULT_SHOP", "学位211")
    my_senders_env = os.environ.get("QN_MY_SENDERS")
    my_senders = set(s.strip() for s in my_senders_env.split(",") if s.strip()) if my_senders_env else None

    print(f"[main] default_shop={default_shop}")
    print(f"[main] my_senders={my_senders or 'ALL default (含 AI省钱助手 等)'}")
    print(f"[main] DB={('data/qn_sessions.db')}")
    print(f"[main] press Ctrl-C to stop\n")

    orch = InboundOrchestrator(
        out_queue=q, default_shop=default_shop, my_senders=my_senders,
    )
    orch.start()

    # 简单消费循环:打印队列里的 inbound event
    try:
        while True:
            try:
                evt = q.get(timeout=1.0)
                # poller 自己已经打印 inbound 行;这里再 demo "上层会消费"
                if not isinstance(evt, dict):
                    continue
                # 这里就是 ai_brain 的入口
                # ai_brain.handle(evt)
                pass
            except queue.Empty:
                pass
    except KeyboardInterrupt:
        print("\n[main] stopping...")
        orch.stop()
