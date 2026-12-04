"""认证：基于标准库的密码哈希与签名令牌。

不依赖 passlib/bcrypt/python-jose，原因：
1. bcrypt 与 cryptography 在部分平台无预编译 wheel，需 Rust 工具链，抬高部署门槛；
2. stdlib 的 scrypt 已是密码哈希的推荐算法（RFC 7914），强度足够；
3. 令牌用 HMAC-SHA256 签名，单机面板场景无需完整 JWT 生态。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from typing import Optional

from .config import settings

_SCRYPT_N = 2 ** 14
_SCRYPT_R = 8
_SCRYPT_P = 1
_DKLEN = 32


def hash_password(password: str) -> str:
    """返回 scrypt$<salt_hex>$<hash_hex> 格式。"""
    salt = os.urandom(16)
    dk = hashlib.scrypt(
        password.encode(), salt=salt,
        n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_DKLEN,
    )
    return f"scrypt${salt.hex()}${dk.hex()}"


def verify_password(plain: str, hashed: str) -> bool:
    try:
        scheme, salt_hex, hash_hex = hashed.split("$")
        if scheme != "scrypt":
            return False
        dk = hashlib.scrypt(
            plain.encode(), salt=bytes.fromhex(salt_hex),
            n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_DKLEN,
        )
        return hmac.compare_digest(dk.hex(), hash_hex)
    except (ValueError, TypeError):
        return False


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64d(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def create_access_token(subject: str, expires_in: Optional[int] = None) -> str:
    ttl = expires_in if expires_in is not None else settings.access_token_expire_minutes * 60
    payload = {"sub": subject, "exp": int(time.time()) + ttl}
    body = _b64e(json.dumps(payload, separators=(",", ":")).encode())
    sig = _b64e(hmac.new(settings.secret_key.encode(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}"


def decode_token(token: str) -> Optional[str]:
    try:
        body, sig = token.split(".")
        expected = _b64e(
            hmac.new(settings.secret_key.encode(), body.encode(), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(_b64d(body))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload.get("sub")
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None
