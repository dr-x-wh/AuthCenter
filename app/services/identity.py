"""账号认证与会话绑定：用户与管理员使用独立表、独立入口、独立 Cookie。"""

from dataclasses import dataclass
from uuid import UUID

from fastapi import Request
from fastapi.responses import Response

from app.core.actors import SYSTEM_ACTOR_ID, parse_uuid
from app.core.config import Settings
from app.core.security import new_opaque_token, verify_password
from app.models import Admin, User
from app.repositories.store import Store
from app.services.sessions import AccountKind, SessionStore


@dataclass(frozen=True)
class Actor:
    """当前请求的已认证主体。"""

    id: UUID
    username: str
    display_name: str | None
    csrf: str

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


def set_session_cookie(response: Response, settings: Settings, kind: AccountKind, sid: str) -> None:
    """写入本应用自身的持久会话 Cookie，使浏览器有效期与服务端 TTL 对齐。

    抽成模块级函数供登录流程与滑动续期中间件共用：两处若 path / secure /
    samesite 不一致，会出现 Cookie 相互覆盖或管理员 Cookie 发不到后台。
    """
    response.set_cookie(
        key=settings.user_cookie_name if kind == "user" else settings.admin_cookie_name,
        value=sid,
        max_age=settings.lifetime_for(kind),
        path="/" if kind == "user" else settings.admin_cookie_path,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
    )


class IdentityService:
    """组合账号仓储与 Redis 会话，提供登录、登出与当前主体解析。"""

    def __init__(self, store: Store, sessions: SessionStore, settings: Settings) -> None:
        self.store = store
        self.sessions = sessions
        self.settings = settings

    def cookie_name(self, kind: AccountKind) -> str:
        return self.settings.user_cookie_name if kind == "user" else self.settings.admin_cookie_name

    async def _account_by_name(self, kind: AccountKind, username: str) -> User | Admin | None:
        if kind == "user":
            return await self.store.user_by_username(username)
        return await self.store.admin_by_username(username)

    async def _account_by_id(self, kind: AccountKind, account_id: UUID) -> User | Admin | None:
        if kind == "user":
            return await self.store.user_by_id(account_id)
        return await self.store.admin_by_id(account_id)

    async def authenticate(
        self, kind: AccountKind, username: str, password: str, ip: str
    ) -> tuple[User | Admin | None, str]:
        """校验凭据，返回 ``(账号, 错误提示)``；错误提示为空表示成功。"""
        if not username or not password:
            return None, "请输入用户名和密码"
        if await self.sessions.is_login_locked(kind, username):
            return None, "登录失败次数过多，请稍后再试"
        account = await self._account_by_name(kind, username)
        if account is None or not account.is_active or not verify_password(password, account.password_hash):
            await self.sessions.record_login_failure(kind, username)
            await self.store.audit("login.failed", kind, by=SYSTEM_ACTOR_ID, actor=username[:150], ip=ip)
            return None, "用户名或密码错误"
        await self.sessions.clear_login_failures(kind, username)
        await self.store.touch_login(account, by=account.id)
        return account, ""

    async def start_session(self, kind: AccountKind, account: User | Admin) -> str:
        # Redis 只存 JSON：UUID 必须转为字符串，读取时用 parse_uuid 还原。
        payload = {"account_id": str(account.id), "username": account.username, "csrf": new_opaque_token()}
        return await self.sessions.create_session(kind, payload)

    async def current(self, kind: AccountKind, request: Request) -> Actor | None:
        sid = request.cookies.get(self.cookie_name(kind), "")
        data = await self.sessions.get_session(kind, sid)
        if data is None:
            return None
        account_id = parse_uuid(str(data.get("account_id", "")))
        if account_id is None:
            return None
        account = await self._account_by_id(kind, account_id)
        if account is None or not account.is_active or account.username != data.get("username"):
            return None
        # 每次成功解析都把 TTL 重置为完整有效期：用户持续使用（含外部应用
        # 跳转签票）就一直保持登录，长期不活跃才需要重新认证。登记到
        # request.state，由中间件在响应上同步重设 Cookie 的 max_age。
        if not await self.sessions.touch_session(kind, sid):
            return None
        request.state.session_touch = (kind, sid)
        return Actor(
            id=account.id,
            username=account.username,
            display_name=account.display_name,
            csrf=str(data.get("csrf", "")),
        )

    def set_cookie(self, response: Response, kind: AccountKind, sid: str) -> None:
        set_session_cookie(response, self.settings, kind, sid)

    def clear_cookie(self, response: Response, kind: AccountKind) -> None:
        response.delete_cookie(
            key=self.cookie_name(kind),
            path="/" if kind == "user" else self.settings.admin_cookie_path,
            httponly=True,
            secure=self.settings.cookie_secure,
            samesite=self.settings.cookie_samesite,
        )

    async def logout(self, kind: AccountKind, request: Request, response: Response) -> None:
        sid = request.cookies.get(self.cookie_name(kind), "")
        await self.sessions.destroy_session(kind, sid)
        self.clear_cookie(response, kind)
        # 阻止滑动续期中间件把 Cookie 写回登出响应，否则长期会话会当场复活。
        request.state.session_touch = None
