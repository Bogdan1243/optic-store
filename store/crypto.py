"""
Authenticated encryption helper for sensitive prescription fields (Art. 9 GDPR).

Uses standard-library RFC 8439 ChaCha20 + HMAC-SHA256 (Encrypt-then-MAC) so it has
zero external binary dependencies. Key is read from ``RX_ENCRYPTION_KEY`` or derived
from Django's ``SECRET_KEY`` via SHA-256 domain separation.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import struct
from django.conf import settings

_PREFIX = "rx1$"


def _get_keys() -> tuple[bytes, bytes]:
    raw_key = getattr(settings, "RX_ENCRYPTION_KEY", "") or os.getenv("RX_ENCRYPTION_KEY", "")
    if raw_key:
        master = hashlib.sha256(raw_key.encode("utf-8")).digest()
    else:
        secret = (getattr(settings, "SECRET_KEY", "") or "fallback-dev-key").encode("utf-8")
        master = hashlib.sha256(b"imagister-rx-v1:" + secret).digest()
    enc_key = hashlib.sha256(b"enc:" + master).digest()
    mac_key = hashlib.sha256(b"mac:" + master).digest()
    return enc_key, mac_key


def _rotl32(v: int, c: int) -> int:
    return ((v << c) & 0xFFFFFFFF) | (v >> (32 - c))


def _quarter_round(x: list[int], a: int, b: int, c: int, d: int) -> None:
    x[a] = (x[a] + x[b]) & 0xFFFFFFFF
    x[d] = _rotl32(x[d] ^ x[a], 16)
    x[c] = (x[c] + x[d]) & 0xFFFFFFFF
    x[b] = _rotl32(x[b] ^ x[c], 12)
    x[a] = (x[a] + x[b]) & 0xFFFFFFFF
    x[d] = _rotl32(x[d] ^ x[a], 8)
    x[c] = (x[c] + x[d]) & 0xFFFFFFFF
    x[b] = _rotl32(x[b] ^ x[c], 7)


def _chacha20_block(key: bytes, counter: int, nonce: bytes) -> bytes:
    constants = (0x61707865, 0x3320646E, 0x79622D32, 0x6B206574)
    key_words = struct.unpack("<8I", key)
    nonce_words = struct.unpack("<3I", nonce)
    state = list(constants + key_words + (counter,) + nonce_words)
    working = state[:]
    for _ in range(10):
        _quarter_round(working, 0, 4, 8, 12)
        _quarter_round(working, 1, 5, 9, 13)
        _quarter_round(working, 2, 6, 10, 14)
        _quarter_round(working, 3, 7, 11, 15)
        _quarter_round(working, 0, 5, 10, 15)
        _quarter_round(working, 1, 6, 11, 12)
        _quarter_round(working, 2, 7, 8, 13)
        _quarter_round(working, 3, 4, 9, 14)
    out = [(working[i] + state[i]) & 0xFFFFFFFF for i in range(16)]
    return struct.pack("<16I", *out)


def _chacha20_xor(key: bytes, nonce: bytes, data: bytes) -> bytes:
    result = bytearray()
    for block_idx in range((len(data) + 63) // 64):
        keystream = _chacha20_block(key, block_idx + 1, nonce)
        chunk = data[block_idx * 64 : (block_idx + 1) * 64]
        result.extend(b ^ k for b, k in zip(chunk, keystream))
    return bytes(result)


def encrypt_rx_value(value: str | None) -> str | None:
    """Encrypts a prescription string value; returns None/empty unchanged."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return ""
    if text.startswith(_PREFIX):
        return text

    enc_key, mac_key = _get_keys()
    nonce = os.urandom(12)
    ciphertext = _chacha20_xor(enc_key, nonce, text.encode("utf-8"))
    tag = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()[:16]
    token = base64.urlsafe_b64encode(nonce + ciphertext + tag).decode("ascii")
    return f"{_PREFIX}{token}"


def decrypt_rx_value(value: str | None) -> str:
    """Decrypts a stored prescription value. Handles legacy plaintext safely."""
    if not value:
        return ""
    text = str(value)
    if not text.startswith(_PREFIX):
        return text

    raw = base64.urlsafe_b64decode(text[len(_PREFIX) :].encode("ascii"))
    if len(raw) < 28:
        raise ValueError("Invalid encrypted prescription payload")
    nonce, ciphertext, tag = raw[:12], raw[12:-16], raw[-16:]
    _, mac_key = _get_keys()
    expected_tag = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(tag, expected_tag):
        raise ValueError("Tampered or invalid prescription MAC")
    enc_key, _ = _get_keys()
    return _chacha20_xor(enc_key, nonce, ciphertext).decode("utf-8")
