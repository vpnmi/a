# -*- coding: utf-8 -*-
"""
网页「采集wb」运行时：每用户一个 worker 线程 + 日志环形缓冲 + 暂停旗标。

- 任务持久化在 wb_collect_tasks（wb_db.py）
- worker 在自己线程内用 WbCookieScope 套上该用户的 Cookie，再调用 v18/search 与 card.json
- 日志只放内存（不写库），重启清空；前端通过 since 游标增量拉取
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Optional


# 每用户日志最多保留 1500 行，足以前端滚动查看；超过则按 FIFO 丢弃
_LOG_MAX = 1500


class _UserState:
    __slots__ = (
        "uid",
        "lock",
        "log",
        "log_seq",
        "paused",
        "thread",
        "current_task_id",
        "stop_after_task",
    )

    def __init__(self, uid: int):
        self.uid = uid
        self.lock = threading.Lock()
        self.log: deque[tuple[int, float, str]] = deque(maxlen=_LOG_MAX)
        self.log_seq = 0
        self.paused = False
        self.thread: Optional[threading.Thread] = None
        self.current_task_id: Optional[int] = None
        self.stop_after_task = False


_global_lock = threading.Lock()
_user_states: dict[int, _UserState] = {}


def _get_state(uid: int) -> _UserState:
    with _global_lock:
        st = _user_states.get(int(uid))
        if st is None:
            st = _UserState(int(uid))
            _user_states[int(uid)] = st
        return st


# ──────── 日志 ────────

def _append_log(uid: int, msg: str) -> None:
    if not msg:
        return
    st = _get_state(uid)
    line = str(msg)
    with st.lock:
        st.log_seq += 1
        st.log.append((st.log_seq, time.time(), line))
    print(f"[wb-collect uid={uid}] {line}", flush=True)


def get_log_since(uid: int, since_seq: int = 0, *, limit: int = 500) -> tuple[list[dict], int]:
    """返回 (lines, latest_seq)；lines 内 seq 严格递增。"""
    st = _get_state(uid)
    out: list[dict] = []
    with st.lock:
        latest = st.log_seq
        snap = list(st.log)
    for seq, ts, msg in snap:
        if seq <= int(since_seq or 0):
            continue
        out.append({"seq": int(seq), "ts": float(ts), "msg": msg})
        if len(out) >= int(limit or 500):
            break
    return out, int(latest)


def clear_log(uid: int) -> None:
    st = _get_state(uid)
    with st.lock:
        st.log.clear()
        # 不重置 seq，前端 since 仍可继续工作


# ──────── worker 控制 ────────

def is_running(uid: int) -> bool:
    st = _get_state(uid)
    t = st.thread
    return bool(t and t.is_alive())


def is_paused(uid: int) -> bool:
    return bool(_get_state(uid).paused)


def get_runtime_meta(uid: int) -> dict:
    st = _get_state(uid)
    return {
        "running": is_running(uid),
        "paused": st.paused,
        "current_task_id": st.current_task_id,
    }


def set_paused(uid: int, paused: bool) -> None:
    st = _get_state(uid)
    st.paused = bool(paused)
    _append_log(uid, "已暂停（当前 nm 完成后停住）" if paused else "已恢复采集")


def request_stop(uid: int) -> None:
    """请求 worker 在当前任务完成后退出（不强杀）。"""
    st = _get_state(uid)
    st.stop_after_task = True


def start_worker_if_needed(uid: int) -> bool:
    """若 worker 未在跑，则启动；返回是否新启动。"""
    st = _get_state(uid)
    with _global_lock:
        if st.thread and st.thread.is_alive():
            return False
        st.stop_after_task = False
        st.paused = False
        t = threading.Thread(
            target=_worker_main, args=(int(uid),), daemon=True, name=f"wb-collect-uid{uid}"
        )
        st.thread = t
    t.start()
    return True


# ──────── worker 主循环 ────────

def _wait_while_paused(uid: int) -> None:
    """暂停时阻塞当前 worker，但每 0.5s 检查一次以便能被 stop_after_task 中断。"""
    st = _get_state(uid)
    while st.paused and not st.stop_after_task:
        time.sleep(0.5)


def _worker_main(uid: int) -> None:
    import wb_db
    import wb_auth_db
    from config import WbCookieScope
    from services.detail_card_worker import detail_card_worker_result
    from wb_v4_http import collect_search_nm_ids_pages

    st = _get_state(uid)
    _append_log(uid, "采集 worker 启动")
    idle_loops = 0
    try:
        while not st.stop_after_task:
            _wait_while_paused(uid)
            if st.stop_after_task:
                break
            task = wb_db.wb_collect_task_pop_next(uid)
            if task is None:
                idle_loops += 1
                # 连续 6 轮（约 6s）无队列则退出，下次入队再启
                if idle_loops >= 6:
                    break
                time.sleep(1.0)
                continue
            idle_loops = 0
            st.current_task_id = int(task["id"])
            try:
                _process_task(uid, task)
            except Exception as e:
                _append_log(uid, f"任务 #{task['id']} 异常：{e}")
                wb_db.wb_collect_task_finish(int(task["id"]), "error", error=str(e))
            finally:
                st.current_task_id = None
    finally:
        _append_log(uid, "采集 worker 退出")
        st.current_task_id = None


def _process_task(uid: int, task: dict) -> None:
    import wb_db
    import wb_auth_db
    from config import WbCookieScope
    from services.detail_card_worker import detail_card_worker_result
    from wb_v4_http import collect_search_nm_ids_pages

    tid = int(task["id"])
    kind = str(task.get("kind") or "search")
    page_url = str(task.get("page_url") or "")
    max_pages = int(task.get("max_pages") or 2)
    keyword = str(task.get("keyword") or "") or page_url[:60] or f"nm_list#{tid}"

    cookie = wb_auth_db.get_user_wb_cookie(uid)
    n_pairs = len([x for x in (cookie or "").split(";") if "=" in x.strip()])
    _append_log(
        uid,
        f"── 任务 #{tid} 开始：{keyword} · 页数 {max_pages} · "
        f"Cookie={'有' if n_pairs else '无'}（{n_pairs} 键）──",
    )

    nm_ids: list[int] = []
    nm_count = 0
    saved = 0
    processed = 0

    with WbCookieScope(cookie):
        if kind == "nm_list":
            for x in (task.get("nm_ids") or []):
                try:
                    n = int(x)
                except (TypeError, ValueError):
                    continue
                if n > 0:
                    nm_ids.append(n)
        else:
            _append_log(uid, f"列表阶段：拉取 v18/search 共 {max_pages} 页…")
            try:
                got, note = collect_search_nm_ids_pages(
                    page_url,
                    max_pages=max_pages,
                    timeout_per_page=22.0,
                    log=lambda m, _u=uid: _append_log(_u, m),
                )
                nm_ids = list(got or [])
                if note:
                    _append_log(uid, f"列表阶段说明：{note}")
            except Exception as e:
                wb_db.wb_collect_task_finish(tid, "error", error=f"列表失败：{e}")
                _append_log(uid, f"列表失败：{e}")
                return

        nm_count = len(nm_ids)
        wb_db.wb_collect_task_update_progress(tid, nm_count=nm_count)
        _append_log(uid, f"列表阶段完成：累计 {nm_count} 个 nm；进入详情阶段")

        st = _get_state(uid)
        for i, nm in enumerate(nm_ids, start=1):
            _wait_while_paused(uid)
            if st.stop_after_task:
                _append_log(uid, "收到停止请求，跳出当前任务")
                break
            try:
                res = detail_card_worker_result(
                    str(nm),
                    True,
                    auth_user_id=int(uid),
                    source_platform="wb",
                    collect_entry_type="web_collect_wb",
                    collect_entry_value=keyword[:120],
                )
                action = str(res.get("action") or "")
                if action == "saved":
                    saved += 1
                    title = (res.get("log_lines") or {}).get("title") or ""
                    _append_log(
                        uid, f"[{i}/{nm_count}] nm={nm} 入库：{(title or '')[:60]}"
                    )
                elif action == "skip_no_price":
                    _append_log(uid, f"[{i}/{nm_count}] nm={nm} 跳过：无可用价格")
                else:
                    snippet = (res.get("snippet") or res.get("err") or action or "未知")
                    _append_log(uid, f"[{i}/{nm_count}] nm={nm} {action}：{snippet}")
            except Exception as e:
                _append_log(uid, f"[{i}/{nm_count}] nm={nm} 异常：{e}")
            processed += 1
            if processed % 5 == 0 or processed == nm_count:
                wb_db.wb_collect_task_update_progress(
                    tid, processed_count=processed, saved_count=saved
                )

    final_status = "done"
    err = ""
    if processed < nm_count and _get_state(uid).stop_after_task:
        final_status = "cancelled"
        err = "用户停止"
    wb_db.wb_collect_task_finish(
        tid,
        final_status,
        error=err,
        nm_count=nm_count,
        processed_count=processed,
        saved_count=saved,
    )
    _append_log(
        uid,
        f"── 任务 #{tid} 完成：{final_status} · nm={nm_count} 处理={processed} 入库={saved} ──",
    )
