"""Bearer scheme is parsed case-insensitively; all statuses encrypted (#482, #535 FIXED).

``_extract_jwt`` lowercases the scheme (RFC 7235), matching FastAPI's
``OAuth2PasswordBearer`` — ``bearer``/``BEARER`` get the AES-GCM envelope too.
And the response-encryption gate no longer depends on the status code: 4xx/5xx
bodies are encrypted like 200s. An encryption failure is fail-closed (502
marker) instead of a silent plaintext downgrade.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from types import SimpleNamespace

from api_service.encryption import decrypt_payload, derive_key, encrypt_payload, request_aad


SECRET_482 = "test-transport-secret-482"
JWT = "scheme-case-jwt-sentinel"
BODY = b'{"secret":"plaintext body on the wire"}'

from api_service.middleware import (
    EXACT_EXCLUDED,
    EncryptionMiddleware,
    _extract_jwt,
    _is_excluded,
)


def _key():
    return derive_key(JWT, SECRET_482)


class _Req:
    def __init__(
        self, scheme: str = "Bearer", path: str = "/agents/a1/notes", body: bytes = b"{}"
    ) -> None:
        self.url = SimpleNamespace(path=path)
        self.state = SimpleNamespace()
        self.headers = {"Authorization": f"{scheme} {JWT}"}
        self._body = body

    async def stream(self):
        yield await self.body()

    async def body(self) -> bytes:
        return self._body


class _Resp:
    """Stands in for a downstream handler's plain response."""

    headers: dict = {}

    def __init__(self, chunks, status_code: int = 200) -> None:
        self.status_code = status_code

        async def iterate():
            for chunk in chunks:
                yield chunk

        self.body_iterator = iterate()


def _body_of(response) -> bytes:
    """Read a response body whether it is a buffered JSONResponse or a stream."""
    if hasattr(response, "body"):
        return bytes(response.body)

    async def drain() -> bytes:
        out = b""
        async for chunk in response.body_iterator:
            out += chunk
        return out

    return asyncio.run(drain())


def _dispatch(scheme: str, request_body: bytes = b"{}", path: str = "/agents/a1/notes",
              status: int = 200):
    import api_service.middleware as _mw
    _real = _mw.load_server_key
    _mw.load_server_key = lambda _config: SECRET_482
    mw = EncryptionMiddleware(lambda scope, receive, send: None)
    seen: dict = {}

    async def call_next(req):
        seen["body"] = await req.body()
        return _Resp([BODY], status_code=status)

    try:
        response = asyncio.run(mw.dispatch(_Req(scheme, path=path, body=request_body), call_next))
    finally:
        _mw.load_server_key = _real
    return response, seen


def test_extract_jwt_is_case_insensitive() -> None:
    """FIXED (#482): every casing of the bearer scheme yields the credential."""
    src = inspect.getsource(_extract_jwt)
    assert ".lower()" in src

    for scheme in ("Bearer", "bearer", "BEARER", "BeArEr"):
        assert _extract_jwt(_Req(scheme)) == JWT, scheme


def test_all_scheme_casings_get_encrypted_responses() -> None:
    """FIXED (#482): the envelope no longer depends on header casing."""
    for scheme in ("Bearer", "bearer", "BEARER"):
        encrypted, _ = _dispatch(scheme)
        envelope = json.loads(_body_of(encrypted))
        assert set(envelope) == {"iv", "data"}, scheme
        assert decrypt_payload(envelope, _key(), request_aad("", "/agents/a1/notes")) == BODY.decode()


def test_error_statuses_are_encrypted() -> None:
    """FIXED (#535): 4xx/5xx bodies get the envelope too."""
    src = inspect.getsource(EncryptionMiddleware.dispatch)
    assert "status_code < 400" not in src
    for status in (400, 401, 403, 404, 422, 500):
        encrypted, _ = _dispatch("Bearer", status=status)
        assert encrypted.status_code == status
        envelope = json.loads(_body_of(encrypted))
        assert set(envelope) == {"iv", "data"}, status
        assert decrypt_payload(envelope, _key(), request_aad("", "/agents/a1/notes")) == BODY.decode()


def test_inbound_ciphertext_decrypted_for_lower_case_scheme() -> None:
    """FIXED (#482): request decryption works for any scheme casing."""
    wire = json.dumps(
        encrypt_payload('{"wrapped":true}', _key(), request_aad("", "/agents/a1/notes"))
    ).encode()

    _, seen = _dispatch("bearer", request_body=wire)
    assert json.loads(seen["body"]) == {"wrapped": True}


def test_public_paths_still_skip_the_boundary_control() -> None:
    """Control (#482): exclusion and the encrypted round-trip still work."""
    for path in EXACT_EXCLUDED:
        assert _is_excluded(path)
    assert not _is_excluded("/agents/a1/notes")

    public, _ = _dispatch("bearer", path="/health")
    assert isinstance(public, _Resp)  # raw downstream response, never re-encrypted
    assert _body_of(public) == BODY
