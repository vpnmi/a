# -*- coding: utf-8 -*-
"""
数据看板调度器：
  - Scheduler Tick（每分钟扫一次）：
      · 回收崩溃客户端留下的过期任务锁
      · 对每个活跃店铺（7 天内访问过），若最近 4 小时没同步成功且队列里没有 pending 任务
        → 入队一条 P2 增量任务（追补漏）
      · 首次冷启动的店铺（backfill_pending=1）→ 入队 P1 回填任务（orders/sales 90 次 + stocks + funnel 90 次）
      · 到达 4 定点（06:00/12:00/18:00/23:30 ± 店铺哈希偏移）→ 入队 P2 常规任务
      · 每日 03:00 ± 30min 一次 → 入队清理任务
  - Worker Pool（5 条线程）：
      · 持续 claim_next_task → 执行 ETL → complete 或 retry
  - 失败重试：按 429 / 5xx / 4xx 三种类型分别退避

启动：api_server 启动时调用 start_scheduler() 一次即可。
"""
from __future__ import annotations

import datetime
import hashlib
import threading
import time
import traceback

try:
    import wb_api
except ImportError:
    from wb import wb_api

try:
    import wb_dashboard_db as ddb
except ImportError:
    from wb import wb_dashboard_db as ddb


NUM_WORKERS = 5

# 失败类型退避（秒）
RETRY_DELAYS_429 = [60, 300, 900]
RETRY_DELAYS_5XX = [300, 900, 3600]
RETRY_DELAY_AUTH = 86400  # 24 小时
MAX_RETRIES_AUTH = 5      # Auth 失败最多 5 次（5 天后彻底放弃）

# 任务年龄硬上限：超过这个时间未完成，强制 FAIL（防 DB 瞬断导致 retry_count 无法递增的死循环）
TASK_HARD_TIMEOUT_HOURS = 24

# 启动后的自检窗口
STARTUP_STALE_HOURS = 4

# 回填覆盖天数
BACKFILL_DAYS = 90

_started = False
_start_lock = threading.Lock()


# ============================================================
# 辅助
# ============================================================

class _RateLimitError(Exception):
    pass


class _AuthError(Exception):
    pass


def _now() -> datetime.datetime:
    return datetime.datetime.now()


def _today_str() -> str:
    return _now().strftime("%Y-%m-%d")


def _yesterday_str() -> str:
    return (_now() - datetime.timedelta(days=1)).strftime("%Y-%m-%d")


def _hash_offset_sec(seller_sid: str, modulo: int = 3600) -> int:
    """稳定偏移：同一店铺每次算出来的 tick 都在同一时刻。"""
    h = int(hashlib.sha1((seller_sid or "").encode("utf-8")).hexdigest(), 16)
    return h % modulo


def _slot_times_today(seller_sid: str, day: datetime.date) -> list[datetime.datetime]:
    """该店铺当天 4 个 tick 时刻（含哈希偏移）。"""
    offset = _hash_offset_sec(seller_sid)
    base = datetime.datetime.combine(day, datetime.time())
    out = []
    for h, m in ddb.SCHEDULED_SLOTS:
        t = base.replace(hour=h, minute=m, second=0, microsecond=0) + datetime.timedelta(seconds=offset)
        out.append(t)
    return out


def _classify_error(result: dict) -> str:
    """按 http_status 分类错误：'rate_limit' / 'auth' / 'other'。"""
    status = result.get("http_status")
    try:
        code = int(status) if status is not None else None
    except (TypeError, ValueError):
        code = None
    if code == 429:
        return "rate_limit"
    if code and 400 <= code < 500 and code not in (408, 409, 429):
        return "auth"
    return "other"


def _compute_max_date(rows: list, key: str) -> str | None:
    """返回 rows 中 row[key] 的最大值字符串。空返回 None。"""
    m = None
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        v = r.get(key)
        if not v:
            continue
        if m is None or str(v) > m:
            m = str(v)
    return m


