"""数据访问层：所有 SQL 集中于此，写操作自行提交事务。

数据库只保证主键 / 非空 / 默认值 / 唯一约束；原本由外键承担的引用完整性、
状态枚举、字段格式与长度校验均在此层与 ``services/validation.py`` 完成。

每个写操作都必须显式传入 ``by``（当前主体 UUID）：新建写 ``created_by``，
更新写 ``updated_by``；``created_time`` 由数据库 ``now()`` 生成，
``updated_time`` 由 SQLAlchemy ``onupdate`` 在应用层补齐，全程无触发器。
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utc_now
from app.core.security import hash_password, new_labeled_token
from app.models import Admin, AuditEvent, Client, ClientRequest, User, UserGrant
from app.models.base import StandardColumnsMixin
from app.services import validation

_SETUP_LOCK_ID = 918_273_645


@dataclass(frozen=True)
class ClientRequestData:
    """匿名接入申请的规范化字段。"""

    name: str
    home_url: str
    redirect_uris: list[str]
    description: str
    contact_name: str
    contact_email: str
    purpose: str


class Store:
    """账号、应用、申请、授权与审计的持久化操作集合。"""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    def _new(self, entity: StandardColumnsMixin, by: UUID) -> None:
        """新建记录统一写入创建主体；更新主体与时间留空直到首次更新。"""
        entity.created_by = by
        self.db.add(entity)

    @staticmethod
    def _touch(entity: StandardColumnsMixin, by: UUID) -> None:
        """更新记录时写入最后更新主体；时间由 ORM 的 onupdate 同步维护。"""
        entity.updated_by = by

    async def _commit_new(self, entity: StandardColumnsMixin, by: UUID) -> bool:
        """插入新记录；唯一约束冲突由数据库拦截，此处转成布尔结果。"""
        self._new(entity, by)
        try:
            await self.db.commit()
        except IntegrityError:
            await self.db.rollback()
            return False
        return True

    # ── 用户 ──────────────────────────────────────────────────────────────
    async def user_by_username(self, username: str) -> User | None:
        result = await self.db.execute(select(User).where(User.username == username))
        return result.scalar_one_or_none()

    async def user_by_id(self, user_id: UUID) -> User | None:
        return await self.db.get(User, user_id)

    async def list_users(self) -> Sequence[User]:
        result = await self.db.execute(select(User).order_by(User.id))
        return result.scalars().all()

    async def create_user(
        self, username: str, password: str, email: str, display_name: str, *, by: UUID
    ) -> User | None:
        user = User(
            username=username,
            password_hash=hash_password(password),
            email=email or None,
            display_name=display_name or None,
        )
        return user if await self._commit_new(user, by) else None

    # ── 管理员 ────────────────────────────────────────────────────────────
    async def count_admins(self) -> int:
        result = await self.db.execute(select(func.count()).select_from(Admin))
        return int(result.scalar_one())

    async def admin_by_username(self, username: str) -> Admin | None:
        result = await self.db.execute(select(Admin).where(Admin.username == username))
        return result.scalar_one_or_none()

    async def admin_by_id(self, admin_id: UUID) -> Admin | None:
        return await self.db.get(Admin, admin_id)

    async def list_admins(self) -> Sequence[Admin]:
        result = await self.db.execute(select(Admin).order_by(Admin.id))
        return result.scalars().all()

    async def create_initial_admin(self, username: str, password: str, display_name: str, *, by: UUID) -> Admin | None:
        """事务级 advisory lock 保证并发下只产生一个初始管理员。"""
        await self.db.execute(text(f"SELECT pg_advisory_xact_lock({_SETUP_LOCK_ID})"))
        if await self.count_admins() > 0:
            await self.db.rollback()
            return None
        admin = Admin(
            username=username,
            password_hash=hash_password(password),
            display_name=display_name or None,
            is_initial=True,
        )
        return admin if await self._commit_new(admin, by) else None

    async def create_admin(self, username: str, password: str, display_name: str, *, by: UUID) -> Admin | None:
        admin = Admin(
            username=username,
            password_hash=hash_password(password),
            display_name=display_name or None,
        )
        return admin if await self._commit_new(admin, by) else None

    # ── 已接入应用 ────────────────────────────────────────────────────────
    async def client_by_client_id(self, client_id: str) -> Client | None:
        result = await self.db.execute(select(Client).where(Client.client_id == client_id))
        return result.scalar_one_or_none()

    async def client_by_id(self, client_pk: UUID) -> Client | None:
        return await self.db.get(Client, client_pk)

    async def list_clients(self, *, enabled_only: bool = False) -> Sequence[Client]:
        stmt = select(Client)
        if enabled_only:
            stmt = stmt.where(Client.enabled.is_(True))
        result = await self.db.execute(stmt.order_by(Client.id))
        return result.scalars().all()

    # ── 应用接入申请 ──────────────────────────────────────────────────────
    async def create_client_request(self, data: ClientRequestData, ip: str, *, by: UUID) -> ClientRequest:
        record = ClientRequest(
            public_id=new_labeled_token("REQ"),
            name=data.name,
            home_url=data.home_url,
            redirect_uris=data.redirect_uris,
            description=data.description or None,
            contact_name=data.contact_name,
            contact_email=data.contact_email,
            purpose=data.purpose or None,
            submitted_ip=ip,
        )
        self._new(record, by)
        await self.db.commit()
        return record

    async def client_request_by_public_id(self, public_id: str) -> ClientRequest | None:
        result = await self.db.execute(select(ClientRequest).where(ClientRequest.public_id == public_id))
        return result.scalar_one_or_none()

    async def list_client_requests(self) -> Sequence[ClientRequest]:
        result = await self.db.execute(select(ClientRequest).order_by(ClientRequest.id.desc()))
        return result.scalars().all()

    async def review_client_request(
        self, request_id: UUID, approve: bool, note: str, reviewer: str, *, by: UUID
    ) -> tuple[str, Client | None]:
        """审核接入申请；批准时在同一事务内生成接入应用。"""
        record = await self.db.get(ClientRequest, request_id)
        if record is None:
            return validation.Result.MISSING, None
        if record.status != validation.Status.PENDING:
            return validation.Result.NOT_PENDING, None
        client: Client | None = None
        self._touch(record, by)
        record.status = validation.Status.APPROVED if approve else validation.Status.REJECTED
        record.review_note = note or None
        record.reviewed_by = reviewer
        record.reviewed_at = utc_now()
        if approve:
            client_id = new_labeled_token("ac")
            client = Client(
                client_id=client_id,
                name=record.name,
                description=record.description,
                home_url=record.home_url,
                redirect_uris=list(record.redirect_uris),
                contact_name=record.contact_name,
                contact_email=record.contact_email,
                source_request=record.public_id,
            )
            self._new(client, by)
            record.client_id = client_id
        await self.db.commit()
        return validation.Result.OK, client

    # ── 用户应用授权（逻辑引用，无数据库外键） ────────────────────────────
    async def grant(self, user_id: UUID, client_pk: UUID) -> UserGrant | None:
        result = await self.db.execute(
            select(UserGrant).where(UserGrant.user_id == user_id, UserGrant.client_pk == client_pk),
        )
        return result.scalar_one_or_none()

    async def is_approved(self, user_id: UUID, client_pk: UUID) -> bool:
        record = await self.grant(user_id, client_pk)
        return record is not None and record.status == validation.Status.APPROVED

    async def user_grant_rows(self, user_id: UUID) -> list[tuple[UserGrant, Client]]:
        """显式 JOIN 天然过滤孤儿引用，替代外键的读取侧保证。"""
        stmt = (
            select(UserGrant, Client)
            .join(Client, UserGrant.client_pk == Client.id)
            .where(UserGrant.user_id == user_id)
            .order_by(UserGrant.id.desc())
        )
        result = await self.db.execute(stmt)
        return list(result.all())

    async def grant_rows(self) -> list[tuple[UserGrant, str, str]]:
        stmt = (
            select(UserGrant, User.username, Client.name)
            .join(User, UserGrant.user_id == User.id)
            .join(Client, UserGrant.client_pk == Client.id)
            .order_by(UserGrant.id.desc())
        )
        result = await self.db.execute(stmt)
        return list(result.all())

    async def request_grant(self, user_id: UUID, client_pk: UUID, reason: str, *, by: UUID) -> str:
        """写入前校验两端引用存在，替代外键的写入侧保证。"""
        if await self.user_by_id(user_id) is None or await self.client_by_id(client_pk) is None:
            return validation.Result.INVALID_REFERENCE
        record = await self.grant(user_id, client_pk)
        if record is None:
            self._new(
                UserGrant(
                    user_id=user_id,
                    client_pk=client_pk,
                    status=validation.Status.PENDING,
                    reason=reason or None,
                ),
                by,
            )
            await self.db.commit()
            return validation.Result.OK
        if record.status in {validation.Status.PENDING, validation.Status.APPROVED}:
            return validation.Result.EXISTS
        self._touch(record, by)
        record.status = validation.Status.PENDING
        record.reason = reason or None
        record.review_note = None
        record.reviewed_at = None
        await self.db.commit()
        return validation.Result.OK

    async def review_grant(self, grant_id: UUID, action: str, note: str, reviewer: str, *, by: UUID) -> str:
        record = await self.db.get(UserGrant, grant_id)
        if record is None:
            return validation.Result.MISSING
        if action == "revoke":
            if record.status != validation.Status.APPROVED:
                return validation.Result.NOT_APPROVED
            record.status = validation.Status.REVOKED
        else:
            if record.status != validation.Status.PENDING:
                return validation.Result.NOT_PENDING
            record.status = validation.Status.APPROVED if action == "approve" else validation.Status.REJECTED
        self._touch(record, by)
        record.review_note = note or None
        record.reviewed_by = reviewer
        record.reviewed_at = utc_now()
        await self.db.commit()
        return validation.Result.OK

    # ── 状态切换与登录时间 ────────────────────────────────────────────────
    async def flip_active(self, kind: Literal["client", "user"], entity_id: UUID, *, by: UUID) -> bool:
        """翻转启用状态：应用用 enabled，用户用 is_active。"""
        if kind == "client":
            record = await self.db.get(Client, entity_id)
            if record is None:
                return False
            record.enabled = not record.enabled
        else:
            record = await self.db.get(User, entity_id)
            if record is None:
                return False
            record.is_active = not record.is_active
        self._touch(record, by)
        await self.db.commit()
        return True

    async def touch_login(self, account: User | Admin, *, by: UUID) -> None:
        self._touch(account, by)
        account.last_login_at = utc_now()
        await self.db.commit()

    # ── 审计 ──────────────────────────────────────────────────────────────
    async def audit(
        self,
        event_type: str,
        actor_type: str,
        *,
        by: UUID,
        actor: str | None = None,
        target: str | None = None,
        ip: str | None = None,
    ) -> None:
        """只追加审计流水；枚举字段在应用层校验，数据库不设 CHECK。"""
        if actor_type not in validation.ACTOR_TYPES:
            msg = f"非法 actor_type：{actor_type}"
            raise ValueError(msg)
        self._new(
            AuditEvent(
                event_type=event_type,
                actor_type=actor_type,
                actor=actor,
                target=target,
                client_ip=ip,
            ),
            by,
        )
        await self.db.commit()
