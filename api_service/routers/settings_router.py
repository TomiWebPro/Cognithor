from __future__ import annotations

import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request, status
from starlette.concurrency import run_in_threadpool

from ..auth import (
    SUPPORTED_ALGORITHMS,
    get_current_user,
    parse_token_ttl,
    require_admin,
)
from ..database import ApiConfigManager, hash_password
from ..dependencies import get_config_mgr

router = APIRouter(tags=["settings"])

# Issue #153: these config keys are live secrets (secret_key signs all JWTs,
# encryption_key unlocks SQLCipher, frontend_password IS the login password).
# They must never cross the HTTP boundary. Core-layer change is unavoidable
# (the leak is in the API auth surface, not an app) — flagging the
# frozen-core exception like #108.
REDACTED = "***redacted***"
_SENSITIVE_SETTINGS_KEYS = frozenset({"secret_key", "encryption_key", "frontend_password"})

# Issue #198/#459: the generic writer accepts ONLY these keys. Everything else
# — secrets, the JWT algorithm, the TTL (validated separately) and the
# at-rest-encryption flag (owned exclusively by PUT /settings/security, which
# performs the actual toggle) — is rejected with 400 instead of being written
# raw into api_config.
_WRITABLE_SETTINGS_KEYS = frozenset({
    "api_host",
    "api_port",
    "app_name",
    "app_version",
    "access_token_expire_minutes",
    "algorithm",
})
# Keys that must never be written through this endpoint, with an explicit
# reason for the 400 message.
_FORBIDDEN_SETTINGS_KEYS = {
    "secret_key": "secret_key cannot be changed via this endpoint",
    "encryption_key": "encryption_key cannot be changed via this endpoint",
    "frontend_password": "frontend_password cannot be changed via this endpoint",
    "database_encryption_enabled": (
        "database_encryption_enabled can only be changed via "
        "PUT /settings/security"
    ),
}

# Issue #504: per-caller rate limit for the CPU-heavy user routes so a burst
# cannot monopolize the API. (bcrypt itself runs in the worker threadpool.)
_USER_ROUTE_LIMIT = 10
_USER_ROUTE_WINDOW = 60.0
_user_route_attempts: dict[str, list[float]] = {}
_user_route_lock = threading.Lock()


def _check_user_route_rate(key: str) -> None:
    now = time.time()
    with _user_route_lock:
        cutoff = now - _USER_ROUTE_WINDOW
        kept = [t for t in _user_route_attempts.get(key, []) if t > cutoff]
        if len(kept) >= _USER_ROUTE_LIMIT:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many user-management requests. Try again later.",
            )
        kept.append(now)
        _user_route_attempts[key] = kept


def _public_config(config: dict) -> dict:
    return {
        key: (REDACTED if key in _SENSITIVE_SETTINGS_KEYS else value)
        for key, value in config.items()
    }


def _validate_password(password: str) -> None:
    # Password is auto-generated for frontend-backend communication, not a
    # human-chosen password. The checks below guard against leaving the
    # default "admin" credential in place after deployment. Auto-generated
    # tokens naturally satisfy all constraints (≥8 chars, upper, lower, digit).
    #
    # No upper length bound: passwords are SHA-256 pre-hashed before bcrypt
    # (issue #236), so any length is accepted safely.
    if len(password) < 8:
        raise HTTPException(
            status_code=400,
            detail="Password must be at least 8 characters"
        )
    if not any(c.isupper() for c in password):
        raise HTTPException(
            status_code=400,
            detail="Password must contain at least one uppercase letter"
        )
    if not any(c.islower() for c in password):
        raise HTTPException(
            status_code=400,
            detail="Password must contain at least one lowercase letter"
        )
    if not any(c.isdigit() for c in password):
        raise HTTPException(
            status_code=400,
            detail="Password must contain at least one digit"
        )


