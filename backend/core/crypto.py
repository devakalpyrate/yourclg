import base64
import hashlib
import hmac
import json
import secrets
from typing import Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from backend.config import DATA_ENCRYPTION_KEY, LOCAL_AUTH_SECRET


def _get_aes256_key() -> bytes:
    """Return a validated 32-byte AES-256 key from DATA_ENCRYPTION_KEY (no weak fallback)."""
    raw = (DATA_ENCRYPTION_KEY or "").strip()
    if not raw:
        raise RuntimeError(
            "DATA_ENCRYPTION_KEY must be set to a random 32-byte hex (64 chars) or base64 key."
        )
    if len(raw) == 64:
        try:
            key = bytes.fromhex(raw)
            if len(key) == 32:
                return key
        except ValueError:
            pass
    try:
        decoded = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
        if len(decoded) == 32:
            return decoded
    except Exception:
        pass
    raise RuntimeError(
        "DATA_ENCRYPTION_KEY is malformed; it must decode to exactly 32 bytes (64 hex chars or 44-char base64)."
    )


# Fail fast at startup if DATA_ENCRYPTION_KEY is missing or invalid
_VALIDATED_AES256_KEY = _get_aes256_key()


def encrypt_text(value: str, max_len: int = 256) -> str:
    """Encrypt a text field using AES-256-GCM with a random 96-bit nonce."""
    clean = (value or "").strip()[:max_len]
    if not clean:
        return ""
    if clean.startswith("aes256gcm."):
        return clean
    nonce = secrets.token_bytes(12)
    ct = AESGCM(_get_aes256_key()).encrypt(nonce, clean.encode("utf-8"), None)
    return "aes256gcm." + base64.urlsafe_b64encode(nonce + ct).decode("ascii")


def decrypt_text(stored: str) -> str:
    """Decrypt an AES-256-GCM encrypted text field (passes through legacy plain text)."""
    val = (stored or "").strip()
    if not val:
        return ""
    if not val.startswith("aes256gcm."):
        return val
    try:
        blob = base64.urlsafe_b64decode(val[len("aes256gcm.") :].encode("ascii"))
        if len(blob) <= 12:
            return ""
        nonce, ct = blob[:12], blob[12:]
        return AESGCM(_get_aes256_key()).decrypt(nonce, ct, None).decode("utf-8")
    except Exception:
        return ""


def hash_email(email: str) -> str:
    """Return a deterministic keyed HMAC-SHA256 blind index for an email address."""
    clean = (email or "").strip().lower()
    if not clean:
        return ""
    return hmac.new(_get_aes256_key(), clean.encode("utf-8"), hashlib.sha256).hexdigest()


def encrypt_phone(phone: str) -> str:
    """Encrypt a phone number using AES-256-GCM with a random 96-bit nonce."""
    return encrypt_text(phone, max_len=20)


def decrypt_phone(stored: str) -> str:
    """Decrypt an AES-256-GCM encrypted phone number (passes through legacy plain text)."""
    return decrypt_text(stored)


def _derive_enc_keys(nonce: bytes) -> tuple[bytes, bytes]:
    enc_key = hashlib.sha256(LOCAL_AUTH_SECRET.encode("utf-8") + b":enc:" + nonce).digest()
    mac_key = hashlib.sha256(LOCAL_AUTH_SECRET.encode("utf-8") + b":mac:" + nonce).digest()
    return enc_key, mac_key


def encrypt_payload(data: dict) -> str:
    """Encrypt a JSON-serializable dict using AES-256-GCM with a random 96-bit nonce."""
    raw = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    nonce = secrets.token_bytes(12)
    ct = AESGCM(_get_aes256_key()).encrypt(nonce, raw, None)
    return "aes256gcm." + base64.urlsafe_b64encode(nonce + ct).decode("ascii")


def decrypt_payload(token: str) -> Optional[dict]:
    """Decrypt an AES-256-GCM payload (with read support for legacy v1. stream+HMAC tokens)."""
    if not token:
        return None
    if token.startswith("aes256gcm."):
        try:
            blob = base64.urlsafe_b64decode(token[len("aes256gcm.") :].encode("ascii"))
            if len(blob) <= 12:
                return None
            nonce, ct = blob[:12], blob[12:]
            raw = AESGCM(_get_aes256_key()).decrypt(nonce, ct, None)
            parsed = json.loads(raw.decode("utf-8"))
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None
    if not token.startswith("v1."):
        return None
    parts = token.split(".")
    if len(parts) != 4:
        return None
    _, b64_nonce, b64_cipher, tag = parts
    try:
        nonce = base64.urlsafe_b64decode(b64_nonce.encode("ascii"))
        cipher = base64.urlsafe_b64decode(b64_cipher.encode("ascii"))
        enc_key, mac_key = _derive_enc_keys(nonce)
        expected_tag = hmac.new(
            mac_key, f"v1.{b64_nonce}.{b64_cipher}".encode("ascii"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected_tag, tag):
            return None
        stream = bytearray()
        counter = 0
        while len(stream) < len(cipher):
            stream.extend(hashlib.sha256(enc_key + counter.to_bytes(4, "big")).digest())
            counter += 1
        raw = bytes(b ^ stream[i] for i, b in enumerate(cipher))
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None
