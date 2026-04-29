"""對 .env 中敏感欄位做對稱加密 / 解密。

純標準函式庫實作 (HMAC-SHA256-CTR + base64)：
  - 衍生 key K = SHA256(內建 passphrase)
  - 隨機 nonce N（12 bytes）
  - keystream = concat( HMAC-SHA256(K, N || counter_be4) for counter in 0,1,2... )
  - ciphertext = plaintext XOR keystream[:len]
  - 寫出格式：ENC:<urlsafe_b64( N || ciphertext )>

目的：避免 DB 連線資訊在 .env 以明碼形式被直接讀到（local-only 程式，
非高安全等級需求）。發佈時 passphrase 寫死在程式內，使用者拿到的 .env
就算被翻出來也不能直接看出帳密。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import struct

ENC_PREFIX = "ENC:"

# 不要更動，否則所有已加密的舊值都會無法解開。
_PASSPHRASE = b"alrline-license-2026-04-29-secret-passphrase-do-not-change"


def _master_key() -> bytes:
    return hashlib.sha256(_PASSPHRASE).digest()


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out.extend(
            hmac.new(key, nonce + struct.pack(">I", counter), hashlib.sha256).digest()
        )
        counter += 1
    return bytes(out[:length])


def encrypt(plaintext: str) -> str:
    """加密字串，回傳 'ENC:...' 格式。空字串原樣回傳。"""
    if not plaintext:
        return plaintext or ""
    key = _master_key()
    nonce = os.urandom(12)
    pt = plaintext.encode("utf-8")
    ks = _keystream(key, nonce, len(pt))
    ct = bytes(a ^ b for a, b in zip(pt, ks))
    return ENC_PREFIX + base64.urlsafe_b64encode(nonce + ct).decode("ascii")


def decrypt(value: str) -> str:
    """解密 'ENC:...'；非加密格式（無前綴）原樣回傳，便於漸進加密。"""
    if value is None:
        return ""
    s = value.strip()
    if not s:
        return ""
    if not s.startswith(ENC_PREFIX):
        return s
    blob = base64.urlsafe_b64decode(s[len(ENC_PREFIX):].encode("ascii"))
    if len(blob) < 12:
        raise ValueError("加密格式錯誤：blob 太短")
    nonce, ct = blob[:12], blob[12:]
    key = _master_key()
    ks = _keystream(key, nonce, len(ct))
    return bytes(a ^ b for a, b in zip(ct, ks)).decode("utf-8")


def is_encrypted(value: str | None) -> bool:
    return bool(value) and value.strip().startswith(ENC_PREFIX)