@router.get("/settings")
async def get_settings(
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
    _: str = Depends(get_current_user),
):
    return _public_config(config_mgr.get_all_config())


@router.put("/settings")
async def update_settings(
    payload: dict[str, str],
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
    admin: str = Depends(require_admin),
):
    # Issue #322: global config mutation is operator-only.
    normalized: dict[str, str] = {}
    for key, value in payload.items():
        if key in _FORBIDDEN_SETTINGS_KEYS:
            raise HTTPException(status_code=400, detail=_FORBIDDEN_SETTINGS_KEYS[key])
        if key not in _WRITABLE_SETTINGS_KEYS:
            raise HTTPException(
                status_code=400,
                detail=f"Setting '{key}' cannot be changed via this endpoint",
            )
        if key in _SENSITIVE_SETTINGS_KEYS and value == REDACTED:
            continue  # redacted round-trip echo, not a real change
        if key == "access_token_expire_minutes":
            try:
                ttl = parse_token_ttl(value)
            except (ValueError, TypeError):
                raise HTTPException(status_code=400, detail=(
                    "Token expiry must be between 0.5 and 10.0 minutes"
                ))
            normalized[key] = str(ttl)
        elif key == "algorithm":
            if value not in SUPPORTED_ALGORITHMS:
                raise HTTPException(
                    status_code=400,
                    detail="Unsupported algorithm; expected one of HS256, HS384, HS512",
                )
            normalized[key] = value
        else:
            normalized[key] = value
    for key, value in normalized.items():
        config_mgr.set_config(key, value)
    return _public_config(config_mgr.get_all_config())


@router.get("/settings/users")
async def list_users(
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
    _: str = Depends(get_current_user),
):
    rows = config_mgr._svc.query(
        "SELECT username, created_at FROM api_users ORDER BY username"
    )
    return [{"username": r["username"], "created_at": r["created_at"]} for r in rows]


@router.post("/settings/users")
async def create_user(
    payload: dict[str, str],
    request: Request,
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
    admin: str = Depends(require_admin),
):
    # Issue #322: minting credentials is operator-only.
    client = request.client.host if request and request.client else "admin-route"
    _check_user_route_rate(f"create-user:{client}:{admin}")
    username = payload.get("username")
    password = payload.get("password")
    if not username or not password:
        raise HTTPException(status_code=400, detail="username and password are required")
    _validate_password(password)
    if config_mgr.user_exists(username):
        raise HTTPException(status_code=409, detail="User already exists")
    # Issue #504: bcrypt runs in a worker thread, never on the event loop.
    created = await run_in_threadpool(config_mgr.create_user, username, password)
    if not created:
        # Issue #236: never claim success for an account that was not written.
        raise HTTPException(status_code=500, detail="Could not create user")
    return {"username": username, "created": True}


@router.put("/settings/users/me/password")
async def change_password(
    payload: dict[str, str],
    request: Request,
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
    current_user: str = Depends(get_current_user),
):
    client = request.client.host if request and request.client else "pwd-route"
    _check_user_route_rate(f"change-password:{client}:{current_user}")
    old_password = payload.get("old_password")
    new_password = payload.get("new_password")
    if not old_password or not new_password:
        raise HTTPException(status_code=400, detail="old_password and new_password are required")
    _validate_password(new_password)
    # Issue #504: bcrypt verifies/hashes in a worker thread.
    if not await run_in_threadpool(config_mgr.verify_user, current_user, old_password):
        raise HTTPException(status_code=403, detail="Current password is incorrect")
    new_hash = await run_in_threadpool(hash_password, new_password)
    config_mgr._svc.execute(
        "UPDATE api_users SET hashed_password = ? WHERE username = ?",
        (new_hash, current_user),
    )
    # Issue #194: rotation must revoke every previously issued JWT, so the
    # documented "rotate via PUT /settings/users/me/password" remediation
    # actually invalidates a stolen token.
    config_mgr.increment_token_version(current_user)
    return {"updated": True}
