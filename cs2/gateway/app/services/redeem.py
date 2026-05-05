"""激活码兑换"""
from datetime import datetime
from sqlalchemy.orm import Session
from ..models import ActivationCode, UserPlatformBalance, BalanceTransaction
from .quota import get_balance_row


class RedeemError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        self.status_code = status_code
        self.code = code
        self.message = message


def redeem_code(db: Session, user_id: str, code: str, platform: str = None) -> dict:
    """
    幂等：同 user 重复输入同一 code 返回 already_used。

    参数:
      - code: 激活码
      - platform: 用户选的平台 (仅"通用码" platform=NULL 必传; 平台绑定码则忽略)

    返回 {platform, amount_cents, balance_after_cents, was_universal}。

    类型:
      - 通用码 (DB 里 platform=NULL): 兑换时由用户指定 platform → 一码绑定后不能换
      - 平台码 (DB 里 platform="grok" 等): 直接充入绑定平台, 用户传的 platform 被忽略
    """
    code = (code or "").strip().upper()
    if not code:
        raise RedeemError(400, "INVALID_CODE", "激活码不能为空")

    row: ActivationCode = db.query(ActivationCode).filter(
        ActivationCode.code == code
    ).with_for_update().first()
    if not row:
        raise RedeemError(404, "CODE_NOT_FOUND", "激活码不存在")
    if row.status == "revoked":
        raise RedeemError(409, "CODE_REVOKED", "激活码已作废")
    if row.status == "used":
        if row.used_by_user_id == user_id:
            raise RedeemError(409, "ALREADY_REDEEMED", "你已兑换过这张码")
        raise RedeemError(409, "CODE_USED", "激活码已被使用")

    is_universal = row.platform is None
    if is_universal:
        chosen = (platform or "").strip().lower()
        if not chosen:
            raise RedeemError(
                400, "PLATFORM_REQUIRED",
                '这是通用激活码, 请到对应平台卡片底部的"激活"按钮兑换'
            )
        # 检查 platform 合法
        from ..models import Platform
        p_obj = db.query(Platform).filter(Platform.code == chosen).first()
        if not p_obj:
            raise RedeemError(400, "INVALID_PLATFORM", f"平台 {chosen} 不存在")
        if not p_obj.enabled:
            raise RedeemError(400, "PLATFORM_DISABLED", f"平台 {p_obj.display_name} 已停用")
        # 把通用码绑定到所选平台 (一码一用, 不可再换)
        row.platform = chosen
        target_platform = chosen
    else:
        target_platform = row.platform

    # 标记码已用
    row.status = "used"
    row.used_by_user_id = user_id
    row.used_at = datetime.utcnow()

    # 加钱
    bal = get_balance_row(db, user_id, target_platform)
    bal.balance_cents += row.amount_cents
    bal.total_recharged_cents += row.amount_cents

    # 流水
    db.add(BalanceTransaction(
        user_id=user_id,
        platform=target_platform,
        amount_cents=row.amount_cents,
        type="redeem",
        related_code=code,
        balance_after_cents=bal.balance_cents,
        note=f"redeem {code}" + (" [通用码]" if is_universal else ""),
    ))

    return {
        "platform": target_platform,
        "amount_cents": row.amount_cents,
        "balance_after_cents": bal.balance_cents,
        "was_universal": is_universal,
    }
