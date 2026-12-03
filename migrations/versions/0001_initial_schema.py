"""initial unified-auth schema

一版成型：用户、管理员（两套独立账号）、已接入应用、应用接入申请、
用户应用授权、审计流水。开发阶段不承载生产数据，结构演进统一收敛在
单一初始迁移中。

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

_NOW = sa.text("now()")


def _timestamptz() -> sa.DateTime:
    """为每个列返回独立的 timestamptz 类型实例。"""
    return sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "auth_users",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("username", sa.String(length=150), nullable=False),
        sa.Column("password_hash", sa.String(length=300), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("display_name", sa.String(length=200), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_login_at", _timestamptz(), nullable=True),
        sa.Column("created_at", _timestamptz(), server_default=_NOW, nullable=False),
        sa.Column("updated_at", _timestamptz(), server_default=_NOW, nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("username", name="uq_auth_users_username"),
    )

    op.create_table(
        "auth_admins",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("username", sa.String(length=150), nullable=False),
        sa.Column("password_hash", sa.String(length=300), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("is_initial", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("last_login_at", _timestamptz(), nullable=True),
        sa.Column("created_at", _timestamptz(), server_default=_NOW, nullable=False),
        sa.Column("updated_at", _timestamptz(), server_default=_NOW, nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("username", name="uq_auth_admins_username"),
    )

    op.create_table(
        "auth_clients",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("client_id", sa.String(length=120), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("home_url", sa.String(length=2000), nullable=False),
        sa.Column("redirect_uris", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("contact_name", sa.String(length=150), nullable=True),
        sa.Column("contact_email", sa.String(length=320), nullable=True),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("source_request", sa.String(length=64), nullable=True),
        sa.Column("created_by", sa.String(length=150), nullable=True),
        sa.Column("created_at", _timestamptz(), server_default=_NOW, nullable=False),
        sa.Column("updated_at", _timestamptz(), server_default=_NOW, nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("client_id", name="uq_auth_clients_client_id"),
    )

    op.create_table(
        "auth_client_requests",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("home_url", sa.String(length=2000), nullable=False),
        sa.Column("redirect_uris", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("contact_name", sa.String(length=150), nullable=False),
        sa.Column("contact_email", sa.String(length=320), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("reviewed_by", sa.String(length=150), nullable=True),
        sa.Column("reviewed_at", _timestamptz(), nullable=True),
        sa.Column("client_id", sa.String(length=120), nullable=True),
        sa.Column("submitted_ip", sa.String(length=64), nullable=True),
        sa.Column("created_at", _timestamptz(), server_default=_NOW, nullable=False),
        sa.Column("updated_at", _timestamptz(), server_default=_NOW, nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id", name="uq_auth_client_requests_public_id"),
    )
    op.create_index("ix_auth_client_requests_status", "auth_client_requests", ["status"], unique=False)

    op.create_table(
        "auth_user_grants",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("client_pk", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("reviewed_by", sa.String(length=150), nullable=True),
        sa.Column("reviewed_at", _timestamptz(), nullable=True),
        sa.Column("created_at", _timestamptz(), server_default=_NOW, nullable=False),
        sa.Column("updated_at", _timestamptz(), server_default=_NOW, nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["auth_users.id"], name="fk_auth_user_grants_user", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["client_pk"],
            ["auth_clients.id"],
            name="fk_auth_user_grants_client",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "client_pk", name="uq_auth_user_grants_pair"),
    )
    op.create_index("ix_auth_user_grants_status", "auth_user_grants", ["status"], unique=False)

    op.create_table(
        "auth_audit_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("actor_type", sa.String(length=20), nullable=False),
        sa.Column("actor", sa.String(length=150), nullable=True),
        sa.Column("target", sa.Text(), nullable=True),
        sa.Column("client_ip", sa.String(length=64), nullable=True),
        sa.Column("detail", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", _timestamptz(), server_default=_NOW, nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("auth_audit_events")
    op.drop_table("auth_user_grants")
    op.drop_table("auth_client_requests")
    op.drop_table("auth_clients")
    op.drop_table("auth_admins")
    op.drop_table("auth_users")
