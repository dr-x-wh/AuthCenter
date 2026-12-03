"""账号认证与会话绑定：用户与管理员使用独立表、独立入口、独立 Cookie。"""

from dataclasses import dataclass
from typing import Literal

from fastapi import Request
from fastapi.responses import Response

from app.core.config import Settings
from app.core.security import new_opaque_token, verify_password
from app.models import Admin, User
from app.repositories.store import Store
from app.services.sessions import SessionStore

AccountKind = Literal["user", "admin"]


@dataclass(frozen=True)
class Actor:
    """当前请求的已认证主体。"""

    id: int
    username: str
    display_name: str | None
    csrf: str
    sid: str

    @property
    def label(self) -> str:
        return self.display_name or self.username


def client_ip(request: Request) -> str:
    """提取客户端 IP（本机部署，不信任转发头）。"""
    return request.client.host if request.client else ""


def safe_continue(value: str) -> str:
    """只接受站内相对路径，杜绝通过 continue 参数开放重定向。"""
    if value.startswith("/") and not value.startswith("//") and "\\" not in value:
        return value
    return "/"


class IdentityService:
    """组合账号仓储与 Redis 会话，提供登录、登出与当前主体解析。"""

    def __init__(self, store: Store, sessions: SessionStore, settings: Settings) -> None:
        self.store = store
        self.sessions = sessions
        self.settings = settings

    def cookie_name(self, kind: AccountKind) -> str:
        return self.settings.user_cookie_name if kind == "user" else self.settings.admin_cookie_name

    def cookie_path(self, kind: AccountKind) -> str:
        return "/" if kind == "user" else self.settings.admin_cookie_path

    async def _account_by_name(self, kind: AccountKind, username: str) -> User | Admin | None:
        if kind == "user":
            return await self.store.user_by_username(username)
        return await self.store.admin_by_username(username)

    async def _account_by_id(self, kind: AccountKind, account_id: int) -> User | Admin | None:
        if kind == "user":
            return await self.store.user_by_id(account_id)
        return await self.store.admin_by_id(account_id)

    async def authenticate(self, kind: AccountKind, username: str, password: str, ip: str) -> tuple[User | Admin | None, str]:
        """校验凭据，返回 ``(账号, 错误提示)``；错误提示为空表示成功。"""
        if not username or not password:
            return None, "请输入用户名和密码"
        if await self.sessions.is_login_locked(kind, username):
            return None, "登录失败次数过多，请稍后再试"
        account = await self._account_by_name(kind, username)
        if account is None or not account.is_active or not verify_password(password, account.password_hash):
            await self.sessions.record_login_failure(kind, username)
            await self.store.audit("login.failed", kind, actor=username[:150], ip=ip)
            return None, "用户名或密码错误"
        await self.sessions.clear_login_failures(kind, username)
        await self.store.touch_login(kind, account)
        return account, ""

    async def start_session(self, kind: AccountKind, account: User | Admin) -> str:
        payload = {"account_id": account.id, "username": account.username, "csrf": new_opaque_token()}
        return await self.sessions.create_session(kind, payload)

    async def current(self, kind: AccountKind, request: Request) -> Actor | None:
        sid = request.cookies.get(self.cookie_name(kind), "")
        data = await self.sessions.get_session(kind, sid)
        if data is None:
            return None
        try:
            account_id = int(data["account_id"])
        except (KeyError, TypeError, ValueError):
            return None
        account = await self._account_by_id(kind, account_id)
        if account is None or not account.is_active or account.username != data.get("username"):
            return None
        return Actor(
            id=account.id,
            username=account.username,
            display_name=account.display_name,
            csrf=str(data.get("csrf", "")),
            sid=sid,
        )

    def set_cookie(self, response: Response, kind: AccountKind, sid: str) -> None:
        response.set_cookie(
            key=self.cookie_name(kind),
            value=sid,
            max_age=self.settings.session_lifetime,
            path=self.cookie_path(kind),
            httponly=True,
            secure=self.settings.cookie_secure,
            samesite=self.settings.cookie_samesite,
        )

    def clear_cookie(self, response: Response, kind: AccountKind) -> None:
        response.delete_cookie(
            key=self.cookie_name(kind),
            path=self.cookie_path(kind),
            httponly=True,
            secure=self.settings.cookie_secure,
            samesite=self.settings.cookie_samesite,
        )

    async def logout(self, kind: AccountKind, request: Request, response: Response) -> None:
        sid = request.cookies.get(self.cookie_name(kind), "")
        await self.sessions.destroy_session(kind, sid)
        self.clear_cookie(response, kind)
