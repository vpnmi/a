from datetime import datetime
from sqlalchemy import Column, Integer, String, DateTime, Float, Text, Boolean
from database import Base


class Token(Base):
    __tablename__ = "tokens"

    id = Column(Integer, primary_key=True, index=True)
    raw_token = Column(Text, nullable=False, unique=True)
    display_token = Column(String(30), nullable=False)
    provider = Column(String(20), default="gpt")  # gpt / gemini
    group_name = Column(String(50), default="default")
    status = Column(String(20), default="active")  # active/dead/cooldown/disabled
    proxy_url = Column(String(200), nullable=True)
    weight = Column(Integer, default=1)
    fail_count = Column(Integer, default=0)
    last_error = Column(Text, nullable=True)
    last_tested_at = Column(DateTime, nullable=True)
    cooldown_until = Column(DateTime, nullable=True)
    gray_passed = Column(Boolean, default=False)
    gray_test_count = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    # Gemini 专用字段
    psid = Column(Text, nullable=True)
    psidts = Column(Text, nullable=True)
    account_name = Column(String(100), nullable=True)
    gemini_port = Column(Integer, nullable=True)
    gemini_pid = Column(Integer, nullable=True)
    gemini_status = Column(String(20), default="stopped")  # running/stopped/error


class TokenLog(Base):
    __tablename__ = "token_logs"

    id = Column(Integer, primary_key=True, index=True)
    token_id = Column(Integer, nullable=False)
    display_token = Column(String(30), nullable=False)
    model = Column(String(50), nullable=True)
    status_code = Column(Integer, nullable=True)
    latency_ms = Column(Float, nullable=True)
    success = Column(Boolean, default=True)
    error_msg = Column(Text, nullable=True)
    call_type = Column(String(20), default="text")  # text/image/video
    created_at = Column(DateTime, default=datetime.utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    operator = Column(String(50), default="admin")
    action = Column(String(50), nullable=False)
    target = Column(String(100), nullable=True)
    detail = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class Setting(Base):
    __tablename__ = "settings"

    id = Column(Integer, primary_key=True, index=True)
    key = Column(String(100), unique=True, nullable=False)
    value = Column(Text, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Proxy(Base):
    __tablename__ = "proxies"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    url = Column(String(200), nullable=False, unique=True)
    enabled = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class ApiKey(Base):
    """对外 OpenAI 兼容入口的 API Key (sk-webapi-xxx).
    用户拿这个 key + Base URL https://webapi.tejiaapi.com/v1 调用,
    token-manager 在背后 pick 一个真实 GPT token + per-token 代理转发.
    """
    __tablename__ = "api_keys"

    id = Column(Integer, primary_key=True, index=True)
    key = Column(String(80), unique=True, nullable=False, index=True)
    name = Column(String(100), default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    last_used_at = Column(DateTime, nullable=True)
    use_count = Column(Integer, default=0)


class TokenQuota(Base):
    """Daily quota usage per token per feature type."""
    __tablename__ = "token_quotas"

    id = Column(Integer, primary_key=True, index=True)
    token_id = Column(Integer, nullable=False, index=True)
    display_token = Column(String(30), nullable=False)
    feature = Column(String(50), nullable=False)   # gpt_image / gemini_video
    date = Column(String(10), nullable=False)       # YYYY-MM-DD (UTC+8)
    used = Column(Integer, default=0)
    exhausted = Column(Boolean, default=False)      # 触发限额错误时标记
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
