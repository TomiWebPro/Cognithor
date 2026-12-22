from __future__ import annotations

from starlette.concurrency import run_in_threadpool

import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request, status

from ..encryption import transport_key_for_token
from ..auth import authenticate_user, create_access_token, get_current_user
from ..dependencies import get_config_mgr
from ..database import ApiConfigManager

router = APIRouter()

# Issues #517/#518/#519: the brute-force budget is a bounded, race-free,
# failure-only counter.
#
# - #518: plain dict guarded by a lock; unseen IPs are inspected with .get()
#   (no key is created on read) and the map is capped at _MAX_TRACKED_IPS by
#   sweeping stale entries then evicting the least-recently-active key.
# - #519: check and record happen atomically under one lock *before* the first
#   await, so a concurrent burst cannot slip N guesses through the 5/60s cap.
# - #517: only failed attempts consume the budget — a success refunds the
#   tentative record, so legitimate logins can never lock out a shared IP.
_login_attempts: dict[str, list[float]] = {}
_login_lock = threading.Lock()
_LOGIN_RATE_LIMIT = 5
_LOGIN_RATE_WINDOW = 60
_MAX_TRACKED_IPS = 10_000


def _prune_locked(ip: str, now: float) -> list[float]:
    cutoff = now - _LOGIN_RATE_WINDOW
    kept = [t for t in _login_attempts.get(ip, []) if t > cutoff]
    if kept:
        _login_attempts[ip] = kept
    else:
        _login_attempts.pop(ip, None)
    return kept


def _sweep_and_evict_locked(now: float) -> None:
    cutoff = now - _LOGIN_RATE_WINDOW
    stale = [
        ip for ip, ts in _login_attempts.items()
        if not ts or max(ts) <= cutoff
    ]
    for ip in stale:
        _login_attempts.pop(ip, None)
    while len(_login_attempts) >= _MAX_TRACKED_IPS:
        oldest = min(_login_attempts, key=lambda k: max(_login_attempts[k]) if _login_attempts[k] else 0.0)
        _login_attempts.pop(oldest, None)


def _check_and_record_login_attempt(ip: str) -> None:
    """Atomically enforce the 5/60s cap and record one tentative attempt.

    Must be called before the first ``await`` in the route. Raises 429 when
    the cap is already reached; otherwise appends ``now`` and returns.
    """
    now = time.time()
    with _login_lock:
        kept = _prune_locked(ip, now)
        if len(kept) >= _LOGIN_RATE_LIMIT:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many login attempts. Try again later.",
            )
        if ip not in _login_attempts:
            if len(_login_attempts) >= _MAX_TRACKED_IPS:
                _sweep_and_evict_locked(now)
            _login_attempts[ip] = []
        _login_attempts[ip].append(now)


def _refund_login_attempt(ip: str) -> None:
    """Return one attempt to the budget after a successful login (#517)."""
    with _login_lock:
        ts = _login_attempts.get(ip)
        if not ts:
            return
        ts.pop()
        if not ts:
            _login_attempts.pop(ip, None)


def _check_login_rate(ip: str) -> None:
    """Legacy read-only probe kept for backwards compatibility.

    Prunes only the inspected IP and never creates a key for unseen callers.
    The route itself uses ``_check_and_record_login_attempt``.
    """
    now = time.time()
    with _login_lock:
        kept = _prune_locked(ip, now)
        if len(kept) >= _LOGIN_RATE_LIMIT:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many login attempts. Try again later.",
            )


@router.post("/token")
async def login(
    request: Request,
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
):
    client_ip = request.client.host if request.client else "unknown"
    _check_and_record_login_attempt(client_ip)

    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Invalid JSON body")
    if not isinstance(body, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Invalid JSON body")
    username = body.get("username", "")
    password = body.get("password", "")

    def authenticate():
        if not authenticate_user(config_mgr, username, password):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Incorrect username or password",
                headers={"WWW-Authenticate": "Bearer"},
            )

        # Success does not consume brute-force budget (#517).
        _refund_login_attempt(client_ip)

        version = config_mgr.increment_token_version(username)
        access_token = create_access_token(
            data={"sub": username},
            config_mgr=config_mgr,
            token_version=version,
        )
        return {"access_token": access_token, "transport_key": transport_key_for_token(access_token, config_mgr), "token_type": "bearer"}

    return await run_in_threadpool(authenticate)


@router.get("/users/me")
async def read_users_me(
    username: str = Depends(get_current_user),
):
    return {"username": username}
