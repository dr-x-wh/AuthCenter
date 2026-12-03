from datetime import UTC, datetime
from time import time


def utc_now() -> datetime:
    """返回带 UTC 时区的当前时间。

    Returns:
        timezone-aware 的 datetime，用于写入 PostgreSQL 的 timestamptz 列。
    """
    return datetime.now(UTC)


def epoch_now() -> float:
    """返回当前 Unix 时间戳（秒）。

    Returns:
        单调递增无关的墙上时钟时间，用于票据签发时间与过期判断。
    """
    return time()


def iso_now() -> str:
    """返回 ISO 8601 UTC 时间字符串。

    Returns:
        形如 ``2026-12-03T02:04:24.123456+00:00`` 的字符串。
    """
    return utc_now().isoformat()
