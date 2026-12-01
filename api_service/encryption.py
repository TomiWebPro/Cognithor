"""Application-layer AES-256-GCM payload encryption (#474).

The bulk-encryption key is HMAC-SHA256(server_secret, jwt): the bearer JWT
alone never suffices to decrypt. ``server_secret`` is the rotatable
``encryption_key`` config slot — it never travels on the wire — and the JWT
stays purely an authentication credential. Ciphertext is bound to its context
(HTTP method + path) as AES-GCM AAD, so a captured body cannot be replayed
against a different endpoint.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_TRANSPORT_KEY_TTL_SECONDS = 300.0
_cached_server_key: str | None = None
_cached_server_key_at: float = 0.0


def derive_key(jwt: str, server_secret: str) -> bytes:
    """Derive the per-token AES-256-GCM key. Fails closed without the secret."""
    if not server_secret:
        raise ValueError("derive_key requires a server-side secret, not just the JWT")
    if not jwt:
        raise ValueError("derive_key requires a bearer token")
    return hmac.new(server_secret.encode("utf-8"), jwt.encode("utf-8"), hashlib.sha256).digest()


def request_aad(method: str, path: str) -> bytes:
    """Bind ciphertext to the endpoint that produced it (#474)."""
    return f"{(method or '').upper()}:{(path or '')}".encode("utf-8")


def encrypt_payload(plaintext: str, key: bytes, aad: bytes | None = None) -> dict:
    aesgcm = AESGCM(key)
    iv = os.urandom(12)
    ct = aesgcm.encrypt(iv, plaintext.encode(), aad)
    return {
        "iv": base64.b64encode(iv).decode(),
        "data": base64.b64encode(ct).decode(),
    }


def decrypt_payload(payload: dict, key: bytes, aad: bytes | None = None) -> str:
    aesgcm = AESGCM(key)
    iv = base64.b64decode(payload["iv"])
    ct = base64.b64decode(payload["data"])
    return aesgcm.decrypt(iv, ct, aad).decode()


def load_server_key() -> str:
    """Return the server-side transport secret, get-or-creating it (#474).

    Cached for a few minutes; rotation takes effect after the TTL. Raises
    instead of returning a guess so the middleware fails closed.
    """
    global _cached_server_key, _cached_server_key_at
    now = time.monotonic()
    if _cached_server_key and (now - _cached_server_key_at) < _TRANSPORT_KEY_TTL_SECONDS:
        return _cached_server_key

    override = os.environ.get("COGNITHOR_TRANSPORT_KEY", "").strip()
    if override:
        _cached_server_key, _cached_server_key_at = override, now
        return override

    # Lazy import: api_service.database must never import this module.
    from api_service.database import ApiConfigManager

    mgr = ApiConfigManager()
    row = mgr._svc.query_one("SELECT value FROM api_config WHERE key = ?", ("encryption_key",))
    if row is not None and (row["value"] or "").strip():
        _cached_server_key, _cached_server_key_at = row["value"].strip(), now
        return _cached_server_key

    import secrets as _secrets

    fresh = _secrets.token_hex(32)
    mgr._svc.execute(
        "INSERT INTO api_config (key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
        ("encryption_key", fresh),
    )
    _cached_server_key, _cached_server_key_at = fresh, now
    return fresh


def clear_server_key_cache() -> None:
    """Drop the cached transport secret (tests, key rotation)."""
    global _cached_server_key, _cached_server_key_at
    _cached_server_key, _cached_server_key_at = None, 0.0
