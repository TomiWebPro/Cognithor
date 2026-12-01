"""Auth accepts any case of the `bearer` scheme; middleware encryption does not (#482).

``api_service/middleware.py::_extract_jwt`` reads the credential with a strict
``auth.startswith("Bearer ")``, while FastAPI's ``OAuth2PasswordBearer`` matches
``scheme.lower() != "bearer"``. A request authenticated with ``bearer <jwt>`` or
``BEARER <jwt>`` therefore reaches the handler normally, but the middleware sees
``jwt is None``: the inbound encrypted body is not decrypted and the response is
returned as raw plaintext instead of the ``{"iv", "data"}`` envelope.

KNOWN BASELINE (agent.md rule 1: observe, don't assert wording): pin the exact-case
extractor, the case-insensitive auth parser, the response/request gates, and a
real middleware ``dispatch`` for all three casings — same valid token, same
route, only the header scheme's case changed. Landing a shared, case-insensitive
extractor (or mandatory encryption) flips these pins. No api_service edits, no
issue status flips.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from types import SimpleNamespace

from api_service.encryption import decrypt_payload, derive_key, encrypt_payload, request_aad


SECRET_482 = "test-transport-secret-482"


def _key():
    return derive_key(JWT, SECRET_482)
from api_service.middleware import (
    EXACT_EXCLUDED,
    EncryptionMiddleware,
    _extract_jwt,
    _is_excluded,
)

JWT = "scheme-case-jwt-sentinel"
BODY = b'{"secret":"plaintext body on the wire"}'


class _Req:
    def __init__(
        self, scheme: str = "Bearer", path: str = "/agents/a1/notes", body: bytes = b"{}"
    ) -> None:
        self.url = SimpleNamespace(path=path)
        self.headers = {"Authorization": f"{scheme} {JWT}"}
        self._body = body

    async def body(self) -> bytes:
        return self._body


class _Resp:
    """Stands in for a downstream handler's plain response."""

    status_code = 200
    headers: dict = {}

    def __init__(self, chunks) -> None:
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


def _dispatch(scheme: str, request_body: bytes = b"{}", path: str = "/agents/a1/notes"):
    import api_service.middleware as _mw
    _real = _mw.load_server_key
    _mw.load_server_key = lambda: SECRET_482
    mw = EncryptionMiddleware(lambda scope, receive, send: None)
    seen: dict = {}

    async def call_next(req):
        seen["body"] = await req.body()
        return _Resp([BODY])

    try:
        response = asyncio.run(mw.dispatch(_Req(scheme, path=path, body=request_body), call_next))
    finally:
        _mw.load_server_key = _real
    return response, seen


def test_extract_jwt_matches_only_the_exact_case_prefix_known_baseline() -> None:
    """KNOWN BASELINE (#482): only `Bearer ` yields a credential."""
    src = inspect.getsource(_extract_jwt)
    assert 'auth.startswith("Bearer ")' in src
    assert "return auth[7:]" in src
    assert ".lower()" not in src

    assert _extract_jwt(_Req("Bearer")) == JWT
    for scheme in ("bearer", "BEARER", "BeArEr"):
        assert _extract_jwt(_Req(scheme)) is None, scheme


def test_auth_parser_accepts_every_casing_of_the_same_scheme_known_baseline() -> None:
    """KNOWN BASELINE (#482): the two halves disagree about bearer's case.

    FastAPI's own scheme parser hands ``OAuth2PasswordBearer`` the scheme
    verbatim; its comparison lowercases it, so all three casings authenticate.
    It is the middleware extractor — not authentication — that rejects them.
    """
    from fastapi.security.utils import get_authorization_scheme_param

    for scheme in ("Bearer", "bearer", "BEARER"):
        parsed_scheme, param = get_authorization_scheme_param(f"{scheme} {JWT}")
        assert param == JWT
        assert parsed_scheme.lower() == "bearer"
        assert _extract_jwt(_Req(scheme)) == (JWT if scheme == "Bearer" else None)


def test_encryption_is_gated_on_exact_case_extraction_known_baseline() -> None:
    """KNOWN BASELINE (#482): a lower-case scheme returns a plaintext body."""
    src = inspect.getsource(EncryptionMiddleware.dispatch)
    assert "jwt = _extract_jwt(request)" in src
    assert "jwt is not None" in src
    assert "encrypt_payload(resp_body.decode(), key, aad)" in src

    encrypted, _ = _dispatch("Bearer")
    envelope = json.loads(_body_of(encrypted))
    assert set(envelope) == {"iv", "data"}
    assert decrypt_payload(envelope, _key(), request_aad("", "/agents/a1/notes")) == BODY.decode()

    for scheme in ("bearer", "BEARER"):
        plaintext, _ = _dispatch(scheme)
        assert _body_of(plaintext) == BODY, scheme
        assert isinstance(_body_of(plaintext), bytes)


def test_inbound_ciphertext_is_not_decrypted_for_lower_case_scheme_known_baseline() -> None:
    """KNOWN BASELINE (#482): the downstream handler still receives the envelope."""
    wire = json.dumps(
        encrypt_payload('{"wrapped":true}', _key(), request_aad("", "/agents/a1/notes"))
    ).encode()

    _, downgraded = _dispatch("bearer", request_body=wire)
    assert downgraded["body"] == wire  # undecrypted ciphertext reaches the handler

    _, normal = _dispatch("Bearer", request_body=wire)
    assert json.loads(normal["body"]) == {"wrapped": True}  # control: decrypted


def test_public_paths_still_skip_the_boundary_control() -> None:
    """Control (#482): exclusion and the encrypted round-trip still work."""
    for path in EXACT_EXCLUDED:
        assert _is_excluded(path)
    assert not _is_excluded("/agents/a1/notes")

    public, _ = _dispatch("bearer", path="/health")
    assert isinstance(public, _Resp)  # raw downstream response, never re-encrypted
    assert _body_of(public) == BODY
