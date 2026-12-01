"""AES-GCM payload key needs a server-side secret, not just the JWT (#474).

The bulk-encryption key is HMAC-SHA256(server_secret, jwt): a holder of only
the bearer token cannot decrypt. ``server_secret`` is the rotatable
``encryption_key`` config slot, never on the wire. Ciphertext is bound to its
context (HTTP method + path) as AES-GCM AAD, so a captured body cannot be
replayed against another endpoint.

Observation smokes (agent.md rule 1: observe, don't assert wording): drive the
real ``dispatch`` with a fake request/call_next and READ what a holder of only
the bearer token can decrypt. Controls prove a wrong token fails and public
paths skip the boundary.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import inspect
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import api_service.encryption as enc_module
from api_service.encryption import (
    decrypt_payload,
    derive_key,
    encrypt_payload,
    request_aad,
)
from api_service.middleware import (
    EXACT_EXCLUDED,
    EncryptionMiddleware,
    _extract_jwt,
    _is_excluded,
)
from app_check import ROOT

JWT = "capture-me-jwt-sentinel"
BODY = b'{"secret":"plaintext body on the wire"}'
SERVER_SECRET = "server-side-transport-secret-sentinel"


class _Req:
    def __init__(self, path: str, bearer: bool = True) -> None:
        self.url = SimpleNamespace(path=path)
        self.method = "POST"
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


@pytest.fixture(autouse=True)
def _server_secret(monkeypatch):
    import api_service.middleware as mw_module

    monkeypatch.setattr(mw_module, "load_server_key", lambda: SERVER_SECRET)
    enc_module.clear_server_key_cache()
    yield
    enc_module.clear_server_key_cache()


def _dispatch(path: str, bearer: bool = True):
    mw = EncryptionMiddleware(lambda scope, receive, send: None)
    request = _Req(path, bearer=bearer)

    async def call_next(_req):
        return _Resp([BODY])

    return asyncio.run(mw.dispatch(request, call_next))


def test_derive_key_needs_a_server_secret_fix() -> None:
    """#474 fixed: the key is HMAC(server_secret, jwt), never sha256(jwt)."""
    assert 'hmac.new(server_secret.encode("utf-8"), jwt.encode("utf-8")' in inspect.getsource(
        derive_key
    )
    assert "hashlib.sha256(jwt.encode()).digest()" not in inspect.getsource(derive_key)
    assert derive_key(JWT, SERVER_SECRET) == hmac.new(
        SERVER_SECRET.encode(), JWT.encode(), hashlib.sha256
    ).digest()
    assert len(derive_key(JWT, SERVER_SECRET)) == 32
    assert derive_key(JWT, SERVER_SECRET) != derive_key("a-different-token", SERVER_SECRET)
    with pytest.raises(ValueError):
        derive_key(JWT, "")


def test_middleware_consults_the_server_secret_fix() -> None:
    """#474 fixed: the key comes from load_server_key, not the header alone."""
    src = inspect.getsource(EncryptionMiddleware.dispatch)
    assert "load_server_key()" in src
    assert "derive_key(jwt, " in src
    assert "src.count" not in src
    assert "key = derive_key(jwt)" not in src  # the bare-JWT form is gone
    assert "request_aad(" in src


def test_captured_response_does_not_decrypt_with_only_the_bearer_token_fix() -> None:
    """#474 fixed: sha256(token) is useless to an onlooker."""
    result = _dispatch("/agents/a1/notes")
    enc = json.loads(result.body)
    assert set(enc) == {"iv", "data"}

    onlooker_key = hashlib.sha256(JWT.encode()).digest()
    with pytest.raises(Exception):
        decrypt_payload(enc, onlooker_key, request_aad("POST", "/agents/a1/notes"))
    assert (
        decrypt_payload(
            enc, derive_key(JWT, SERVER_SECRET), request_aad("POST", "/agents/a1/notes")
        )
        == BODY.decode()
    )


def test_server_secret_is_seeded_and_consulted_fix() -> None:
    """#474 fixed: encryption.py loads the encryption_key slot; seed keeps it."""
    enc_src = (Path(ROOT) / "api_service" / "encryption.py").read_text()
    assert "encryption_key" in enc_src
    assert "load_server_key" in enc_src

    db_src = (Path(ROOT) / "api_service" / "database.py").read_text()
    assert '"encryption_key": None' in db_src
    assert 'if key == "encryption_key":' not in db_src


def test_ciphertext_is_bound_to_method_and_path_fix() -> None:
    """#474 fixed: AAD binds the body; cross-endpoint replay fails."""
    assert "aad" in inspect.signature(encrypt_payload).parameters
    assert "aad" in inspect.signature(decrypt_payload).parameters
    src = inspect.getsource(encrypt_payload)
    assert "aesgcm.encrypt(iv, plaintext.encode(), aad)" in src

    captured = json.loads(_dispatch("/agents/a1/notes").body)
    key = derive_key(JWT, SERVER_SECRET)
    assert (
        decrypt_payload(captured, key, request_aad("POST", "/agents/a1/notes"))
        == BODY.decode()
    )
    with pytest.raises(Exception):
        decrypt_payload(captured, key, request_aad("POST", "/agents/b2/different-route"))
    with pytest.raises(Exception):
        decrypt_payload(captured, key, request_aad("GET", "/agents/a1/notes"))


def test_wrong_token_cannot_decrypt_control() -> None:
    """Control (#474): only the exact token + server secret open the body."""
    enc = json.loads(_dispatch("/agents/a1/notes").body)
    with pytest.raises(Exception):
        decrypt_payload(
            enc,
            derive_key("not-the-bearer-token", SERVER_SECRET),
            request_aad("POST", "/agents/a1/notes"),
        )


def test_public_paths_skip_the_encryption_boundary_control() -> None:
    """Control (#474): health stays raw; a normal round-trip still succeeds."""
    for path in EXACT_EXCLUDED:
        assert _is_excluded(path)
    assert not _is_excluded("/agents/a1/notes")
    result = _dispatch("/health")
    assert isinstance(result, _Resp)  # raw response, never re-encrypted
    assert result.status_code == 200
    encrypted = _dispatch("/agents/a1/notes")
    assert (
        decrypt_payload(
            json.loads(encrypted.body),
            derive_key(JWT, SERVER_SECRET),
            request_aad("POST", "/agents/a1/notes"),
        )
        == BODY.decode()
    )
