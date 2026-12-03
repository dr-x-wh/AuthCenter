"""密码哈希、常量时间比较、不透明令牌与 PKCE 计算（仅标准库）。

scrypt 是内存硬算法，可抵御 GPU/ASIC 暴力破解；不引入 passlib / bcrypt /
argon2，避免给部署增加编译依赖。
"""

import base64
import binascii
import hashlib
import hmac
import secrets
from typing import Final

_ALGORITHM: Final = "scrypt"
_SCRYPT_N: Final = 1 << 14
_SCRYPT_R: Final = 8
_SCRYPT_P: Final = 1
_KEY_LENGTH: Final = 32
_SALT_LENGTH: Final = 16
_MAX_MEMORY: Final = 64 * 1024 * 1024


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def hash_password(password: str) -> str:
    """生成可自校验的 scrypt 密码哈希。"""
    salt = secrets.token_bytes(_SALT_LENGTH)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_KEY_LENGTH,
        maxmem=_MAX_MEMORY,
    )
    return "$".join((_ALGORITHM, str(_SCRYPT_N), str(_SCRYPT_R), str(_SCRYPT_P), _b64encode(salt), _b64encode(derived)))


def verify_password(password: str, encoded: str) -> bool:
    """常量时间校验密码；格式非法返回 False 而非抛异常，避免账号枚举。"""
    try:
        algorithm, n, r, p, salt_b64, hash_b64 = encoded.split("$")
        if algorithm != _ALGORITHM:
            return False
        expected = _b64decode(hash_b64)
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=_b64decode(salt_b64),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
            maxmem=_MAX_MEMORY,
        )
    except (ValueError, binascii.Error, TypeError):
        return False
    return hmac.compare_digest(derived, expected)


def constant_time_compare(left: str, right: str) -> bool:
    """常量时间字符串比较。"""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def new_opaque_token() -> str:
    """256 bit 熵的 URL 安全随机串，用于会话 ID / 授权码 / 访问令牌。"""
    return secrets.token_urlsafe(32)


def new_labeled_token(prefix: str) -> str:
    """带前缀的随机标识，如 ``ac_xxx`` / ``REQ-xxx``。"""
    separator = "-" if prefix.startswith("REQ") else "_"
    return f"{prefix}{separator}{secrets.token_urlsafe(18)}"


def pkce_s256(verifier: str) -> str:
    """计算 PKCE S256 challenge：BASE64URL(SHA256(ASCII(verifier)))。"""
    digest = hashlib.sha256(verifier.encode("ascii", errors="ignore")).digest()
    return _b64encode(digest)
