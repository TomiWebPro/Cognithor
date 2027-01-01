from __future__ import annotations

import json
import logging

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.concurrency import run_in_threadpool

from .encryption import (
    decrypt_payload,
    derive_key,
    encrypt_payload,
    load_server_key,
    request_aad,
)

logger = logging.getLogger(__name__)

# Bound buffered authenticated messages in both directions.  The request
# side stays small (model-generated commands); the response side must be a
# HIGH CEILING: a legitimate run response at the 1M-char context default
# (multi-turn reads of 128k-char windows) exceeds 1 MiB easily, and a 502
# discarded whole completed runs (E8, 2026-12-17: 2/2 runs at 500k chars).
MAX_REQUEST_BODY_BYTES = 1024 * 1024
MAX_RESPONSE_BODY_BYTES = 64 * 1024 * 1024

EXACT_EXCLUDED = {
    "/",
    "/health",
    "/token",
    "/docs",
    "/docs/oauth2-redirect",
    "/openapi.json",
    "/redoc",
}

EXCLUDED_PREFIXES = [
    "/onboarding",
]


class EncryptionMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if _is_excluded(path):
            response = await call_next(request)
            if path == "/token":
                response.headers["Cache-Control"] = "no-store"
            return response

        jwt = _extract_jwt(request)
        # Issue #474: the AES-GCM key is HMAC(server_secret, jwt) — a holder
        # of only the bearer token cannot decrypt. Ciphertext is bound to
        # method + path as AAD.
        server_secret: str | None = None
        key = None
        aad: bytes | None = None
        if jwt is not None:
            aad = request_aad(getattr(request, "method", ""), path)
            try:
                app = getattr(request, "app", None)
                config_mgr = getattr(getattr(app, "state", None), "config_mgr", None)
                server_secret = await run_in_threadpool(load_server_key, config_mgr)
                key = derive_key(jwt, server_secret)
            except Exception as e:
                logger.error("Transport key unavailable: %s", e)
                return Response(
                    content=json.dumps({"detail": "payload encryption unavailable"}),
                    status_code=500,
                    media_type="application/json",
                )
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_REQUEST_BODY_BYTES:
                    return JSONResponse(
                        status_code=413,
                        content={"detail": f"Request body too large (limit {MAX_REQUEST_BODY_BYTES} bytes)"},
                    )
                body.extend(chunk)
            request._body = bytes(body)
            request.state.transport_key = key
            request.state.transport_aad = aad
            if body:
                try:
                    enc = json.loads(body)
                    if isinstance(enc, dict) and "iv" in enc and "data" in enc:
                        request._body = decrypt_payload(enc, key, aad).encode()
                except json.JSONDecodeError:
                    pass  # The endpoint determines whether a non-JSON body is valid.
                except Exception:
                    return JSONResponse(
                        status_code=400, content={"detail": "Invalid encrypted request"},
                    )

        response = await call_next(request)
        if path == "/settings/token/refresh":
            response.headers["Cache-Control"] = "no-store"

        if key is not None and not getattr(request.state, "encrypted_event_stream", False):
            resp_body = bytearray()
            status_code = response.status_code
            async for chunk in response.body_iterator:
                if len(resp_body) + len(chunk) > MAX_RESPONSE_BODY_BYTES:
                    status_code = 502
                    resp_body = bytearray(b'{"detail":"Response exceeds encrypted transport limit"}')
                    break
                resp_body.extend(chunk)
            headers = dict(response.headers)
            if resp_body:
                try:
                    enc = encrypt_payload(resp_body.decode(), key, aad)
                    for name in ("content-length", "content-type", "content-encoding"):
                        headers.pop(name, None)
                    return JSONResponse(content=enc, status_code=status_code, headers=headers)
                except Exception:
                    logger.error("Response encryption failed for %s", path)
                    return JSONResponse(
                        content={"detail": "response encryption failed", "encryption_failed": True},
                        status_code=502,
                    )
            return Response(body=bytes(resp_body), status_code=status_code, headers=headers)

        return response


def _is_excluded(path: str) -> bool:
    if path in EXACT_EXCLUDED:
        return True
    for prefix in EXCLUDED_PREFIXES:
        if path.startswith(prefix + "/") or path.startswith(prefix + "?"):
            return True
    return False


def _extract_jwt(request: Request) -> str | None:
    # Issue #482: the auth scheme is case-insensitive (RFC 7235), matching
    # FastAPI's OAuth2PasswordBearer (scheme.lower() != "bearer"). An
    # exact-case match let valid "bearer <jwt>" requests through auth while
    # silently skipping the AES-GCM layer.
    auth = request.headers.get("Authorization", "")
    scheme, _, param = auth.partition(" ")
    if scheme.lower() == "bearer" and param:
        return param
    return None
