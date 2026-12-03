"""应用层字段校验：数据库不设 CHECK / 外键 / 触发器，规则全部在此收敛。

约束分层约定：
- 落库（DDL）：主键、非空、默认值、唯一约束、索引；
- 应用层：字段格式与长度、状态枚举、URL 合法性、跨表引用完整性、时间戳维护。
"""

import re
from urllib.parse import urlsplit

USERNAME_PATTERN = re.compile(r"[A-Za-z0-9_.-]{3,64}")
PROOF_PATTERN = re.compile(r"[A-Za-z0-9\-._~]{43,128}")
CHALLENGE_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
MAX_REDIRECT_URIS = 10

# 与实体列宽对齐：超长输入在应用层拒绝，不依赖数据库抛 DataError。
MAX_LENGTHS = {
    "username": 64,
    "password": 128,
    "email": 320,
    "display_name": 200,
    "name": 200,
    "home_url": 2000,
    "redirect_uri": 2000,
    "contact_name": 150,
    "contact_email": 320,
    "description": 4000,
    "purpose": 4000,
    "reason": 2000,
    "note": 2000,
    "state": 512,
}

FIELD_LABELS = {
    "username": "用户名",
    "password": "密码",
    "email": "邮箱",
    "display_name": "显示名称",
    "name": "应用名称",
    "home_url": "应用首页地址",
    "redirect_uri": "回调地址",
    "contact_name": "联系人",
    "contact_email": "联系邮箱",
    "description": "应用说明",
    "purpose": "接入用途",
    "reason": "申请理由",
    "note": "审核备注",
    "state": "state",
}


class Status:
    """状态枚举：数据库不设 CHECK，取值由应用层集中定义。"""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    REVOKED = "revoked"


class Result:
    """仓储操作结果码，避免各层散落字符串字面量。"""

    OK = "ok"
    EXISTS = "exists"
    MISSING = "missing"
    NOT_PENDING = "not_pending"
    NOT_APPROVED = "not_approved"
    INVALID_REFERENCE = "invalid_reference"


ACTOR_TYPES = frozenset({"user", "admin", "client", "anonymous"})


def length_error(field: str, value: str) -> str:
    """校验单个字段长度，返回错误文案（空串表示通过）。"""
    limit = MAX_LENGTHS[field]
    if len(value) > limit:
        return f"{FIELD_LABELS[field]}不能超过 {limit} 个字符"
    return ""


def username_error(value: str) -> str:
    if USERNAME_PATTERN.fullmatch(value) is None:
        return "用户名需为 3-64 位字母、数字、下划线、点或连字符"
    return ""


def password_error(value: str, minimum: int) -> str:
    if len(value) < minimum:
        return f"密码至少 {minimum} 位"
    return length_error("password", value)


def email_error(value: str) -> str:
    if "@" not in value or value.startswith("@") or value.endswith("@"):
        return "邮箱格式不正确"
    return length_error("email", value)


def valid_http_url(value: str, *, https_only: bool = False) -> bool:
    """绝对 http(s) 地址，不含 fragment 与内嵌凭据。"""
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return False
    if parts.fragment or parts.username or parts.password:
        return False
    return not (https_only and parts.scheme != "https")


def parse_redirect_uris(raw: str, *, https_only: bool = False) -> tuple[list[str], str]:
    """解析并校验回调地址白名单，返回 (去重后的列表, 错误文案)。"""
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if not lines:
        return [], "请至少填写一个回调地址"
    if len(lines) > MAX_REDIRECT_URIS:
        return [], f"回调地址最多 {MAX_REDIRECT_URIS} 个"
    unique = list(dict.fromkeys(lines))
    for uri in unique:
        if error := length_error("redirect_uri", uri):
            return [], error
        if not valid_http_url(uri, https_only=https_only):
            return [], f"回调地址不合法（需为不含 # 的 http/https 绝对地址）：{uri}"
    return unique, ""


def validate_fields(values: dict[str, str]) -> str:
    """按字段表批量校验长度，返回第一条错误。"""
    for field, value in values.items():
        if error := length_error(field, value):
            return error
    return ""
