"""接待列表轮询扫描 — 解决"未激活买家消息抓不到"问题。

千牛 9.97 是**单 ChatView 设计**:所有 buyer 共用一个 ChatContentView,
未激活 buyer 的对话 UI 节点根本不在 UIA tree 里(lazy 渲染)。
ChatViewPoller 只能抓当前激活对话,所以接待列表里其它 buyer 的新消息全漏。

本扫描器:周期(默认 30s)枚举接待列表 TreeControl 里所有 TreeItem,
对"store 里近 N 秒没活动"的 buyer,主动切对话 1.5s 让 poller 抓一次,
然后 AutoReplyWorker 自动处理新进 store 的 inbound。

性能 + UX:
- 切对话用 SEND_LOCK 跟 send_text 互斥,不会撞车
- skip 最近 60s 内有活动的 buyer(已抓过)
- 默认 30s 一轮(N 个 buyer 时一轮 ~ N*1.5s,但跳过近期活跃后实际很快)
"""
from __future__ import annotations

import sys
import time
from typing import Iterable

from PySide6.QtCore import QThread, Signal


# 扫描间隔(秒)
SCAN_INTERVAL_S = 30
# 跳过最近 N 秒有过活动(record_inbound 或 record_outbound)的 buyer
SKIP_IF_ACTIVE_S = 60
# 切到 buyer 后等多久让 poller 抓
DWELL_AFTER_SWITCH_S = 1.5


def list_reception_buyers() -> list[str]:
    """枚举接待中心 ReceptionListView 下所有 TreeItem 的 name(= buyer 昵称)。
    返回 [] 表示没找到接待中心或列表空。"""
    try:
        import uiautomation as auto
    except Exception:
        return []
    out: list[str] = []
    try:
        for w in auto.GetRootControl().GetChildren():
            try:
                title = w.Name or ""
            except Exception:
                continue
            if "接待中心" not in title:
                continue
            # 在该窗口的 UIA 树里找所有 TreeItemControl
            _walk_collect_treeitems(w, out, max_depth=22)
            break
    except Exception:
        pass
    # 去重保序(同一个 buyer 在分组列表里可能出现多次)
    seen, dedup = set(), []
    for n in out:
        if n and n not in seen:
            seen.add(n)
            dedup.append(n)
    return dedup


def _walk_collect_treeitems(node, out: list[str], depth: int = 0, max_depth: int = 22):
    if depth >= max_depth:
        return
    try:
        ct = node.ControlTypeName
        if ct == "TreeItemControl":
            name = (node.Name or "").strip()
            if name:
                out.append(name)
            return       # TreeItem 通常无 buyer 子 TreeItem,不再下钻
        for c in node.GetChildren():
            _walk_collect_treeitems(c, out, depth + 1, max_depth)
    except Exception:
        pass


class ReceptionScanner(QThread):
    """周期遍历接待列表,把未激活 buyer 的消息"喂"给 ChatViewPoller。"""

    scanned = Signal(int, int)        # (total, switched) — 一轮统计
    error = Signal(str)

    def __init__(self, store, shop: str, parent=None):
        super().__init__(parent)
        self.store = store
        self.shop = shop
        self._running = True

    def stop(self):
        self._running = False
        self.wait(3000)

    def run(self):
        # 启动后等 5s,让 sidebar 先稳定
        for _ in range(50):
            if not self._running: return
            self.msleep(100)
        while self._running:
            try:
                self._scan_once()
            except Exception as e:
                self.error.emit(f"{type(e).__name__}: {e}")
                print(f"[scanner] err: {e}", file=sys.stderr)
            # 等下一轮(支持快速 stop)
            for _ in range(SCAN_INTERVAL_S * 10):
                if not self._running: return
                self.msleep(100)

    def _scan_once(self):
        buyers = list_reception_buyers()
        if not buyers:
            return
        switched = 0
        # 跟 send_text 共享同一把锁,scanner 切对话时 send_text 等
        from qn_outbound_uia import (
            SEND_LOCK, _click_buyer_in_list, find_chatview, chatview_active_buyer,
        )

        # 记录扫描前 ChatView 激活的 buyer,扫完恢复(避免打断用户聊天)
        original_active = None
        try:
            cv = find_chatview()
            if cv:
                original_active = chatview_active_buyer(cv)
        except Exception:
            pass

        for buyer in buyers:
            if not self._running:
                return
            # 检查 store 里这 buyer 最近活动时间
            try:
                state = self.store.session_state(shop=self.shop, buyer=buyer)
                last_seen = int(state.get("last_seen") or 0)
            except Exception:
                last_seen = 0
            if last_seen and time.time() - last_seen < SKIP_IF_ACTIVE_S:
                continue
            # 切对话扫一次
            with SEND_LOCK:
                if not _click_buyer_in_list(buyer):
                    continue
                # 等 poller 抓
                t0 = time.time()
                while time.time() - t0 < DWELL_AFTER_SWITCH_S:
                    if not self._running: return
                    self.msleep(100)
            switched += 1

        # 恢复原激活 buyer(尽量不打断用户)
        if switched and original_active:
            try:
                with SEND_LOCK:
                    _click_buyer_in_list(original_active)
            except Exception:
                pass

        if switched:
            print(f"[scanner] 扫完一轮: 接待列表 {len(buyers)} 个,切对话扫了 {switched} 个,"
                   f"已恢复 → {original_active!r}", file=sys.stderr)
        self.scanned.emit(len(buyers), switched)
