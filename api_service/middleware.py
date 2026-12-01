from __future__ import annotations

import json
import logging

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware

from .encryption import decrypt_payload, derive_key, encrypt_payload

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
        if jwt is not None:
            key = derive_key(jwt)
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
                        plaintext = decrypt_payload(enc, key)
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

        if 200 <= response.status_code < 400 and jwt is not None:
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
                    key = derive_key(jwt)
                    enc = encrypt_payload(resp_body.decode(), key)
                    return JSONResponse(content=enc, status_code=response.status_code)
                except Exception as e:
                    logger.debug("Response encryption failed: %s", e)
                    return Response(
                        body=resp_body,
                        status_code=response.status_code,
                        headers=dict(response.headers),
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
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:]
    return None
