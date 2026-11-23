"""Zero-dependency RFC 4226 / RFC 6238 TOTP implementation for Admin 2FA."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote


def generate_totp_secret(length: int = 20) -> str:
    """Generates a Base32-encoded random TOTP secret."""
    raw = secrets.token_bytes(length)
    return base64.b32encode(raw).decode('ascii').rstrip('=')


def _normalize_b32(secret: str) -> bytes:
    cleaned = secret.strip().replace(' ', '').upper()
    pad = (-len(cleaned)) % 8
    return base64.b32decode(cleaned + ('=' * pad))


def get_totp_token(secret: str, for_time: int | None = None, step: int = 30, digits: int = 6) -> str:
    """Computes the 6-digit TOTP token for a given UNIX timestamp."""
    key = _normalize_b32(secret)
    ts = int(time.time()) if for_time is None else int(for_time)
    counter = ts // step
    msg = struct.pack('>Q', counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = struct.unpack('>I', digest[offset : offset + 4])[0] & 0x7FFFFFFF
    otp = binary % (10 ** digits)
    return str(otp).zfill(digits)


def verify_totp(secret: str, code: str, window: int = 1, for_time: int | None = None, step: int = 30) -> bool:
    """Verifies a user-supplied 6-digit TOTP code within +/- `window` steps."""
    cleaned_code = (code or '').strip().replace(' ', '')
    if not cleaned_code.isdigit() or len(cleaned_code) != 6:
        return False
    ts = int(time.time()) if for_time is None else int(for_time)
    for offset in range(-window, window + 1):
        candidate = get_totp_token(secret, for_time=ts + (offset * step), step=step)
        if hmac.compare_digest(candidate, cleaned_code):
            return True
    return False


def get_provisioning_uri(secret: str, account_name: str, issuer: str = "Imagister Admin") -> str:
    """Returns an otpauth:// URI compatible with Google Authenticator / 1Password / Authy."""
    label = quote(f"{issuer}:{account_name}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period=30"
