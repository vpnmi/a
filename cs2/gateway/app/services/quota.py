"""配额检查 + 日扣费逻辑"""
from datetime import date, datetime
from typing import Optional, Tuple
from sqlalchemy.orm import Session
from sqlalchemy import func
from ..models import (
    Platform, ModelPricing, UserPlatformBalance, UsageLog, BalanceTransaction
)


class QuotaError(Exception):
    """业务级错误，带状态码 + 详细信息"""
    def __init__(self, status_code: int, code: str, message: str, details: dict = None):
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def get_model_meta(db: Session, model_code: str) -> ModelPricing:
    """返回 enabled 的 ModelPricing 行，找不到 / 未分类平台时抛 QuotaError"""
    m: Optional[ModelPricing] = db.query(ModelPricing).filter(
        ModelPricing.model_code == model_code,
        ModelPricing.enabled == True,
    ).first()
    if not m:
        raise QuotaError(403, "MODEL_DISABLED", f"模型 {model_code} 未启用或不在白名单")
    if not m.platform_code:
        raise QuotaError(403, "MODEL_UNCATEGORIZED",
                         f"模型 {model_code} 还未指定平台，请联系管理员")
    return m


def get_balance_row(db: Session, user_id: str, platform: str) -> UserPlatformBalance:
    """获取或创建用户该平台的余额行（balance=0）"""
    row = db.query(UserPlatformBalance).filter(
        UserPlatformBalance.user_id == user_id,
        UserPlatformBalance.platform == platform,
    ).first()
    if not row:
        row = UserPlatformBalance(user_id=user_id, platform=platform, balance_cents=0)
        db.add(row)
        db.flush()
    return row


def ensure_daily_charge(db: Session, user_id: str, platform: str, today: date) -> bool:
    """如果今日还没扣过日费，且余额够，扣一次。返回该平台当日是否激活。"""
    p: Platform = db.query(Platform).filter(
        Platform.code == platform, Platform.enabled == True
    ).first()
    if not p:
        return False

    bal = get_balance_row(db, user_id, platform)

    # 今日已扣过
    if bal.last_daily_charge_date == today:
        return True  # 当日已激活

    # 余额是否够当日扣？
    if bal.balance_cents < p.daily_cost_cents:
        return False

    # 扣
    bal.balance_cents -= p.daily_cost_cents
    bal.last_daily_charge_date = today
    bal.total_spent_cents += p.daily_cost_cents

    db.add(BalanceTransaction(
        user_id=user_id,
        platform=platform,
        amount_cents=-p.daily_cost_cents,
        type="daily_charge",
        balance_after_cents=bal.balance_cents,
        note=f"daily charge {today.isoformat()}",
    ))
    return True


def count_today_usage(db: Session, user_id: str, platform: str, type: str, today: date) -> int:
    """今日该平台 + 该类型 的用量（image/video 用平台共享池，所有该类型模型加和）"""
    n = db.query(func.coalesce(func.sum(1), 0)).filter(
        UsageLog.user_id == user_id,
        UsageLog.date == today,
        UsageLog.platform == platform,
        UsageLog.type == type,
        UsageLog.status == "success",
    ).scalar()
    return int(n or 0)


def count_today_usage_by_model(db: Session, user_id: str, model_code: str, today: date) -> int:
    """今日该模型的用量（text 模型独立计数）"""
    n = db.query(func.coalesce(func.sum(1), 0)).filter(
        UsageLog.user_id == user_id,
        UsageLog.date == today,
        UsageLog.model_code == model_code,
        UsageLog.status == "success",
    ).scalar()
    return int(n or 0)


