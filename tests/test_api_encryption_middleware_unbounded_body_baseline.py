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
        self.state = SimpleNamespace()
        self.headers = {"Authorization": f"Bearer {JWT}"} if bearer else {}
        self._body = body
        self.body_calls = 0

    async def stream(self):
        yield await self.body()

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
    _mw.load_server_key = lambda _config: SECRET_223
    try:
        mw = EncryptionMiddleware(lambda scope, receive, send: None)
        request = _Req(path, body, bearer=bearer)

        async def call_next(_req):
            return _Resp(chunks)

        result = asyncio.run(mw.dispatch(request, call_next))
    finally:
        _mw.load_server_key = _real
    return request, result


def test_inbound_body_over_cap_is_rejected_with_413() -> None:
    """REGRESSION (#223): a >1 MB inbound body is rejected before call_next."""
    request, result = _dispatch("/agents/a1/notes", LARGE.encode(), [b"ok"])
    assert request.body_calls == 1
    assert result.status_code == 413


def test_outbound_body_over_cap_returns_encrypted_error(monkeypatch) -> None:
    import api_service.middleware as _mw
    monkeypatch.setattr(_mw, "MAX_RESPONSE_BODY_BYTES", 1024)
    _, result = _dispatch("/agents/a1/notes", b"{}", [LARGE.encode()])
    assert result.status_code == 502
    body = decrypt_payload(json.loads(result.body), _key(), _aad("/agents/a1/notes"))
    assert "Response exceeds encrypted transport limit" in body
    assert LARGE not in body


def test_outbound_multi_mib_run_response_round_trips() -> None:
    """E8 (2026-12-17): a >1 MB legitimate run response must not be dropped.

    The response side is a high ceiling (64 MiB), not a 1 MiB cap: two 500k
    runs lost whole completed results to the old cap before this test.
    """
    payload = "M" * (2 * 1024 * 1024)
    _, result = _dispatch("/agents/a1/runs/r1", b"{}", [payload.encode()])
    assert result.status_code == 200
    body = decrypt_payload(json.loads(result.body), _key(), _aad("/agents/a1/runs/r1"))
    assert body == payload


def test_notes_router_rejects_oversized_content_at_write() -> None:
    """REGRESSION (#223): the amplifier cannot be planted via POST/PUT."""
    from api_service.routers.notes_router import (
        MAX_NOTE_CONTENT_CHARS,
        create_note,
        update_note,
    )

    assert MAX_NOTE_CONTENT_CHARS <= 1024 * 1024
    assert "_bounded_content" in inspect.getsource(create_note)
    assert "_bounded_content" in inspect.getsource(update_note)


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
