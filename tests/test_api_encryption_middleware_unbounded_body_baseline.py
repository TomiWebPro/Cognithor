"""EncryptionMiddleware buffers unbounded request/response bodies (#223).

``EncryptionMiddleware.dispatch`` (``api_service/middleware.py:35-81``) reads
the whole inbound body with ``await request.body()`` with no size check, then
re-buffers the entire outbound body with ``resp_body += chunk`` and encrypts it
(base64 adds another ~1.33x copy).  The notes router makes that reachable: a
``POST /agents/{id}/notes`` stores ``content`` verbatim and the following GET
returns each note's full body through this boundary.  There is no 413, no
Content-Length check and no cumulative cap on either side.

Observation smokes: drive the real ``dispatch`` with a fake request/call_next —
a >1 MB body is accepted and echoed back fully encrypted (three in-memory
copies), never rejected.  Structural checks pin the missing caps so a fix flips
these assertions; controls prove the JWT-derived encryption round-trips and
that excluded public paths still skip the boundary entirely.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from types import SimpleNamespace

from api_service.encryption import decrypt_payload, derive_key, request_aad


SECRET_223 = "test-transport-secret-223"


def _key():
    return derive_key(JWT, SECRET_223)


def _aad(path: str):
    return request_aad("", path)
from api_service.middleware import (
    EXACT_EXCLUDED,
    EncryptionMiddleware,
    _is_excluded,
)

JWT = "test-jwt-sentinel"
LARGE = "N" * 1_100_000  # > 1 MB, the amplifier described in #223


class _Req:
    def __init__(self, path: str, body: bytes, bearer: bool = True) -> None:
        self.url = SimpleNamespace(path=path)
        self.headers = {"Authorization": f"Bearer {JWT}"} if bearer else {}
        self._body = body
        self.body_calls = 0

    async def body(self) -> bytes:
        self.body_calls += 1
        return self._body


async def _aiter(chunks):
    for chunk in chunks:
        yield chunk


class _Resp:
    status_code = 200
    headers: dict = {}

    def __init__(self, chunks) -> None:
        self.body_iterator = _aiter(chunks)


def _dispatch(path, body, chunks, bearer=True):
    import api_service.middleware as _mw
    _real = _mw.load_server_key
    _mw.load_server_key = lambda: SECRET_223
    try:
        mw = EncryptionMiddleware(lambda scope, receive, send: None)
        request = _Req(path, body, bearer=bearer)

        async def call_next(_req):
            return _Resp(chunks)

        result = asyncio.run(mw.dispatch(request, call_next))
    finally:
        _mw.load_server_key = _real
    return request, result


def test_inbound_body_is_read_in_full_with_no_size_cap() -> None:
    """KNOWN BASELINE (#223): >1 MB body is accepted, no 413, no length check."""
    request, result = _dispatch("/agents/a1/notes", LARGE.encode(), [b"ok"])
    assert request.body_calls == 1
    assert len(request._body) > 1_000_000
    assert result.status_code == 200  # a cap would have rejected this


def test_outbound_body_is_rebuffered_and_encrypted_verbatim() -> None:
    """KNOWN BASELINE (#223): whole response is buffered + base64-expanded."""
    _, result = _dispatch("/agents/a1/notes", b"{}", [LARGE.encode()])
    enc = json.loads(result.body)
    assert "iv" in enc and "data" in enc
    assert decrypt_payload(enc, _key(), _aad("/agents/a1/notes")) == LARGE
    # base64 ciphertext copy is larger than the already-buffered plaintext
    assert len(enc["data"]) > len(LARGE)


def test_no_caps_exist_in_the_dispatch_source() -> None:
    """KNOWN BASELINE (#223): neither side of the boundary is bounded."""
    src = inspect.getsource(EncryptionMiddleware.dispatch)
    assert "await request.body()" in src
    assert "resp_body += chunk" in src
    assert "encrypt_payload(resp_body.decode(), key, aad)" in src
    assert "413" not in src
    assert "Content-Length" not in src
    assert "len(body)" not in src


def test_notes_router_stores_and_returns_content_verbatim() -> None:
    """KNOWN BASELINE (#223): the amplifier is planted/read without truncation."""
    from api_service.routers.notes_router import create_note, list_notes

    create_src = inspect.getsource(create_note)
    list_src = inspect.getsource(list_notes)
    assert '"content": content' in create_src
    assert '"content": n["content"]' in list_src
    assert "[:200]" not in create_src and "[:200]" not in list_src


def test_control_public_paths_skip_the_boundary() -> None:
    """Control (#223): excluded paths never touch body buffering/encryption."""
    assert _is_excluded("/health")
    assert _is_excluded("/onboarding/anything")
    for path in EXACT_EXCLUDED:
        assert _is_excluded(path)
    assert not _is_excluded("/agents/a1/notes")

    _, result = _dispatch("/health", b"{}", [b"plain"], bearer=True)
    assert isinstance(result, _Resp)  # raw response, never re-buffered/encrypted
    assert result.status_code == 200