# ============================================================
# ETL（单次 endpoint 拉取）
# ============================================================

def _etl_orders(sid: str, token: str) -> None:
    log = ddb.get_fetch_log(sid, "orders") or {}
    cursor = log.get("last_change_cursor")
    if not cursor:
        # 首次：回填起点
        cursor = (datetime.date.today() - datetime.timedelta(days=BACKFILL_DAYS)).strftime("%Y-%m-%d")
    r = wb_api.get_statistics_orders(token, cursor)
    if not r.get("success"):
        cls = _classify_error(r)
        err = r.get("error") or "orders 失败"
        if cls == "rate_limit":
            raise _RateLimitError(err)
        if cls == "auth":
            raise _AuthError(err)
        raise Exception(err)
    rows = r.get("data") or []
    n = ddb.upsert_orders(sid, rows)
    new_cursor = _compute_max_date(rows, "lastChangeDate") or cursor
    ddb.update_fetch_log_success(sid, "orders", new_cursor)
    print(f"[dashboard etl] orders sid={sid} rows={len(rows)} upserted={n} cursor={new_cursor}", flush=True)


def _etl_sales(sid: str, token: str) -> None:
    log = ddb.get_fetch_log(sid, "sales") or {}
    cursor = log.get("last_change_cursor")
    if not cursor:
        cursor = (datetime.date.today() - datetime.timedelta(days=BACKFILL_DAYS)).strftime("%Y-%m-%d")
    r = wb_api.get_statistics_sales(token, cursor)
    if not r.get("success"):
        cls = _classify_error(r)
        err = r.get("error") or "sales 失败"
        if cls == "rate_limit":
            raise _RateLimitError(err)
        if cls == "auth":
            raise _AuthError(err)
        raise Exception(err)
    rows = r.get("data") or []
    n = ddb.upsert_sales(sid, rows)
    new_cursor = _compute_max_date(rows, "lastChangeDate") or cursor
    ddb.update_fetch_log_success(sid, "sales", new_cursor)
    print(f"[dashboard etl] sales sid={sid} rows={len(rows)} upserted={n} cursor={new_cursor}", flush=True)


def _etl_stocks(sid: str, token: str) -> None:
    today = _today_str()
    r = wb_api.get_statistics_stocks(token, today)
    if not r.get("success"):
        cls = _classify_error(r)
        err = r.get("error") or "stocks 失败"
        if cls == "rate_limit":
            raise _RateLimitError(err)
        if cls == "auth":
            raise _AuthError(err)
        raise Exception(err)
    rows = r.get("data") or []
    n = ddb.replace_stocks(sid, rows)
    ddb.update_fetch_log_success(sid, "stocks", today)
    print(f"[dashboard etl] stocks sid={sid} rows={len(rows)} replaced={n}", flush=True)


def _etl_funnel_daily(sid: str, token: str, date_str: str) -> None:
    r = wb_api.get_sales_funnel_analytics(
        token,
        selected_start=date_str,
        selected_end=date_str,
        order_by_field="orderSum",
        order_by_mode="desc",
        limit=1000,
        offset=0,
        skip_deleted_nm=True,
    )
    if not r.get("success"):
        cls = _classify_error(r)
        err = r.get("error") or "funnel 失败"
        if cls == "rate_limit":
            raise _RateLimitError(err)
        if cls == "auth":
            raise _AuthError(err)
        raise Exception(err)
    data = r.get("data") if isinstance(r.get("data"), dict) else {}
    products = data.get("products") if isinstance(data.get("products"), list) else []
    n = ddb.upsert_funnel_daily(sid, date_str, products)
    ddb.update_fetch_log_success(sid, "funnel_daily", date_str)
    print(f"[dashboard etl] funnel sid={sid} date={date_str} products={len(products)} upserted={n}", flush=True)


# ============================================================
# 任务执行器
# ============================================================

