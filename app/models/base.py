"""ORM 基类与全表统一的标准列。

每张业务表固定携带 5 列（与 ``0001`` 迁移严格对应）：

- ``id``           ``uuid``         主键，数据库端 ``gen_random_uuid()`` 生成 UUIDv4；
- ``created_by``   ``uuid``         必填，创建主体；
- ``created_time`` ``timestamptz``  必填，数据库 ``now()`` 默认值；
- ``updated_by``   ``uuid``         可空，最后更新主体；
- ``updated_time`` ``timestamptz``  可空，最后更新时间。

约束分层保持不变：
- **数据库层**：主键、非空、默认值、唯一约束；时间以 ``timestamptz`` 存储，
  连接固定 ``Asia/Shanghai`` 时区，按上海时间呈现；
- **应用层**：引用完整性（``created_by`` / ``updated_by`` 不建外键，
  用户与管理员是两套独立账号空间）、字段格式与状态枚举、
  ``updated_time`` 由 SQLAlchemy ``onupdate`` 维护（不建触发器）。
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Uuid, func, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class StandardColumnsMixin:
    """6 张业务表共用标准列；子类仍需用 ``PrimaryKeyConstraint`` 命名主键。"""

    id: Mapped[UUID] = mapped_column(Uuid, server_default=text("gen_random_uuid()"), nullable=False)
    created_by: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    created_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    updated_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), onupdate=func.now(), nullable=True)
