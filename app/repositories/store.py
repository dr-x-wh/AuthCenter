"""数据访问层：所有 SQL 集中于此，写操作自行提交事务。"""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utc_now
from app.core.security import hash_password, new_labeled_token
from app.models import Admin, AuditEvent, Client, ClientRequest, User, UserGrant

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

    # ── 用户 ──────────────────────────────────────────────────────────────
    async def user_by_username(self, username: str) -> User | None:
        result = await self.db.execute(select(User).where(User.username == username))
        return result.scalar_one_or_none()

    async def user_by_id(self, user_id: int) -> User | None:
        return await self.db.get(User, user_id)

    async def list_users(self) -> Sequence[User]:
        result = await self.db.execute(select(User).order_by(User.id))
        return result.scalars().all()

    async def create_user(self, username: str, password: str, email: str, display_name: str) -> User | None:
        user = User(
            username=username,
            password_hash=hash_password(password),
            email=email or None,
            display_name=display_name or None,
        )
        self.db.add(user)
        try:
            await self.db.commit()
        except IntegrityError:
            await self.db.rollback()
            return None
        return user

    # ── 管理员 ────────────────────────────────────────────────────────────
    async def count_admins(self) -> int:
        result = await self.db.execute(select(func.count()).select_from(Admin))
        return int(result.scalar_one())

    async def admin_by_username(self, username: str) -> Admin | None:
        result = await self.db.execute(select(Admin).where(Admin.username == username))
        return result.scalar_one_or_none()

    async def admin_by_id(self, admin_id: int) -> Admin | None:
        return await self.db.get(Admin, admin_id)

    async def list_admins(self) -> Sequence[Admin]:
        result = await self.db.execute(select(Admin).order_by(Admin.id))
        return result.scalars().all()

    async def create_initial_admin(self, username: str, password: str, display_name: str) -> Admin | None:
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
        self.db.add(admin)
        try:
            await self.db.commit()
        except IntegrityError:
            await self.db.rollback()
            return None
        return admin

    async def create_admin(self, username: str, password: str, display_name: str) -> Admin | None:
        admin = Admin(
            username=username,
            password_hash=hash_password(password),
            display_name=display_name or None,
        )
        self.db.add(admin)
        try:
            await self.db.commit()
        except IntegrityError:
            await self.db.rollback()
            return None
        return admin

    # ── 已接入应用 ────────────────────────────────────────────────────────
    async def client_by_client_id(self, client_id: str) -> Client | None:
        result = await self.db.execute(select(Client).where(Client.client_id == client_id))
        return result.scalar_one_or_none()

    async def client_by_id(self, client_pk: int) -> Client | None:
        return await self.db.get(Client, client_pk)

    async def list_clients(self, *, enabled_only: bool = False) -> Sequence[Client]:
        stmt = select(Client)
        if enabled_only:
            stmt = stmt.where(Client.enabled.is_(True))
        result = await self.db.execute(stmt.order_by(Client.id))
        return result.scalars().all()

    # ── 应用接入申请 ──────────────────────────────────────────────────────
    async def create_client_request(self, data: ClientRequestData, ip: str) -> ClientRequest:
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
        self.db.add(record)
        await self.db.commit()
        return record

    async def client_request_by_public_id(self, public_id: str) -> ClientRequest | None:
        result = await self.db.execute(select(ClientRequest).where(ClientRequest.public_id == public_id))
        return result.scalar_one_or_none()

    async def list_client_requests(self, status: str | None = None) -> Sequence[ClientRequest]:
        stmt = select(ClientRequest)
        if status:
            stmt = stmt.where(ClientRequest.status == status)
        result = await self.db.execute(stmt.order_by(ClientRequest.id.desc()))
        return result.scalars().all()

    async def review_client_request(
        self,
        request_id: int,
        action: str,
        note: str,
        reviewer: str,
    ) -> tuple[str, Client | None]:
        """审核接入申请；批准时在同一个事务内生成 OAuth 客户端。"""
        record = await self.db.get(ClientRequest, request_id)
        if record is None:
            return "missing", None
        if record.status != "pending":
            return "not_pending", None
        client: Client | None = None
        record.status = "approved" if action == "approve" else "rejected"
        record.review_note = note or None
        record.reviewed_by = reviewer
        record.reviewed_at = utc_now()
        if action == "approve":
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
                created_by=reviewer,
            )
            self.db.add(client)
            record.client_id = client_id
        await self.db.commit()
        return "ok", client

    # ── 用户应用授权 ──────────────────────────────────────────────────────
    async def grant(self, user_id: int, client_pk: int) -> UserGrant | None:
        result = await self.db.execute(
            select(UserGrant).where(UserGrant.user_id == user_id, UserGrant.client_pk == client_pk),
        )
        return result.scalar_one_or_none()

    async def is_approved(self, user_id: int, client_pk: int) -> bool:
        record = await self.grant(user_id, client_pk)
        return record is not None and record.status == "approved"

    async def user_grant_rows(self, user_id: int) -> list[tuple[UserGrant, Client]]:
        stmt = (
            select(UserGrant, Client)
            .join(Client, UserGrant.client_pk == Client.id)
            .where(UserGrant.user_id == user_id)
            .order_by(UserGrant.id.desc())
        )
        result = await self.db.execute(stmt)
        return list(result.all())

    async def grant_rows(self, status: str | None = None) -> list[tuple[UserGrant, str, str]]:
        stmt = (
            select(UserGrant, User.username, Client.name)
            .join(User, UserGrant.user_id == User.id)
            .join(Client, UserGrant.client_pk == Client.id)
        )
        if status:
            stmt = stmt.where(UserGrant.status == status)
        result = await self.db.execute(stmt.order_by(UserGrant.id.desc()))
        return list(result.all())

    async def request_grant(self, user_id: int, client_pk: int, reason: str) -> str:
        record = await self.grant(user_id, client_pk)
        if record is None:
            self.db.add(UserGrant(user_id=user_id, client_pk=client_pk, status="pending", reason=reason or None))
            await self.db.commit()
            return "ok"
        if record.status in {"pending", "approved"}:
            return "exists"
        record.status = "pending"
        record.reason = reason or None
        record.review_note = None
        record.reviewed_at = None
        await self.db.commit()
        return "ok"

    async def review_grant(self, grant_id: int, action: str, note: str, reviewer: str) -> str:
        record = await self.db.get(UserGrant, grant_id)
        if record is None:
            return "missing"
        if action == "revoke":
            if record.status != "approved":
                return "not_approved"
            record.status = "revoked"
        else:
            if record.status != "pending":
                return "not_pending"
            record.status = "approved" if action == "approve" else "rejected"
        record.review_note = note or None
        record.reviewed_by = reviewer
        record.reviewed_at = utc_now()
        await self.db.commit()
        return "ok"

    # ── 通用状态切换与登录时间 ────────────────────────────────────────────
    async def set_active(self, kind: str, entity_id: int, active: bool) -> bool:
        model = {"user": User, "admin": Admin, "client": Client}[kind]
        record = await self.db.get(model, entity_id)
        if record is None:
            return False
        record.is_active = active  # type: ignore[attr-defined]
        if kind == "client":
            record.enabled = active  # type: ignore[attr-defined]
        await self.db.commit()
        return True

    async def touch_login(self, kind: str, account: User | Admin) -> None:
        account.last_login_at = utc_now()
        await self.db.commit()

    # ── 审计 ──────────────────────────────────────────────────────────────
    async def audit(
        self,
        event_type: str,
        actor_type: str,
        *,
        actor: str | None = None,
        target: str | None = None,
        ip: str | None = None,
        detail: dict[str, object] | None = None,
    ) -> None:
        self.db.add(
            AuditEvent(
                event_type=event_type,
                actor_type=actor_type,
                actor=actor,
                target=target,
                client_ip=ip,
                detail=detail,
            ),
        )
        await self.db.commit()
