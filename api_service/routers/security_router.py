from __future__ import annotations

import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from ..encryption import transport_key_for_token
from ..auth import (
    create_access_token,
    get_current_user,
    parse_token_ttl,
    require_admin,
)
from ..dependencies import get_config_mgr
from ..database import ApiConfigManager
from secure_db_service.key_manager import _keyring_available

router = APIRouter(tags=["security"])

# Single source of truth for the TTL bounds lives in api_service.auth so the
# generic PUT /settings writer validates against the same policy (#198).
from ..auth import MAX_TOKEN_TTL, MIN_TOKEN_TTL  # noqa: E402

# Issue #495: only canonical spellings are accepted at the boundary. The
# startup parser (cli_service/server.py) reads exactly "true"/"false", so any
# broader grammar ("yes"/"1"/trailing space) would desync the stored flag
# from the detected encryption state.
_CANONICAL_ENCRYPTION_FLAGS = {"true": True, "false": False}

# Issue #503: minimum interval between full-DB encryption toggles so an
# authenticated caller cannot loop the rewrite back-to-back.
_TOGGLE_MIN_INTERVAL = 30.0
_last_toggle_at = 0.0
_toggle_throttle_lock = threading.Lock()

# Issue #526: refresh is a credentialed re-authentication, not a free token
# extension — throttle it per user so a stolen password cannot be hammered.
_REFRESH_LIMIT = 10
_REFRESH_WINDOW = 60.0
_refresh_attempts: dict[str, list[float]] = {}
_refresh_lock = threading.Lock()


def _check_refresh_rate(username: str) -> None:
    now = time.time()
    with _refresh_lock:
        cutoff = now - _REFRESH_WINDOW
        kept = [t for t in _refresh_attempts.get(username, []) if t > cutoff]
        if len(kept) >= _REFRESH_LIMIT:
            raise HTTPException(
                status_code=429,
                detail="Too many token refresh requests. Try again later.",
            )
        kept.append(now)
        _refresh_attempts[username] = kept


@router.get("/settings/security")
async def get_security_settings(
    request: Request,
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
    _: str = Depends(get_current_user),
):
    config = config_mgr.get_all_config()
    svc = config_mgr._svc

    return {
        "access_token_expire_minutes": config.get("access_token_expire_minutes", "10"),
        "database_encryption_enabled": svc.use_encryption,
        "database_encryption_available": svc._cipher_available,
        "keyring_available": _keyring_available(),
        "keyring_service_name": svc.service_name,
        "keyring_key_name": svc.key_name,
    }


@router.put("/settings/security")
async def update_security_settings(
    payload: dict[str, str],
    request: Request,
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
    admin: str = Depends(require_admin),
):
    # Issue #322: at-rest-encryption downgrade is operator-only, and the
    # caller's identity is bound (not discarded into `_`).
    allowed_keys = {"access_token_expire_minutes", "database_encryption_enabled"}

    normalized: dict[str, str] = {}

    if "access_token_expire_minutes" in payload:
        try:
            ttl = parse_token_ttl(payload["access_token_expire_minutes"])
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="Invalid token expiry value")
        normalized["access_token_expire_minutes"] = str(ttl)

    if "database_encryption_enabled" in payload:
        raw = payload["database_encryption_enabled"]
        flag = raw.strip().lower() if isinstance(raw, str) else ""
        # Issue #495: reject non-canonical truthy spellings instead of
        # silently storing a value startup parses differently.
        if flag not in _CANONICAL_ENCRYPTION_FLAGS:
            raise HTTPException(
                status_code=400,
                detail='database_encryption_enabled must be "true" or "false"',
            )
        enable = _CANONICAL_ENCRYPTION_FLAGS[flag]

        state = getattr(request, "app", None)
        app_state = getattr(state, "state", None) if state is not None else None
        if app_state is not None and getattr(app_state, "encryption_in_progress", False):
            raise HTTPException(status_code=409, detail="Encryption change already in progress")

        # Issue #503: bound sequential toggles.
        global _last_toggle_at
        with _toggle_throttle_lock:
            now = time.time()
            if now - _last_toggle_at < _TOGGLE_MIN_INTERVAL:
                raise HTTPException(
                    status_code=429,
                    detail="Encryption toggle requested too recently. Try again later.",
                )
            _last_toggle_at = now

        if app_state is not None:
            app_state.encryption_in_progress = True
        try:
            # Issue #503: full-DB dump/rewrite runs in a worker thread, never
            # on the event loop.
            await run_in_threadpool(config_mgr.toggle_encryption, enable)

            endpoint_mgr = app_state.endpoint_mgr if app_state is not None else None
            # Issue #300: every LogDatabase on the same path must follow the
            # toggle — the manager log, the tracker log and every cached
            # provider instance — or the flag and the on-disk state diverge
            # and the next plaintext open wipes the encrypted audit log.
            seen: set[int] = set()

            def _toggle_db(db: object) -> None:
                if db is None or id(db) in seen:
                    return
                toggle = getattr(db, "toggle_encryption", None)
                if callable(toggle):
                    seen.add(id(db))
                    toggle(enable)

            def _toggle_all() -> None:
                _toggle_db(getattr(endpoint_mgr.log, "db", None))
                tracker = getattr(endpoint_mgr, "tracker", None)
                _toggle_db(getattr(getattr(tracker, "log", None), "db", None))
                for instance in list(getattr(endpoint_mgr, "_instances", {}).values()):
                    _toggle_db(getattr(getattr(instance, "log", None), "db", None))

            if endpoint_mgr is not None:
                await run_in_threadpool(_toggle_all)

            normalized["database_encryption_enabled"] = str(enable).lower()
        finally:
            if app_state is not None:
                app_state.encryption_in_progress = False

    # Issues #456/#495: persist only validated, normalized values — never the
    # raw payload strings — so an alternate spelling cannot bypass validation.
    for key in allowed_keys:
        if key in normalized:
            config_mgr.set_config(key, normalized[key])
    return {"updated": True}


@router.post("/settings/token/refresh")
async def refresh_token(
    payload: dict[str, str],
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
    current_user: str = Depends(get_current_user),
):
    """Re-issue an access token only on password re-authentication (#526).

    Accepting a bare access token as the sole credential turned the TTL into
    a suggestion: one stolen JWT could be extended forever without ever
    presenting another factor. The caller must now prove knowledge of the
    account password, and refresh calls are throttled per user.
    """
    _check_refresh_rate(current_user)
    password = payload.get("password") if isinstance(payload, dict) else None
    if not password or not config_mgr.verify_user(current_user, password):
        raise HTTPException(
            status_code=401,
            detail="Password re-authentication required for token refresh",
        )
    version = config_mgr.get_token_version(current_user)
    new_token = create_access_token(
        data={"sub": current_user},
        config_mgr=config_mgr,
        token_version=version,
    )
    from ..auth import get_expire_minutes
    ttl = get_expire_minutes(config_mgr)
    return {"access_token": new_token, "transport_key": transport_key_for_token(new_token, config_mgr), "token_type": "bearer", "expires_in_minutes": ttl}
