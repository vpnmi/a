"""每日 0:00 扣费 cron"""
import logging
from datetime import date
from sqlalchemy.orm import Session
from sqlalchemy import and_

from ..models import Platform, UserPlatformBalance, BalanceTransaction

logger = logging.getLogger("daily_charge")


def run_daily_charge(db: Session) -> dict:
    """对所有 (user_id, platform) 余额 > 0 且未扣过今日的，扣一次日费"""
    today = date.today()
    platforms = {p.code: p for p in db.query(Platform).filter(Platform.enabled == True).all()}

    affected = 0
    skipped = 0
    deactivated = 0

    rows = db.query(UserPlatformBalance).filter(
        and_(
            UserPlatformBalance.balance_cents > 0,
            (UserPlatformBalance.last_daily_charge_date != today) |
            (UserPlatformBalance.last_daily_charge_date.is_(None))
        )
    ).all()

    for r in rows:
        p = platforms.get(r.platform)
        if not p:
            skipped += 1
            continue
        if r.balance_cents >= p.daily_cost_cents:
            r.balance_cents -= p.daily_cost_cents
            r.last_daily_charge_date = today
            r.total_spent_cents += p.daily_cost_cents
            db.add(BalanceTransaction(
                user_id=r.user_id, platform=r.platform,
                amount_cents=-p.daily_cost_cents, type="daily_charge",
                balance_after_cents=r.balance_cents,
                note=f"daily charge {today.isoformat()}",
            ))
            affected += 1
        else:
            # 余额不够 → 不扣，平台当日不激活
            deactivated += 1

    return {
        "date": today.isoformat(),
        "charged": affected,
        "deactivated": deactivated,
        "skipped": skipped,
    }
