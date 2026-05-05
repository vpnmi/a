"""ORM 模型 — 跟 schema.sql 完全对齐"""
from datetime import datetime, date
from sqlalchemy import (
    Column, String, Integer, BigInteger, Boolean, Date, DateTime, Text,
    Enum as SqlEnum, PrimaryKeyConstraint, Index
)
from sqlalchemy.orm import declarative_base
import enum

Base = declarative_base()


class Platform(Base):
    __tablename__ = "platforms"
    code = Column(String(32), primary_key=True)
    display_name = Column(String(64), nullable=False)
    monthly_price_cents = Column(Integer, nullable=False)
    daily_cost_cents = Column(Integer, nullable=False)
    daily_image_limit = Column(Integer, default=0)
    daily_video_limit = Column(Integer, default=0)
    overage_text_cents = Column(Integer, nullable=True)
    overage_image_cents = Column(Integer, nullable=True)
    overage_video_cents = Column(Integer, nullable=True)
    enabled = Column(Boolean, default=True)
    sort_order = Column(Integer, default=0)
    # 直连上游 (绕过 newapi) — NULL = 走 newapi (默认), 非空 = gateway 直接转发到该 URL.
    # 适用场景: 上游不在 newapi 同内网 (比如 bridge 在中国家用 Windows + cloudflared),
    # 走 newapi 等于"中国 → 韩国 → 中国"绕路, 直连省 1-2s.
    upstream_url = Column(String(255), nullable=True)
    upstream_key = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class ModelPricing(Base):
    __tablename__ = "model_pricing"
    model_code = Column(String(128), primary_key=True)
    platform_code = Column(String(32), nullable=True)
    type = Column(SqlEnum("text", "image", "video", "audio", name="usage_type"), nullable=False, default="text")
    display_name = Column(String(128), nullable=True)
    daily_text_limit = Column(Integer, nullable=True)
    enabled = Column(Boolean, default=False)
    sort_order = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class UserPlatformBalance(Base):
    __tablename__ = "user_platform_balance"
    user_id = Column(String(64), nullable=False)
    platform = Column(String(32), nullable=False)
    balance_cents = Column(Integer, default=0)
    last_daily_charge_date = Column(Date, nullable=True)
    total_recharged_cents = Column(Integer, default=0)
    total_spent_cents = Column(Integer, default=0)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    __table_args__ = (
        PrimaryKeyConstraint("user_id", "platform"),
    )


class ActivationCode(Base):
    __tablename__ = "activation_codes"
    code = Column(String(64), primary_key=True)
    platform = Column(String(32), nullable=True)  # NULL = 通用码 (兑换时由用户选平台)
    amount_cents = Column(Integer, nullable=False)
    status = Column(SqlEnum("unused", "used", "revoked", name="code_status"), default="unused")
    used_by_user_id = Column(String(64), nullable=True)
    used_at = Column(DateTime, nullable=True)
    batch_id = Column(String(64), nullable=True)
    batch_note = Column(String(255), nullable=True)
    generated_at = Column(DateTime, default=datetime.utcnow)


class UsageLog(Base):
    __tablename__ = "usage_log"
    id = Column(BigInteger, primary_key=True, autoincrement=True)
    user_id = Column(String(64), nullable=False)
    date = Column(Date, nullable=False)
    platform = Column(String(32), nullable=False)
    type = Column(SqlEnum("text", "image", "video", "audio", name="usage_type"), nullable=False)
    model_code = Column(String(128), nullable=True)
    cost_cents = Column(Integer, default=0)
    status = Column(SqlEnum("success", "failed", "refunded", name="log_status"), default="success")
    request_id = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class BalanceTransaction(Base):
    __tablename__ = "balance_transactions"
    id = Column(BigInteger, primary_key=True, autoincrement=True)
    user_id = Column(String(64), nullable=False)
    platform = Column(String(32), nullable=False)
    amount_cents = Column(Integer, nullable=False)
    type = Column(
        SqlEnum("redeem", "daily_charge", "overage", "refund", "admin_adjust", name="txn_type"),
        nullable=False,
    )
    related_code = Column(String(64), nullable=True)
    related_log_id = Column(BigInteger, nullable=True)
    balance_after_cents = Column(Integer, nullable=False)
    note = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class AdminUser(Base):
    __tablename__ = "admin_users"
    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(32), unique=True, nullable=False)
    password_hash = Column(String(128), nullable=False)
    role = Column(SqlEnum("superadmin", "support", "readonly", name="admin_role"), default="readonly")
    api_token = Column(String(64), unique=True, nullable=False)
    last_login_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class SystemConfig(Base):
    __tablename__ = "system_config"
    config_key = Column(String(64), primary_key=True)
    config_value = Column(Text, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class UserProfile(Base):
    __tablename__ = "user_profiles"
    user_id = Column(String(64), primary_key=True)
    email = Column(String(255), nullable=True)
    last_seen_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_at = Column(DateTime, default=datetime.utcnow)
