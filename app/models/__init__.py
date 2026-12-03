"""集中导出 ORM 模型，供 Alembic 的 target_metadata 收集全部表。"""

from .base import Base
from .entities import Admin, AuditEvent, Client, ClientRequest, User, UserGrant

__all__ = [
    "Admin",
    "AuditEvent",
    "Base",
    "Client",
    "ClientRequest",
    "User",
    "UserGrant",
]
