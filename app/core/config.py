"""统一认证中心配置：只保留会被代码实际读取的项。"""

from typing import Literal, Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["ERROR", "WARNING", "INFO", "DEBUG"]


class Settings(BaseSettings):
    """运行配置。用户与管理员会话使用不同 Cookie 名称与路径，物理隔离。"""

    model_config = SettingsConfigDict(env_file=".env", frozen=True, extra="ignore")

    env: Literal["development", "production"]
    database_url: str
    redis_url: str
    log_level: LogLevel

    # 两类账号的会话 Cookie（管理员 Cookie 限定 /admin 路径，不会发往用户端与协议端点）
    user_cookie_name: str = "AUTH_USER_SID"
    admin_cookie_name: str = "AUTH_ADMIN_SID"
    admin_cookie_path: str = "/admin"
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"

    # 本应用自身会话（秒）：用户 30 天 + 滑动续期，支撑外部应用长期自动认证；
    # 管理员 8 小时短会话。两类账号完全独立，管理员会话不参与外部认证。
    user_session_lifetime: int = Field(default=2_592_000, ge=300, le=7_776_000)
    admin_session_lifetime: int = Field(default=28_800, ge=300, le=604_800)
    # 一次性登录票据 90s、表单令牌 10min
    ticket_lifetime: int = Field(default=90, ge=10, le=600)
    form_token_lifetime: int = Field(default=600, ge=30, le=1800)

    # 登录失败锁定
    login_max_attempts: int = Field(default=5, ge=1, le=100)
    login_lock_seconds: int = Field(default=300, ge=30, le=86_400)

    # 匿名接入申请限流
    apply_rate_limit: int = Field(default=5, ge=1, le=100)
    apply_rate_window: int = Field(default=3600, ge=60, le=86_400)

    redis_namespace: str = "auth"

    def lifetime_for(self, kind: Literal["user", "admin"]) -> int:
        """按账号类型返回会话有效期，供 Redis TTL 与 Cookie ``max_age`` 共用。"""
        return self.user_session_lifetime if kind == "user" else self.admin_session_lifetime

    @model_validator(mode="after")
    def validate_production(self) -> Self:
        """生产环境强制 HTTPS Cookie 与 DEBUG 之外的日志级别。"""
        if self.env == "production":
            if not self.cookie_secure:
                msg = "生产环境必须设置 COOKIE_SECURE=true"
                raise ValueError(msg)
            if self.log_level == "DEBUG":
                msg = "仅开发环境允许使用 DEBUG 日志级别"
                raise ValueError(msg)
        return self


settings = Settings()
