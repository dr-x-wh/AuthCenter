"""Redis 状态中心：两类会话、授权码、访问令牌、一次性表单令牌与限流。"""

import json
from typing import Any, Literal

from redis.asyncio import Redis

from app.core.config import Settings
from app.core.security import new_opaque_token

AccountKind = Literal["user", "admin"]


class SessionStore:
    """所有易失状态都带 TTL，且用户态与管理员态使用完全隔离的 key 前缀。"""

    def __init__(self, redis: Redis, settings: Settings) -> None:
        self.redis = redis
        self.settings = settings
        self.namespace = settings.redis_namespace

    def _key(self, *parts: str) -> str:
        return ":".join((self.namespace, *parts))

    # ── 一次性表单令牌（匿名表单与登录/注册/设置向导） ────────────────────
    async def new_form_token(self, scope: str) -> str:
        token = new_opaque_token()
        await self.redis.set(self._key("form", scope, token), "1", ex=self.settings.form_token_lifetime)
        return token

    async def consume_form_token(self, scope: str, token: str) -> bool:
        if not token:
            return False
        return await self.redis.getdel(self._key("form", scope, token)) is not None

    # ── 登录失败锁定 ──────────────────────────────────────────────────────
    async def is_login_locked(self, kind: AccountKind, username: str) -> bool:
        return bool(await self.redis.exists(self._key("lock", kind, username)))

    async def record_login_failure(self, kind: AccountKind, username: str) -> None:
        key = self._key("fail", kind, username)
        count = await self.redis.incr(key)
        if count == 1:
            await self.redis.expire(key, self.settings.login_lock_seconds)
        if count >= self.settings.login_max_attempts:
            await self.redis.set(self._key("lock", kind, username), "1", ex=self.settings.login_lock_seconds)
            await self.redis.delete(key)

    async def clear_login_failures(self, kind: AccountKind, username: str) -> None:
        await self.redis.delete(self._key("fail", kind, username), self._key("lock", kind, username))

    # ── 匿名提交限流 ──────────────────────────────────────────────────────
    async def within_rate_limit(self, scope: str, identity: str, limit: int, window: int) -> bool:
        key = self._key("rate", scope, identity)
        count = await self.redis.incr(key)
        if count == 1:
            await self.redis.expire(key, window)
        return count <= limit

    # ── 会话 ──────────────────────────────────────────────────────────────
    async def create_session(self, kind: AccountKind, payload: dict[str, Any]) -> str:
        sid = new_opaque_token()
        await self.redis.set(
            self._key("sso", kind, sid),
            json.dumps(payload, ensure_ascii=False),
            ex=self.settings.session_lifetime,
        )
        return sid

    async def get_session(self, kind: AccountKind, sid: str) -> dict[str, Any] | None:
        if not sid:
            return None
        raw = await self.redis.get(self._key("sso", kind, sid))
        if raw is None:
            return None
        try:
            data = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    async def destroy_session(self, kind: AccountKind, sid: str) -> None:
        if sid:
            await self.redis.delete(self._key("sso", kind, sid))

    # ── 一次性授权码与访问令牌 ────────────────────────────────────────────
    async def store_code(self, payload: dict[str, Any]) -> str:
        code = new_opaque_token()
        await self.redis.set(
            self._key("code", code),
            json.dumps(payload, ensure_ascii=False),
            ex=self.settings.code_lifetime,
        )
        return code

    async def consume_code(self, code: str) -> dict[str, Any] | None:
        if not code:
            return None
        raw = await self.redis.getdel(self._key("code", code))
        if raw is None:
            return None
        try:
            data = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    async def store_access_token(self, payload: dict[str, Any]) -> str:
        token = new_opaque_token()
        await self.redis.set(
            self._key("token", token),
            json.dumps(payload, ensure_ascii=False),
            ex=self.settings.access_token_lifetime,
        )
        return token

    async def get_access_token(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        raw = await self.redis.get(self._key("token", token))
        if raw is None:
            return None
        try:
            data = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None
