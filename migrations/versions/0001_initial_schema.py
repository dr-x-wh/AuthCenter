"""initial unified-auth schema

一版成型：用户、管理员（两套独立账号）、已接入应用、应用接入申请、
用户应用授权、审计流水。开发阶段不承载生产数据，结构演进统一收敛在
单一初始迁移中。

全表统一标准列：
- ``id``           ``uuid`` 主键，``gen_random_uuid()`` 由数据库生成 UUIDv4；
- ``created_by``   ``uuid`` NOT NULL，创建主体（不建外键）；
- ``created_time`` ``timestamptz`` NOT NULL DEFAULT now()；
- ``updated_by``   ``uuid`` NULL，最后更新主体；
- ``updated_time`` ``timestamptz`` NULL，最后更新时间。
时间以带时区的时刻存储，连接时区固定 Asia/Shanghai（见 extensions/postgres.py）。

约束分层：
- 数据库层：主键、非空、默认值、唯一约束（本文件全部显式声明）；
- 应用层：引用完整性（不建外键）、字段格式/长度/状态枚举（不建 CHECK）、
  updated_time 维护（不建触发器）。

Revision ID: 0001
Revises:
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UUID4 = sa.text("gen_random_uuid()")
_NOW = sa.text("now()")
_TRUE = sa.text("true")
_FALSE = sa.text("false")
_EMPTY_JSONB = sa.text("'[]'::jsonb")
_PENDING = sa.text("'pending'")


def _timestamptz() -> sa.DateTime:
    """为每个列返回独立的 timestamptz 类型实例。"""
    return sa.DateTime(timezone=True)


def _standard_columns() -> list[sa.Column]:
    """6 张表固定的 5 个标准列；id 的 UUIDv4 与 created_time 的当前时间均落库为默认值。"""
    return [
        sa.Column("id", sa.Uuid(), server_default=_UUID4, nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_time", _timestamptz(), server_default=_NOW, nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("updated_time", _timestamptz(), nullable=True),
    ]


def upgrade() -> None:
    op.create_table(
        "auth_users",
        *_standard_columns(),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("password_hash", sa.String(length=300), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("display_name", sa.String(length=200), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=_TRUE, nullable=False),
        sa.Column("last_login_at", _timestamptz(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_auth_users"),
        sa.UniqueConstraint("username", name="uq_auth_users_username"),
    )

    op.create_table(
        "auth_admins",
        *_standard_columns(),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("password_hash", sa.String(length=300), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=_TRUE, nullable=False),
        sa.Column("is_initial", sa.Boolean(), server_default=_FALSE, nullable=False),
        sa.Column("last_login_at", _timestamptz(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_auth_admins"),
        sa.UniqueConstraint("username", name="uq_auth_admins_username"),
    )

    op.create_table(
        "auth_clients",
        *_standard_columns(),
        sa.Column("client_id", sa.String(length=120), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("home_url", sa.String(length=2000), nullable=False),
        sa.Column("redirect_uris", postgresql.JSONB(), server_default=_EMPTY_JSONB, nullable=False),
        sa.Column("contact_name", sa.String(length=150), nullable=True),
        sa.Column("contact_email", sa.String(length=320), nullable=True),
        sa.Column("enabled", sa.Boolean(), server_default=_TRUE, nullable=False),
        sa.Column("source_request", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_auth_clients"),
        sa.UniqueConstraint("client_id", name="uq_auth_clients_client_id"),
    )

    op.create_table(
        "auth_client_requests",
        *_standard_columns(),
        sa.Column("public_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("home_url", sa.String(length=2000), nullable=False),
        sa.Column("redirect_uris", postgresql.JSONB(), server_default=_EMPTY_JSONB, nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("contact_name", sa.String(length=150), nullable=False),
        sa.Column("contact_email", sa.String(length=320), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default=_PENDING, nullable=False),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("reviewed_by", sa.String(length=150), nullable=True),
        sa.Column("reviewed_at", _timestamptz(), nullable=True),
        sa.Column("client_id", sa.String(length=120), nullable=True),
        sa.Column("submitted_ip", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_auth_client_requests"),
        sa.UniqueConstraint("public_id", name="uq_auth_client_requests_public_id"),
    )

    op.create_table(
        "auth_user_grants",
        *_standard_columns(),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("client_pk", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default=_PENDING, nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("reviewed_by", sa.String(length=150), nullable=True),
        sa.Column("reviewed_at", _timestamptz(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_auth_user_grants"),
        sa.UniqueConstraint("user_id", "client_pk", name="uq_auth_user_grants_pair"),
    )

    op.create_table(
        "auth_audit_events",
        *_standard_columns(),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("actor_type", sa.String(length=20), nullable=False),
        sa.Column("actor", sa.String(length=150), nullable=True),
        sa.Column("target", sa.Text(), nullable=True),
        sa.Column("client_ip", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_auth_audit_events"),
    )


def downgrade() -> None:
    op.drop_table("auth_audit_events")
    op.drop_table("auth_user_grants")
    op.drop_table("auth_client_requests")
    op.drop_table("auth_clients")
    op.drop_table("auth_admins")
    op.drop_table("auth_users")