def _execute_task(task: dict) -> None:
    sid = task["seller_sid"]
    endpoint = task["endpoint"]
    payload = task.get("payload") or {}
    retry_count = int(task.get("retry_count") or 0)
    task_id = task["id"]

    # 防卡死：任务年龄超过硬上限 → 强制 FAIL（不再尝试）
    created = task.get("created_at")
    if created and isinstance(created, datetime.datetime):
        age_h = (datetime.datetime.now() - created).total_seconds() / 3600.0
        if age_h > TASK_HARD_TIMEOUT_HOURS:
            ddb.retry_or_fail_task(task_id, f"超过 {TASK_HARD_TIMEOUT_HOURS}h 仍未完成，强制放弃", 0, max_retries=0)
            ddb.update_fetch_log_error(sid, endpoint, f"任务超龄 {age_h:.1f}h")
            print(f"[dashboard worker] 强制 FAIL（超龄）sid={sid} ep={endpoint} task={task_id} age={age_h:.1f}h", flush=True)
            return

    # 店铺已被标 unavailable → 直接 FAIL，不浪费 WB 调用
    if ddb.is_shop_unavailable(sid):
        ddb.retry_or_fail_task(task_id, "店铺已标记为不可用", 0, max_retries=0)
        print(f"[dashboard worker] 跳过（店铺不可用）sid={sid} ep={endpoint}", flush=True)
        return

    # 取 token
    _uid, token = ddb.get_any_token_for_sid(sid)
    if not token:
        ddb.mark_shop_unavailable(sid, "未找到该店铺的 WB API Token")
        ddb.retry_or_fail_task(task_id, "Token 未配置", RETRY_DELAY_AUTH, max_retries=MAX_RETRIES_AUTH)
        ddb.update_fetch_log_error(sid, endpoint, "Token 未配置")
        return

    try:
        if endpoint == "orders":
            _etl_orders(sid, token)
        elif endpoint == "sales":
            _etl_sales(sid, token)
        elif endpoint == "stocks":
            _etl_stocks(sid, token)
        elif endpoint == "funnel_daily":
            date_str = payload.get("date") or _yesterday_str()
            _etl_funnel_daily(sid, token, date_str)
        else:
            raise Exception(f"未知 endpoint: {endpoint}")
        ddb.complete_task(task["id"])
    except _RateLimitError as e:
        delay = RETRY_DELAYS_429[min(retry_count, len(RETRY_DELAYS_429) - 1)]
        ddb.retry_or_fail_task(task["id"], f"[429] {e}", delay, max_retries=3)
        ddb.update_fetch_log_error(sid, endpoint, f"[429] {e}")
        print(f"[dashboard worker] 429 sid={sid} ep={endpoint} retry_in={delay}s", flush=True)
    except _AuthError as e:
        ddb.mark_shop_unavailable(sid, str(e))
        ddb.retry_or_fail_task(task_id, f"[auth] {e}", RETRY_DELAY_AUTH, max_retries=MAX_RETRIES_AUTH)
        ddb.update_fetch_log_error(sid, endpoint, f"[auth] {e}")
        print(f"[dashboard worker] auth fail sid={sid} ep={endpoint}", flush=True)
    except Exception as e:
        msg = f"{type(e).__name__}: {e}"
        delay = RETRY_DELAYS_5XX[min(retry_count, len(RETRY_DELAYS_5XX) - 1)]
        ddb.retry_or_fail_task(task["id"], msg, delay, max_retries=3)
        ddb.update_fetch_log_error(sid, endpoint, msg[:500])
        print(f"[dashboard worker] err sid={sid} ep={endpoint} retry_in={delay}s err={msg[:200]}", flush=True)
        traceback.print_exc()


# ============================================================
# Worker 线程
# ============================================================

def _worker_loop(worker_no: int) -> None:
    client_id = ddb.get_client_id() + f":w{worker_no}"
    print(f"[dashboard worker#{worker_no}] 启动 client={client_id[:12]}...", flush=True)
    while True:
        try:
            task = ddb.claim_next_task(client_id)
            if not task:
                time.sleep(5)
                continue
            _execute_task(task)
        except Exception as e:
            print(f"[dashboard worker#{worker_no}] loop err: {e}", flush=True)
            traceback.print_exc()
            time.sleep(3)