def check_quota_and_charge(
    db: Session, user_id: str, model_code: str
) -> Tuple[Platform, str, int]:
    """
    返回: (platform_obj, type, cost_cents) — cost_cents 是这次调用要扣的钱（套餐内 0，套餐外 = overage_price）
    失败抛 QuotaError

    Quota 规则:
      - text 模型: 限额来自该 model 的 daily_text_limit (NULL=不限). 计数按"该用户该模型今日次数"独立.
      - image/video 模型: 限额来自 platform.daily_image_limit/daily_video_limit (平台共享池).
                          计数按"该用户该平台该类型今日总次数"(所有图片/视频模型加和).
    """
    today = date.today()
    m = get_model_meta(db, model_code)
    platform_code, type_ = m.platform_code, m.type

    p: Platform = db.query(Platform).filter(
        Platform.code == platform_code, Platform.enabled == True
    ).first()
    if not p:
        raise QuotaError(403, "PLATFORM_DISABLED", f"平台 {platform_code} 未启用")

    # 当日是否已扣日费 / 是否激活
    activated = ensure_daily_charge(db, user_id, platform_code, today)
    if not activated:
        bal = get_balance_row(db, user_id, platform_code)
        raise QuotaError(
            402, "PLATFORM_INACTIVE",
            f"【{p.display_name}】余额不足以激活今日访问。当前余额 {bal.balance_cents/100:.2f} 元，"
            f"日订阅费 {p.daily_cost_cents/100:.2f} 元。请到 https://my.tejiaapi.com 兑换激活码充值。",
            {"platform": platform_code, "balance_cents": bal.balance_cents,
             "daily_cost_cents": p.daily_cost_cents,
             "recharge_url": "https://my.tejiaapi.com"},
        )

    # 套餐内 / 套餐外: text 按模型独立, image/video 按平台共享池
    if type_ == "text":
        limit = m.daily_text_limit  # NULL = 不限
        if limit is None:
            return p, type_, 0  # 该模型不限量, 永远套餐内
        used = count_today_usage_by_model(db, user_id, model_code, today)
        scope_label = m.display_name or model_code
    elif type_ in ("image", "video"):
        limit = p.daily_image_limit if type_ == "image" else p.daily_video_limit
        used = count_today_usage(db, user_id, platform_code, type_, today)
        scope_label = f"{p.display_name} {type_}"
    else:  # audio - reserved
        limit = 0
        used = count_today_usage(db, user_id, platform_code, type_, today)
        scope_label = f"{p.display_name} {type_}"

    if used < (limit or 0):
        return p, type_, 0  # 套餐内, 不额外扣

    # 套餐外 → 看是否开放超额
    overage = {"text": p.overage_text_cents, "image": p.overage_image_cents,
               "video": p.overage_video_cents, "audio": None}[type_]
    if overage is None:
        raise QuotaError(
            429, "QUOTA_EXCEEDED",
            f"今日【{scope_label}】已用 {used}/{limit} 次，本套餐未开放超额调用。请明日再试或升级套餐。",
            {"platform": platform_code, "type": type_, "model_code": model_code,
             "used": used, "limit": limit},
        )

    # 检查余额够不够超额
    bal = get_balance_row(db, user_id, platform_code)
    if bal.balance_cents < overage:
        raise QuotaError(
            402, "INSUFFICIENT_BALANCE",
            f"【{p.display_name}】超额调用需 {overage/100:.2f} 元，当前余额 {bal.balance_cents/100:.2f} 元。"
            f"请到 https://my.tejiaapi.com 兑换激活码充值。",
            {"platform": platform_code, "balance_cents": bal.balance_cents,
             "required_cents": overage,
             "recharge_url": "https://my.tejiaapi.com"},
        )

    # 预扣
    bal.balance_cents -= overage
    bal.total_spent_cents += overage
    db.add(BalanceTransaction(
        user_id=user_id, platform=platform_code,
        amount_cents=-overage, type="overage",
        balance_after_cents=bal.balance_cents,
        note=f"overage {type_}",
    ))
    return p, type_, overage


def refund_charge(db: Session, user_id: str, platform: str, cost_cents: int, related_log_id: Optional[int] = None) -> None:
    """转发上游失败 → 退超额扣的钱（套餐内 cost=0 无需退）"""
    if cost_cents <= 0:
        return
    bal = get_balance_row(db, user_id, platform)
    bal.balance_cents += cost_cents
    bal.total_spent_cents -= cost_cents
    db.add(BalanceTransaction(
        user_id=user_id, platform=platform,
        amount_cents=cost_cents, type="refund",
        related_log_id=related_log_id,
        balance_after_cents=bal.balance_cents,
        note="refund: upstream failed",
    ))


def write_usage_log(
    db: Session, user_id: str, platform: str, type_: str,
    model_code: str, cost_cents: int, status: str, request_id: Optional[str] = None
) -> UsageLog:
    log = UsageLog(
        user_id=user_id, date=date.today(),
        platform=platform, type=type_, model_code=model_code,
        cost_cents=cost_cents, status=status, request_id=request_id,
    )
    db.add(log)
    db.flush()
    return log
