"""统一认证中心数据模型：用户与管理员两套账号完全独立。

约束分层（与 ``0001`` 迁移严格对应）：
- **数据库层**：主键、非空、默认值、唯一约束全部由 DDL 保证；
- **应用层**：引用完整性（无外键）、字段格式与长度、状态枚举、
  ``updated_at`` 时间戳维护（无触发器），见 ``services/validation.py``
  与 ``repositories/store.py``。

因此本模块只做结构映射，不声明 ForeignKey、CHECK 或数据库端业务逻辑。
"""

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, PrimaryKeyConstraint, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin


class User(TimestampMixin, Base):
    """普通用户。公开注册只产生这一类账号，永远不可能获得管理员权限。"""

    __tablename__ = "auth_users"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_auth_users"),
        UniqueConstraint("username", name="uq_auth_users_username"),
    )

    id: Mapped[int] = mapped_column(BigInteger, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(300), nullable=False)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Admin(TimestampMixin, Base):
    """管理员。独立表、独立用户名空间；首个账号由一次性设置向导创建。"""

    __tablename__ = "auth_admins"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_auth_admins"),
        UniqueConstraint("username", name="uq_auth_admins_username"),
    )

    id: Mapped[int] = mapped_column(BigInteger, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(300), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False)
    is_initial: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Client(TimestampMixin, Base):
    """已接入应用（OAuth 客户端）。回调地址精确匹配，不使用正则。"""

    __tablename__ = "auth_clients"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_auth_clients"),
        UniqueConstraint("client_id", name="uq_auth_clients_client_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, autoincrement=True)
    client_id: Mapped[str] = mapped_column(String(120), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    home_url: Mapped[str] = mapped_column(String(2000), nullable=False)
    redirect_uris: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    contact_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False)
    source_request: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(150), nullable=True)


class ClientRequest(TimestampMixin, Base):
    """应用方匿名提交的接入申请，管理员审核通过后生成 Client。"""

    __tablename__ = "auth_client_requests"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_auth_client_requests"),
        UniqueConstraint("public_id", name="uq_auth_client_requests_public_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, autoincrement=True)
    public_id: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    home_url: Mapped[str] = mapped_column(String(2000), nullable=False)
    redirect_uris: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    contact_name: Mapped[str] = mapped_column(String(150), nullable=False)
    contact_email: Mapped[str] = mapped_column(String(320), nullable=False)
    purpose: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), server_default=text("'pending'"), nullable=False)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(150), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    client_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    submitted_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)


class UserGrant(TimestampMixin, Base):
    """用户对应用的授权，同时承载申请与审批流水。只有 approved 可换取授权码。

    ``user_id`` / ``client_pk`` 是应用层维护的逻辑引用：数据库不建外键，
    写入前由 Store 校验两端存在，读取时用显式 JOIN 过滤孤儿记录。
    """

    __tablename__ = "auth_user_grants"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_auth_user_grants"),
        UniqueConstraint("user_id", "client_pk", name="uq_auth_user_grants_pair"),
    )

    id: Mapped[int] = mapped_column(BigInteger, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    client_pk: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(20), server_default=text("'pending'"), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(150), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditEvent(Base):
    """关键业务审计流水；只追加，不更新。"""

    __tablename__ = "auth_audit_events"
    __table_args__ = (PrimaryKeyConstraint("id", name="pk_auth_audit_events"),)

    id: Mapped[int] = mapped_column(BigInteger, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(20), nullable=False)
    actor: Mapped[str | None] = mapped_column(String(150), nullable=True)
    target: Mapped[str | None] = mapped_column(Text, nullable=True)
    client_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
