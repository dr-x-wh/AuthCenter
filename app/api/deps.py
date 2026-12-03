"""请求级依赖：数据库会话、Redis、状态中心与各类服务组装。"""

from collections.abc import AsyncIterator
from typing import Annotated, cast

from fastapi import Depends, Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.repositories.store import Store
from app.services.identity import IdentityService
from app.services.oauth import OAuthService
from app.services.sessions import SessionStore
from app.services.workflows import AdminFlow, ApplyFlow, PortalFlow


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    factory = cast("async_sessionmaker[AsyncSession]", request.app.state.session_factory)
    async with factory() as session:
        yield session


async def get_redis(request: Request) -> Redis:
    return cast("Redis", request.app.state.redis)


def get_settings(request: Request) -> Settings:
    return cast("Settings", request.app.state.settings)


DBSession = Annotated[AsyncSession, Depends(get_db)]
RedisClient = Annotated[Redis, Depends(get_redis)]


async def get_store(db: DBSession) -> Store:
    return Store(db)


StoreDep = Annotated[Store, Depends(get_store)]


async def get_sessions(redis: RedisClient, request: Request) -> SessionStore:
    return SessionStore(redis, get_settings(request))


SessionsDep = Annotated[SessionStore, Depends(get_sessions)]


async def get_identity(store: StoreDep, sessions: SessionsDep, request: Request) -> IdentityService:
    return IdentityService(store, sessions, get_settings(request))


IdentityDep = Annotated[IdentityService, Depends(get_identity)]


async def get_oauth(store: StoreDep, sessions: SessionsDep, request: Request) -> OAuthService:
    return OAuthService(store, sessions, get_settings(request))


OAuthServiceDep = Annotated[OAuthService, Depends(get_oauth)]


async def get_portal(
    store: StoreDep,
    sessions: SessionsDep,
    identity: IdentityDep,
    request: Request,
) -> PortalFlow:
    return PortalFlow(store, sessions, identity, get_settings(request))


PortalFlowDep = Annotated[PortalFlow, Depends(get_portal)]


async def get_apply(store: StoreDep, sessions: SessionsDep, request: Request) -> ApplyFlow:
    return ApplyFlow(store, sessions, get_settings(request))


ApplyFlowDep = Annotated[ApplyFlow, Depends(get_apply)]


async def get_admin(
    store: StoreDep,
    sessions: SessionsDep,
    identity: IdentityDep,
    request: Request,
) -> AdminFlow:
    return AdminFlow(store, sessions, identity, get_settings(request))


AdminFlowDep = Annotated[AdminFlow, Depends(get_admin)]
