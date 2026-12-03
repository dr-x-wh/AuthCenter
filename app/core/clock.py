"""统一时间源：应用层负责写入时间，数据库不设触发器。"""

from datetime import UTC, datetime


def utc_now() -> datetime:
    """返回带 UTC 时区的当前时间，用于写入 timestamptz 列。"""
    return datetime.now(UTC)
