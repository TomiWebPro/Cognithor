"""AES-GCM payload key is just SHA-256 of the bearer JWT in the same request (#474).

``api_service/encryption.py::derive_key`` is ``sha256(jwt)``, and
``EncryptionMiddleware.dispatch`` derives the AES-GCM key from the very token
it read off ``Authorization: Bearer <jwt>`` on both the request and the
response side. No independent server-side key is consulted: the seeded
``encryption_key`` config slot is skipped at seed time and never read by the
middleware. ``encrypt_payload`` / ``decrypt_payload`` pass ``None`` as AAD, so
a captured body is not bound to a method, path or token version. With the
frontend's plaintext-HTTP default (#360), anyone who sees one request holds
both the key and the ciphertext.

Observation smokes (agent.md rule 1: observe, don't assert wording): drive the
real ``dispatch`` with a fake request/call_next and READ what a holder of only
the bearer token can decrypt; structural checks pin the derivation, the
missing AAD and the unused config slot so a fix flips these assertions.
Controls prove a wrong token fails and public paths skip the boundary.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from api_service.encryption import decrypt_payload, derive_key, encrypt_payload
from api_service.middleware import (
    EXACT_EXCLUDED,
    EncryptionMiddleware,
    _extract_jwt,
    _is_excluded,
)
from app_check import ROOT

JWT = "capture-me-jwt-sentinel"
BODY = b'{"secret":"plaintext body on the wire"}'


class _Req:
    def __init__(self, path: str, bearer: bool = True) -> None:
        self.url = SimpleNamespace(path=path)
        self.headers = {"Authorization": "Bearer " + JWT} if bearer else {}
        self._body = b"{}"

    async def body(self) -> bytes:
        return self._body


async def _aiter(chunks):
    for chunk in chunks:
        yield chunk


class _Resp:
    status_code = 200
    headers: dict = {}

    def __init__(self, chunks) -> None:
        self.body_iterator = _aiter(chunks)


def _dispatch(path: str, bearer: bool = True):
    mw = EncryptionMiddleware(lambda scope, receive, send: None)
    request = _Req(path, bearer=bearer)

    async def call_next(_req):
        return _Resp([BODY])

    return asyncio.run(mw.dispatch(request, call_next))


def test_derive_key_is_plain_sha256_of_the_bearer_token_known_baseline() -> None:
    """KNOWN BASELINE (#474): the key is deterministic from the token alone."""
    assert "hashlib.sha256(jwt.encode()).digest()" in inspect.getsource(derive_key)
    assert derive_key(JWT) == hashlib.sha256(JWT.encode()).digest()
    assert len(derive_key(JWT)) == 32
    assert derive_key(JWT) != derive_key("a-different-token")


def test_middleware_derives_the_key_from_its_own_request_header_known_baseline() -> None:
    """KNOWN BASELINE (#474): the same header supplies credential and key."""
    src = inspect.getsource(EncryptionMiddleware.dispatch)
    assert "jwt = _extract_jwt(request)" in src
    assert src.count("key = derive_key(jwt)") == 2  # request + response side
    assert "encrypt_payload(resp_body.decode(), key)" in src
    assert "encryption_key" not in src
    assert "keyring" not in src

    extract_src = inspect.getsource(_extract_jwt)
    assert 'request.headers.get("Authorization", "")' in extract_src
    assert 'auth.startswith("Bearer ")' in extract_src
    assert "return auth[7:]" in extract_src


def test_captured_response_decrypts_with_only_the_bearer_token_known_baseline() -> None:
    """KNOWN BASELINE (#474): token on the wire is the only secret needed."""
    result = _dispatch("/agents/a1/notes")
    enc = json.loads(result.body)
    assert set(enc) == {"iv", "data"}

    onlooker_key = hashlib.sha256(JWT.encode()).digest()
    assert decrypt_payload(enc, onlooker_key) == BODY.decode()
    assert decrypt_payload(enc, derive_key(JWT)) == BODY.decode()


def test_no_server_secret_is_consulted_anywhere_known_baseline() -> None:
    """KNOWN BASELINE (#474): the encryption_key slot is seeded then skipped."""
    from api_service.routers.settings_router import _SENSITIVE_SETTINGS_KEYS

    enc_src = (Path(ROOT) / "api_service" / "encryption.py").read_text()
    mw_src = (Path(ROOT) / "api_service" / "middleware.py").read_text()
    assert "encryption_key" not in enc_src
    assert "encryption_key" not in mw_src

    db_src = (Path(ROOT) / "api_service" / "database.py").read_text()
    assert '"encryption_key": None' in db_src
    assert 'if key == "encryption_key":' in db_src
    assert "encryption_key" in _SENSITIVE_SETTINGS_KEYS  # redacted, never used


def test_ciphertext_is_not_bound_to_method_path_or_token_version_known_baseline() -> None:
    """KNOWN BASELINE (#474): GCM AAD is None; cross-context replay succeeds."""
    assert "aesgcm.encrypt(iv, plaintext.encode(), None)" in inspect.getsource(
        encrypt_payload
    )
    assert "aesgcm.decrypt(iv, ct, None)" in inspect.getsource(decrypt_payload)
    assert list(inspect.signature(encrypt_payload).parameters) == ["plaintext", "key"]
    assert list(inspect.signature(decrypt_payload).parameters) == ["payload", "key"]

    captured = json.loads(_dispatch("/agents/a1/notes").body)
    other_path = json.loads(_dispatch("/agents/b2/different-route").body)
    assert captured["data"] != other_path["data"]  # fresh IV, same unbound key
    assert decrypt_payload(captured, derive_key(JWT)) == BODY.decode()
    assert decrypt_payload(other_path, derive_key(JWT)) == BODY.decode()


def test_wrong_token_cannot_decrypt_control() -> None:
    """Control (#474): only the exact token yields the right key."""
    enc = json.loads(_dispatch("/agents/a1/notes").body)
    with pytest.raises(Exception):
        decrypt_payload(enc, derive_key("not-the-bearer-token"))


def test_public_paths_skip_the_encryption_boundary_control() -> None:
    """Control (#474): an ordinary encrypted round-trip is still observable."""
    for path in EXACT_EXCLUDED:
        assert _is_excluded(path)
    assert not _is_excluded("/agents/a1/notes")
    result = _dispatch("/health")
    assert isinstance(result, _Resp)  # raw response, never re-encrypted
    assert result.status_code == 200
    encrypted = _dispatch("/agents/a1/notes")
    assert decrypt_payload(json.loads(encrypted.body), derive_key(JWT)) == BODY.decode()