# ============================================================
# 任务生成（Tick）
# ============================================================

def enqueue_backfill_for_shop(sid: str) -> int:
    """新店铺冷启动：P1 优先级回填 90 天。返回入队任务数。多客户端调用安全（dedup_key 去重）。"""
    now = _now()
    today = datetime.date.today()
    count = 0

    # orders/sales/stocks 各一次（cursor 自动跑 90 天）；dedup_key 一次性
    for ep in ("orders", "sales", "stocks"):
        dk = f"backfill:{sid}:{ep}"
        tid = ddb.enqueue_task(sid, ep, ddb.TASK_PRIORITY_MANUAL, now, dedup_key=dk)
        if tid:
            count += 1

    # funnel_daily 每日一次 × 90 天，每天一个独立 dedup_key
    for i in range(1, BACKFILL_DAYS + 1):
        d = (today - datetime.timedelta(days=i)).strftime("%Y-%m-%d")
        dk = f"backfill:{sid}:funnel_daily:{d}"
        tid = ddb.enqueue_task(
            sid, "funnel_daily", ddb.TASK_PRIORITY_BACKFILL,
            now + datetime.timedelta(seconds=i),
            payload={"date": d},
            dedup_key=dk,
        )
        if tid:
            count += 1

    if count:
        print(f"[dashboard scheduler] 回填入队 sid={sid} tasks={count}", flush=True)
    return count


def enqueue_manual_refresh(sid: str) -> int:
    """
    用户手动刷新：P1 插队 4 个任务（含今日 funnel）。
    dedup_key 用"分钟桶"，同一分钟内多次点击不会重复入队（前端也会拦）。
    """
    now = _now()
    bucket = now.strftime("%Y%m%d-%H%M")
    count = 0
    for ep in ("orders", "sales", "stocks"):
        dk = f"manual:{sid}:{ep}:{bucket}"
        tid = ddb.enqueue_task(sid, ep, ddb.TASK_PRIORITY_MANUAL, now, dedup_key=dk)
        if tid:
            count += 1
    today = _today_str()
    dk = f"manual:{sid}:funnel_daily:{today}:{bucket}"
    tid = ddb.enqueue_task(
        sid, "funnel_daily", ddb.TASK_PRIORITY_MANUAL, now,
        payload={"date": today}, dedup_key=dk,
    )
    if tid:
        count += 1
    return count


def _tick_for_shop(sid: str, backfill_pending: bool) -> None:
    now = _now()

    if backfill_pending:
        enqueue_backfill_for_shop(sid)
        ddb.clear_backfill_pending(sid)
        return

    # 启动自检：last_success_at > 4h 前 or 从未成功 → 补一次增量
    # dedup_key 用"小时桶" → 同一小时内多客户端只入 1 个补漏任务
    hour_bucket = now.strftime("%Y%m%d-%H")
    for ep in ("orders", "sales", "stocks"):
        log = ddb.get_fetch_log(sid, ep) or {}
        last = log.get("last_success_at")
        needs = (last is None) or (isinstance(last, datetime.datetime) and now - last > datetime.timedelta(hours=STARTUP_STALE_HOURS))
        if needs:
            dk = f"catchup:{sid}:{ep}:{hour_bucket}"
            ddb.enqueue_task(sid, ep, ddb.TASK_PRIORITY_NORMAL, now, dedup_key=dk)

    # 4 定点：本轮 tick 落在 [slot_time, slot_time+70s] 内
    # dedup_key 用"日期 + 时刻"，N 个客户端同一分钟扫到同一 slot 只入 1 个
    today_slots = _slot_times_today(sid, now.date())
    yesterday_slots = _slot_times_today(sid, now.date() - datetime.timedelta(days=1))
    all_slots = sorted(yesterday_slots + today_slots)
    for slot_time in all_slots:
        if 0 <= (now - slot_time).total_seconds() <= 70:
            slot_tag = slot_time.strftime("%Y%m%d-%H%M")
            for ep in ("orders", "sales", "stocks"):
                dk = f"tick:{sid}:{ep}:{slot_tag}"
                ddb.enqueue_task(sid, ep, ddb.TASK_PRIORITY_NORMAL, now, dedup_key=dk)
            funnel_date = (now - datetime.timedelta(days=1)).strftime("%Y-%m-%d") if slot_time.hour < 12 else now.strftime("%Y-%m-%d")
            dk_f = f"tick:{sid}:funnel_daily:{slot_tag}:{funnel_date}"
            ddb.enqueue_task(
                sid, "funnel_daily", ddb.TASK_PRIORITY_NORMAL, now,
                payload={"date": funnel_date}, dedup_key=dk_f,
            )
            print(f"[dashboard scheduler] tick sid={sid} slot={slot_time.strftime('%H:%M')}", flush=True)


