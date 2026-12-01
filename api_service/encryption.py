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

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

def derive_key(jwt: str, server_secret: str) -> bytes:
    """Derive the per-token AES-256-GCM key. Fails closed without the secret."""
    if not server_secret:
        raise ValueError("derive_key requires a server-side secret, not just the JWT")
    if not jwt:
        raise ValueError("derive_key requires a bearer token")
    return hmac.new(server_secret.encode("utf-8"), jwt.encode("utf-8"), hashlib.sha256).digest()


def transport_key_for_token(jwt: str, config_mgr) -> str:
    """Return only this credential's AES key, never the server secret."""
    return base64.b64encode(derive_key(jwt, load_server_key(config_mgr))).decode()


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


def load_server_key(config_mgr) -> str:
    """Read the secret from the same configured database used for authentication."""
    override = os.environ.get("COGNITHOR_TRANSPORT_KEY", "").strip()
    if override:
        return override
    secret = config_mgr.get_config("encryption_key") if config_mgr is not None else None
    if not secret or not secret.strip():
        raise ValueError("Transport key is unavailable")
    return secret.strip()
