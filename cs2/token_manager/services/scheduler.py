"""Background scheduler: auto re-test dead tokens, recover cooldown tokens."""
import asyncio
from datetime import datetime
from apscheduler.schedulers.background import BackgroundScheduler
from database import SessionLocal


scheduler = BackgroundScheduler(timezone="Asia/Shanghai")


def get_settings(db) -> dict:
    from models import Setting
    rows = db.query(Setting).all()
    return {r.key: r.value for r in rows}


def recover_cooldown_tokens():
    """Recover tokens whose cooldown period has expired."""
    from models import Token
    from services.sync import write_back_to_files
    db = SessionLocal()
    try:
        now = datetime.utcnow()
        tokens = db.query(Token).filter(
            Token.status == "cooldown",
            Token.cooldown_until != None,
            Token.cooldown_until <= now
        ).all()
        for t in tokens:
            t.status = "active"
            t.cooldown_until = None
            t.updated_at = now
        if tokens:
            db.commit()
            write_back_to_files(db)
    finally:
        db.close()


def retest_dead_tokens():
    """Re-test dead tokens; restore to active if they pass."""
    from models import Token
    db = SessionLocal()
    try:
        settings = get_settings(db)
        retest_enabled = settings.get("auto_retest_dead", "true").lower() == "true"
        if not retest_enabled:
            return
        model = settings.get("retest_model", "gpt-4o-mini")
        dead_tokens = db.query(Token).filter(Token.status == "dead").limit(20).all()
        for token_obj in dead_tokens:
            from services.health import test_token, update_token_after_test
            result = asyncio.run(test_token(token_obj.raw_token, model))
            result["model"] = model
            update_token_after_test(db, token_obj, result, settings)
    finally:
        db.close()


def reset_daily_quotas():
    """Reset daily quota counts at midnight CST."""
    from models import TokenQuota
    from datetime import timezone, timedelta
    db = SessionLocal()
    try:
        today = (datetime.now(timezone(timedelta(hours=8)))).strftime("%Y-%m-%d")
        # Mark yesterday's quota records as exhausted=False (cleanup old dates)
        old = db.query(TokenQuota).filter(TokenQuota.date != today).all()
        for q in old:
            db.delete(q)
        db.commit()
        print(f"[Scheduler] 配额计数已重置 ({today})", flush=True)
    finally:
        db.close()


_last_main_pid: int | None = None


def gemini_watchdog():
    """看门狗：保证 gemini-api 主进程活着；进程换 PID 时自动把所有 token 重灌进池。"""
    global _last_main_pid
    from services.gemini_process import ensure_main_api, sync_all_tokens, _main_proc, _wait_ready, MAIN_PORT, EXTERNAL_GEMINI

    proc = ensure_main_api()
    if EXTERNAL_GEMINI:
        return

    cur_pid = proc.pid if proc is not None else None
    if cur_pid is None:
        # 端口被占但没句柄（adopted）：仅做健康检查，不动 token
        if not _wait_ready(timeout=3):
            print(f"[Watchdog] gemini-api at :{MAIN_PORT} unreachable, no handle to restart", flush=True)
        return

    if _last_main_pid != cur_pid:
        # 第一次启动 或 进程换 PID（说明子进程死过又被拉起）→ 重新灌 token
        print(f"[Watchdog] gemini-api pid changed {_last_main_pid} → {cur_pid}, resyncing tokens", flush=True)
        db = SessionLocal()
        try:
            result = sync_all_tokens(db)
            print(f"[Watchdog] resync result: {result}", flush=True)
        except Exception as e:
            print(f"[Watchdog] resync error: {e}", flush=True)
        finally:
            db.close()
        _last_main_pid = cur_pid


def reconcile_gemini_pool():
    """对账：池 vs DB 双向核对，多删少加。彻底根除孤儿/缺失漂移。"""
    from services.gemini_process import _http, _post_account
    from models import Token

    db = SessionLocal()
    try:
        # 1. 拉池里现有 account 列表
        status, resp = _http("GET", "/admin/accounts")
        if status != 200 or not isinstance(resp, dict):
            return
        pool_accounts = resp.get("data") or []
        pool_ids = {str(a.get("id")) for a in pool_accounts if a.get("id") is not None}

        # 2. 拉 DB 里 Gemini token
        db_tokens = db.query(Token).filter(Token.provider == "gemini").all()
        db_ids = {str(t.id) for t in db_tokens}
        db_by_id = {str(t.id): t for t in db_tokens}

        # 3. 池有 / DB 没有 → 孤儿，删
        orphans = pool_ids - db_ids
        for oid in orphans:
            code, _ = _http("DELETE", f"/admin/accounts/{oid}")
            print(f"[Reconcile] removed orphan id={oid} from pool, code={code}", flush=True)

        # 4. DB 有 status=running / 池没有 → 缺失，灌进去
        missing = []
        for tid in db_ids - pool_ids:
            t = db_by_id[tid]
            if t.gemini_status == "running" and t.psid and t.psidts:
                code, _ = _post_account(t)
                missing.append((tid, code))
        if missing:
            print(f"[Reconcile] re-injected missing tokens: {missing}", flush=True)

        if orphans or missing:
            print(f"[Reconcile] done · orphans_removed={len(orphans)} · re_injected={len(missing)} · pool={len(pool_ids)} · db={len(db_ids)}", flush=True)
    except Exception as e:
        print(f"[Reconcile] error: {e}", flush=True)
    finally:
        db.close()


def auto_start_gemini_instances():
    """启动时一次：拉起 gemini-api + 灌入 token + 对账一次。"""
    gemini_watchdog()
    reconcile_gemini_pool()


def start_scheduler():
    auto_start_gemini_instances()
    scheduler.add_job(recover_cooldown_tokens, "interval", minutes=5, id="recover_cooldown")
    scheduler.add_job(retest_dead_tokens, "interval", hours=2, id="retest_dead")
    scheduler.add_job(reset_daily_quotas, "cron", hour=0, minute=1, id="reset_quotas", timezone="Asia/Shanghai")
    # 看门狗 30 秒一次：进程死了拉起来，PID 变了重灌 token
    scheduler.add_job(gemini_watchdog, "interval", seconds=30, id="gemini_watchdog", max_instances=1, coalesce=True)
    # 对账 5 分钟一次：池 vs DB 双向核对，孤儿删掉，缺失补回
    scheduler.add_job(reconcile_gemini_pool, "interval", minutes=5, id="reconcile_gemini", max_instances=1, coalesce=True)
    scheduler.start()


def stop_scheduler():
    scheduler.shutdown()
