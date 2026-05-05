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


def check_gemini_processes():
    """Periodically check Gemini Go process health."""
    from services.gemini_process import cleanup_dead_processes
    db = SessionLocal()
    try:
        cleanup_dead_processes(db)
    finally:
        db.close()


def auto_start_gemini_instances():
    """Re-start Gemini instances that were running before the service restarted."""
    from models import Token
    from services.gemini_process import start_instance, _processes
    db = SessionLocal()
    try:
        tokens = db.query(Token).filter(
            Token.provider == "gemini",
            Token.gemini_status.in_(["running", "error"]),
            Token.gemini_port != None,
        ).all()
        if not tokens:
            return
        print(f"[Scheduler] 自动恢复 {len(tokens)} 个 Gemini 实例...", flush=True)
        for t in tokens:
            t.gemini_pid = None
            t.gemini_status = "stopped"
        db.commit()
        for t in tokens:
            result = start_instance(db, t.id)
            if result.get("ok"):
                print(f"[Scheduler] Gemini 实例 {t.display_token} 已恢复 (port={result['port']})", flush=True)
            else:
                print(f"[Scheduler] Gemini 实例 {t.display_token} 恢复失败: {result.get('error')}", flush=True)
    finally:
        db.close()


def start_scheduler():
    auto_start_gemini_instances()
    scheduler.add_job(recover_cooldown_tokens, "interval", minutes=5, id="recover_cooldown")
    scheduler.add_job(retest_dead_tokens, "interval", hours=2, id="retest_dead")
    scheduler.add_job(reset_daily_quotas, "cron", hour=0, minute=1, id="reset_quotas", timezone="Asia/Shanghai")
    scheduler.add_job(check_gemini_processes, "interval", minutes=2, id="check_gemini")
    scheduler.start()


def stop_scheduler():
    scheduler.shutdown()
