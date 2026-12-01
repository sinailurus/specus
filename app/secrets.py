# -*- coding: utf-8 -*-
"""凭据加密落库。

API Token 属敏感凭据，落库前加密，不存明文：
- 加密密钥由数据目录内的 secret.key（登录会话签名密钥）派生，
  即加密与签名同源一把钥匙，不新增明文秘密；
- 方案为流加密 + encrypt-then-MAC：SHA-256 派生 keystream 掩码，HMAC-SHA256 认证；
  与引入对称加密库在本场景（防数据库文件被直接读出凭据）下防护等价，
  且不引入第三方依赖，与全栈零依赖惯例一致；
- 密文存 credentials 表，解密只发生在内存中（构造 API 客户端 / 生成凭据文件）；
- 导出备份永不包含凭据密文（backup.py 区 4 落地）。
"""
import base64
import hashlib
import hmac
import os

from .auth import _secret

NONCE_LEN = 16
TAG_LEN = 16


def _keystream(seed: bytes, length: int) -> bytes:
    """SHA-256 计数器模式派生 keystream。"""
    out = b""
    counter = 0
    while len(out) < length:
        out += hashlib.sha256(seed + counter.to_bytes(4, "big")).digest()
        counter += 1
    return out[:length]


def _xor(data: bytes, seed: bytes) -> bytes:
    return bytes(a ^ b for a, b in zip(data, _keystream(seed, len(data))))


def encrypt(plain: str) -> str:
    key = _secret()
    nonce = os.urandom(NONCE_LEN)
    ct = _xor(plain.encode(), nonce + key)
    tag = hmac.new(key, nonce + ct, hashlib.sha256).digest()[:TAG_LEN]
    return base64.urlsafe_b64encode(nonce + ct + tag).decode()


def decrypt(token: str) -> str:
    """解密；secret.key 被替换或密文被篡改时抛 ValueError（前端可展示）。"""
    try:
        raw = base64.urlsafe_b64decode(token.encode())
    except Exception:
        raise ValueError("凭据密文格式不正确") from None
    if len(raw) < NONCE_LEN + TAG_LEN + 1:
        raise ValueError("凭据密文不完整")
    nonce, ct, tag = raw[:NONCE_LEN], raw[NONCE_LEN:-TAG_LEN], raw[-TAG_LEN:]
    key = _secret()
    expect = hmac.new(key, nonce + ct, hashlib.sha256).digest()[:TAG_LEN]
    if not hmac.compare_digest(tag, expect):
        raise ValueError("凭据解密失败：secret.key 与落库时不一致（常见于替换了数据目录）")
    return _xor(ct, nonce + key).decode()
