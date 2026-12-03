"""统一认证中心配置：只保留业务运行必需的项。"""

from typing import Literal, Self

from pydantic import Field, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["ERROR", "WARNING", "INFO", "DEBUG"]


class Settings(BaseSettings):
    """运行配置。用户与管理员会话使用不同 Cookie 名称与路径，物理隔离。"""

    model_config = SettingsConfigDict(env_file=".env", frozen=True, extra="ignore")

    env: Literal["development", "production"]
    database_url: str
    redis_url: str
    log_level: LogLevel

    # 对外基址，仅用于生成应用接入示例链接
    public_base_url: str = "http://127.0.0.1:8000"

    # 两类账号的会话 Cookie（管理员 Cookie 限定 /admin 路径，不会发往用户端与协议端点）
    user_cookie_name: str = "AUTH_USER_SID"
    admin_cookie_name: str = "AUTH_ADMIN_SID"
    admin_cookie_path: str = "/admin"
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"

    # 有效期（秒）：会话 8h、授权码 90s、访问令牌 1h、表单令牌 10min
    session_lifetime: int = Field(default=28_800, ge=300, le=604_800)
    code_lifetime: int = Field(default=90, ge=10, le=600)
    access_token_lifetime: int = Field(default=3600, ge=60, le=86_400)
    form_token_lifetime: int = Field(default=600, ge=30, le=1800)

    # 登录失败锁定
    login_max_attempts: int = Field(default=5, ge=1, le=100)
    login_lock_seconds: int = Field(default=300, ge=30, le=86_400)

    # 匿名接入申请限流
    apply_rate_limit: int = Field(default=5, ge=1, le=100)
    apply_rate_window: int = Field(default=3600, ge=60, le=86_400)

    redis_namespace: str = "auth"

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, level: LogLevel, info: ValidationInfo) -> LogLevel:
        if level == "DEBUG" and info.data.get("env") == "production":
            msg = "仅开发环境允许使用 DEBUG 日志级别"
            raise ValueError(msg)
        return level

    @model_validator(mode="after")
    def validate_production(self) -> Self:
        """生产环境强制 HTTPS Cookie 与 HTTPS 对外地址。"""
        if self.env == "production" and not self.cookie_secure:
            msg = "生产环境必须设置 COOKIE_SECURE=true"
            raise ValueError(msg)
        if self.env == "production" and not self.public_base_url.startswith("https://"):
            msg = "生产环境 PUBLIC_BASE_URL 必须使用 https"
            raise ValueError(msg)
        return self


settings = Settings()
