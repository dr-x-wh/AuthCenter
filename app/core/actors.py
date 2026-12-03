"""标准列中的主体标识解析。

``created_by`` / ``updated_by`` 是 uuid 而非外键：用户与管理员为两套独立账号表，
审计主体还可能是外部应用或匿名自助。没有登录主体的动作统一写系统保留主体。
"""

from uuid import UUID

# 系统 / 匿名 / 自助动作的保留主体：自助注册、匿名接入申请、初始管理员向导、
# 系统自动产生的审计流水。全零 uuid 不会被 gen_random_uuid() 生成，永不与真实账号冲突。
SYSTEM_ACTOR_ID = UUID("00000000-0000-0000-0000-000000000000")


def parse_uuid(value: str) -> UUID | None:
    """解析外部传入的 UUID 字符串；非法值返回 None 由调用方按「对象不存在」处理。"""
    try:
        return UUID(value)
    except (AttributeError, TypeError, ValueError):
        return None
