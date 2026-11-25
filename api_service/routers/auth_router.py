from __future__ import annotations

import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request, status

from ..auth import authenticate_user, create_access_token, get_current_user
from ..dependencies import get_config_mgr
from ..database import ApiConfigManager

router = APIRouter()

_login_attempts: dict[str, list[float]] = {}
_LOGIN_RATE_LIMIT = 5
_LOGIN_RATE_WINDOW = 60
# Bound the unauthenticated state: a per-IP key is created for every caller,
# so both stale keys and the total number of distinct keys must be capped.
_MAX_TRACKED_IPS = 10_000
_RATE_LOCK = threading.Lock()


def _prune(attempts: list[float], now: float) -> list[float]:
    """Return the attempts still inside the rolling window."""
    cutoff = now - _LOGIN_RATE_WINDOW
    return [t for t in attempts if t > cutoff]


def _sweep_stale(now: float) -> None:
    """Drop keys whose newest attempt has aged out of the window (#220)."""
    cutoff = now - _LOGIN_RATE_WINDOW
    for ip in [ip for ip, attempts in _login_attempts.items()
               if not attempts or max(attempts) <= cutoff]:
        del _login_attempts[ip]


def _check_login_rate(ip: str) -> None:
    now = time.time()
    with _RATE_LOCK:
        # Keep the map bounded even when every key is fresh (unique-IP flood).
        if len(_login_attempts) >= _MAX_TRACKED_IPS:
            _sweep_stale(now)
        while len(_login_attempts) >= _MAX_TRACKED_IPS:
            oldest = min(
                _login_attempts,
                key=lambda key: max(_login_attempts[key], default=0.0),
            )
            del _login_attempts[oldest]
        # Read-only inspection: do not create a key for a caller we have not
        # recorded yet. Pruning happens here for the policy check; the stored
        # list is compacted when the attempt is recorded below.
        attempts = _prune(_login_attempts.get(ip, []), now)
        if len(attempts) >= _LOGIN_RATE_LIMIT:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many login attempts. Try again later.",
            )


def _record_login_attempt(ip: str) -> None:
    """Append a recorded attempt, compacting its window under the same lock."""
    now = time.time()
    with _RATE_LOCK:
        _login_attempts[ip] = _prune(_login_attempts.get(ip, []), now) + [now]


@router.post("/token")
async def login(
    request: Request,
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
):
    client_ip = request.client.host if request.client else "unknown"
    _check_login_rate(client_ip)

    body = await request.json()
    username = body.get("username", "")
    password = body.get("password", "")

    _record_login_attempt(client_ip)

    if not authenticate_user(config_mgr, username, password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    version = config_mgr.increment_token_version(username)
    access_token = create_access_token(
        data={"sub": username},
        config_mgr=config_mgr,
        token_version=version,
    )
    return {"access_token": access_token, "token_type": "bearer"}


@router.get("/users/me")
async def read_users_me(
    username: str = Depends(get_current_user),
):
    return {"username": username}
