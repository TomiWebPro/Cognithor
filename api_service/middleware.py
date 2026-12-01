from __future__ import annotations

import json
import logging

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware

from .encryption import (
    decrypt_payload,
    derive_key,
    encrypt_payload,
    load_server_key,
    request_aad,
)

logger = logging.getLogger(__name__)

# Issue #223: the middleware buffers every authenticated body with no cap, and
# encrypt_payload adds a ~1.33x base64 copy — a single huge request/response
# can OOM the gateway. Reject oversized inbound bodies with 413 and stream
# oversized responses through unencrypted instead of re-buffering them.
MAX_BODY_BYTES = 1024 * 1024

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
            return await call_next(request)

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
                server_secret = load_server_key()
                key = derive_key(jwt, server_secret)
            except Exception as e:
                logger.error("Transport key unavailable: %s", e)
                return Response(
                    content=json.dumps({"detail": "payload encryption unavailable"}),
                    status_code=500,
                    media_type="application/json",
                )
            body = await request.body()
            if len(body) > MAX_BODY_BYTES:
                return JSONResponse(
                    status_code=413,
                    content={"detail": f"Request body too large (limit {MAX_BODY_BYTES} bytes)"},
                )
            if body:
                try:
                    enc = json.loads(body)
                    if isinstance(enc, dict) and "iv" in enc and "data" in enc:
                        plaintext = decrypt_payload(enc, key, aad)
                        plain_bytes = plaintext.encode()

                        request._body = plain_bytes

                        async def receive():
                            return {
                                "type": "http.request",
                                "body": plain_bytes,
                                "more_body": False,
                            }

                        request._receive = receive
                except (json.JSONDecodeError, ValueError, Exception) as e:
                    logger.debug("Request decryption failed: %s", e)

        response = await call_next(request)

        # Issues #482/#535: encrypt every non-excluded response on a valid
        # Bearer JWT regardless of status code (4xx/5xx bodies carry the most
        # sensitive text) — and fail closed: if encryption was expected but
        # failed, mark the body instead of silently serving it as if it were
        # protected.
        if jwt is not None and key is not None:
            resp_body = b""
            too_large = False
            async for chunk in response.body_iterator:
                resp_body += chunk
                if len(resp_body) > MAX_BODY_BYTES:
                    # Issue #223: do not keep buffering — stream the original
                    # body through unencrypted rather than OOMing the gateway.
                    too_large = True
                    break
            if too_large:
                async def _replay():
                    yield resp_body
                    async for chunk in response.body_iterator:
                        yield chunk
                from starlette.responses import StreamingResponse
                logger.warning(
                    "Response too large for encryption (%s); streaming unencrypted",
                    path,
                )
                return StreamingResponse(
                    _replay(),
                    status_code=response.status_code,
                    headers=dict(response.headers),
                )
            if resp_body:
                try:
                    enc = encrypt_payload(resp_body.decode(), key, aad)
                    return JSONResponse(content=enc, status_code=response.status_code)
                except Exception as e:
                    logger.error("Response encryption failed: %s", e)
                    return Response(
                        content=json.dumps({
                            "detail": "response encryption failed",
                            "encryption_failed": True,
                        }),
                        status_code=502,
                        media_type="application/json",
                    )
            return Response(
                body=resp_body,
                status_code=response.status_code,
                headers=dict(response.headers),
            )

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
