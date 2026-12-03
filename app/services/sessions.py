"""Redis 状态中心：两类会话、一次性登录票据、表单令牌与限流。"""

import json
from typing import Any, Literal

from redis.asyncio import Redis

from app.core.config import Settings
from app.core.security import new_opaque_token

AccountKind = Literal["user", "admin"]


def _encode(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _decode(raw: str | None) -> dict[str, Any] | None:
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


class SessionStore:
    """所有易失状态都带 TTL，且用户态与管理员态使用完全隔离的 key 前缀。"""

    def __init__(self, redis: Redis, settings: Settings) -> None:
        self.redis = redis
        self.settings = settings
        self.namespace = settings.redis_namespace

    def _key(self, *parts: str) -> str:
        return ":".join((self.namespace, *parts))

    async def _put(self, *parts: str, payload: dict[str, Any], ttl: int) -> str:
        token = new_opaque_token()
        await self.redis.set(self._key(*parts, token), _encode(payload), ex=ttl)
        return token

    # ── 一次性表单令牌（匿名表单与登录/注册/设置向导） ────────────────────
    async def new_form_token(self, purpose: str) -> str:
        token = new_opaque_token()
        await self.redis.set(self._key("form", purpose, token), "1", ex=self.settings.form_token_lifetime)
        return token

    async def consume_form_token(self, purpose: str, token: str) -> bool:
        if not token:
            return False
        return await self.redis.getdel(self._key("form", purpose, token)) is not None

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
    async def within_rate_limit(self, purpose: str, identity: str, limit: int, window: int) -> bool:
        key = self._key("rate", purpose, identity)
        count = await self.redis.incr(key)
        if count == 1:
            await self.redis.expire(key, window)
        return count <= limit

    # ── 会话 ──────────────────────────────────────────────────────────────
    async def create_session(self, kind: AccountKind, payload: dict[str, Any]) -> str:
        return await self._put("sso", kind, payload=payload, ttl=self.settings.lifetime_for(kind))

    async def get_session(self, kind: AccountKind, sid: str) -> dict[str, Any] | None:
        if not sid:
            return None
        return _decode(await self.redis.get(self._key("sso", kind, sid)))

    async def touch_session(self, kind: AccountKind, sid: str) -> bool:
        """滑动续期：仅当会话仍存在时把 TTL 重置为完整有效期。

        返回 False 表示会话已失效，调用方应视为未登录；避免给已过期的
        key 重新续命，也避免登出后被并发请求复活会话。
        """
        if not sid:
            return False
        return bool(await self.redis.expire(self._key("sso", kind, sid), self.settings.lifetime_for(kind)))

    async def destroy_session(self, kind: AccountKind, sid: str) -> None:
        if sid:
            await self.redis.delete(self._key("sso", kind, sid))

    # ── 一次性登录票据 ────────────────────────────────────────────────────
    async def store_ticket(self, payload: dict[str, Any]) -> str:
        return await self._put("ticket", payload=payload, ttl=self.settings.ticket_lifetime)

    async def consume_ticket(self, ticket: str) -> dict[str, Any] | None:
        if not ticket:
            return None
        return _decode(await self.redis.getdel(self._key("ticket", ticket)))