def _daily_cleanup_if_due() -> None:
    """每天 03:00~03:10 之间跑一次清理（幂等：90 天前数据删光 + 任务队列清旧）。"""
    now = _now()
    if not (now.hour == 3 and now.minute < 10):
        return
    # 用一张 marker 行避免多客户端同时清理
    conn = ddb._get_conn()
    if not conn:
        return
    today = now.date()
    marker_key = f"cleanup_{today.isoformat()}"
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT IGNORE INTO `{ddb.TBL_FETCH_LOG}`
                  (`seller_sid`,`endpoint`,`updated_at`)
                VALUES (%s, %s, %s)
                """,
                ("__CLEANUP_MARKER__", marker_key, now),
            )
            affected = cur.rowcount
        conn.commit()
        if affected == 1:
            stats = ddb.cleanup_expired()
            print(f"[dashboard scheduler] daily cleanup done: {stats}", flush=True)
    except Exception as e:
        print(f"[dashboard scheduler] cleanup: {e}", flush=True)
    finally:
        try:
            conn.close()
        except Exception:
            pass


_last_resync_ts = 0.0


def _scheduler_loop() -> None:
    global _last_resync_ts
    print("[dashboard scheduler] 启动", flush=True)
    while True:
        try:
            ddb.ensure_schema()
            # 每 5 分钟再扫一次 wb_user_shops，新绑的店铺 5 分钟内纳入管辖
            now_ts = time.time()
            if now_ts - _last_resync_ts > 300:
                try:
                    added = ddb.register_all_user_shops(0, include_all=True)
                    if added:
                        print(f"[dashboard scheduler] 系统级重扫: +{added} 新店铺纳入同步", flush=True)
                except Exception as e_reg:
                    print(f"[dashboard scheduler] 重扫失败: {e_reg}", flush=True)
                _last_resync_ts = now_ts

            shops = ddb.list_active_shops()
            for s in shops:
                _tick_for_shop(s["seller_sid"], bool(s.get("backfill_pending")))
            _daily_cleanup_if_due()
        except Exception as e:
            print(f"[dashboard scheduler] loop err: {e}", flush=True)
            traceback.print_exc()
        time.sleep(60)


# ============================================================
# 启动入口
# ============================================================

def start_scheduler() -> bool:
    """在 api_server 启动时调用一次；重复调用无效果。"""
    global _started
    with _start_lock:
        if _started:
            return True
        # Scheduler thread
        t = threading.Thread(target=_scheduler_loop, name="dashboard-scheduler", daemon=True)
        t.start()
        # Worker pool
        for i in range(NUM_WORKERS):
            wt = threading.Thread(target=_worker_loop, args=(i + 1,), name=f"dashboard-worker-{i+1}", daemon=True)
            wt.start()
        _started = True
        print(f"[dashboard scheduler] 已启动：1 scheduler + {NUM_WORKERS} workers", flush=True)
        return True
