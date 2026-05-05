"""
Gateway 配置 — 全部从环境变量读
密码/密钥不能写死在代码里
"""
import os
from typing import Optional
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # MySQL
    db_host: str = os.environ.get("DB_HOST", "host.docker.internal")
    db_port: int = int(os.environ.get("DB_PORT", "3306"))
    db_user: str = os.environ.get("DB_USER", "chat")
    db_password: str = os.environ.get("DB_PASSWORD", "")
    db_name: str = os.environ.get("DB_NAME", "chat")

    # 上游 newapi
    newapi_base_url: str = os.environ.get("NEWAPI_BASE_URL", "http://aizh-newapi:3000")
    newapi_master_key: str = os.environ.get("NEWAPI_MASTER_KEY", "")

    # OpenWebUI 注入的用户 header (开 ENABLE_FORWARD_USER_INFO_HEADERS=true 后会注入)
    openwebui_user_id_header: str = "X-OpenWebUI-User-Id"
    openwebui_email_header: str = "X-OpenWebUI-User-Email"

    # gateway 自身的 trust token: OpenWebUI 必须用这个 token 当 Authorization Bearer
    # 避免任何人直接调 gateway 伪造 user_id 头
    gateway_trust_token: str = os.environ.get("GATEWAY_TRUST_TOKEN", "")

    # 时区
    timezone: str = os.environ.get("TIMEZONE", "Asia/Shanghai")

    # admin bootstrap (仅在 admin_users 表为空时生效)
    admin_initial_password: str = os.environ.get("ADMIN_INITIAL_PASSWORD", "")

    # OpenWebUI URL (用于用户自助登录, 调 OpenWebUI 的 signin/me API 验证用户)
    openwebui_url: str = os.environ.get("OPENWEBUI_URL", "http://aizh-openwebui:8080")

    # 用户 session HMAC secret (服务端发的 session token 签名用)
    user_session_secret: str = os.environ.get("USER_SESSION_SECRET", "")
    user_session_ttl_seconds: int = 86400  # 24 小时

    @property
    def db_url(self) -> str:
        return (
            f"mysql+pymysql://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}?charset=utf8mb4"
        )


settings = Settings()
