# -*- coding: utf-8 -*-
"""End-to-end encryption helpers for the shared sync location (v1.5).

Everything placed in the shared folder (snapshots, device metas and photo blobs) is
encrypted with AES-256-GCM using a key derived from a passphrase both devices know.
The shared folder only stores the KDF salt and a key verifier, never the passphrase.

File envelope::

    b"OLUE1" | nonce (12 bytes) | tag (16 bytes) | ciphertext
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os

MAGIC = b"OLUE1"
CONFIG_NAME = "sync_e2ee.json"
KDF_ITER = 200_000
MIN_PASS_LEN = 6
_AAD = b"olu-e2ee-v1"


def _aes():
    from Crypto.Cipher import AES
    return AES


def derive_key(passphrase: str, salt: bytes, iters: int = KDF_ITER) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, int(iters), dklen=32)


def verifier(key: bytes) -> str:
    return hmac.new(key, b"olu-sync-e2ee-check-v1", hashlib.sha256).hexdigest()


def make_config(passphrase: str) -> tuple:
    """Return ``(config_dict, key)`` for a brand new encrypted folder."""
    salt = os.urandom(16)
    key = derive_key(passphrase, salt, KDF_ITER)
    cfg = {
        "v": 1, "app": "恋爱日志", "kdf": "pbkdf2_sha256",
        "iter": KDF_ITER, "salt": salt.hex(), "check": verifier(key),
    }
    return cfg, key


def key_from_config(cfg, passphrase: str):
    """Return the 32-byte key when ``passphrase`` matches the folder config, else None."""
    try:
        if not isinstance(cfg, dict) or int(cfg.get("v") or 0) != 1:
            return None
        salt = bytes.fromhex(str(cfg.get("salt") or ""))
        iters = int(cfg.get("iter") or KDF_ITER)
        if len(salt) < 8 or iters < 10_000:
            return None
        key = derive_key(passphrase, salt, iters)
        return key if hmac.compare_digest(verifier(key), str(cfg.get("check") or "")) else None
    except Exception:
        return None


def encrypt_bytes(key: bytes, data: bytes) -> bytes:
    AES = _aes()
    nonce = os.urandom(12)
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
    cipher.update(_AAD)
    ct, tag = cipher.encrypt_and_digest(data)
    return MAGIC + nonce + tag + ct


def decrypt_bytes(key: bytes, blob: bytes) -> bytes:
    if not blob or blob[:len(MAGIC)] != MAGIC:
        raise ValueError("不是加密文件")
    body = blob[len(MAGIC):]
    if len(body) < 28:
        raise ValueError("加密文件已损坏")
    nonce, tag, ct = body[:12], body[12:28], body[28:]
    AES = _aes()
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
    cipher.update(_AAD)
    return cipher.decrypt_and_verify(ct, tag)


def is_encrypted_blob(blob: bytes) -> bool:
    return bool(blob) and blob[:len(MAGIC)] == MAGIC


def config_to_bytes(cfg: dict) -> bytes:
    return json.dumps(cfg, ensure_ascii=False).encode("utf-8")


def config_from_bytes(raw: bytes) -> dict:
    try:
        cfg = json.loads(raw.decode("utf-8"))
    except Exception:
        raise ValueError("同步位置里的加密配置已损坏")
    if not isinstance(cfg, dict) or cfg.get("app") != "恋爱日志" or int(cfg.get("v") or 0) != 1:
        raise ValueError("同步位置里的加密配置版本不受支持")
    return cfg
