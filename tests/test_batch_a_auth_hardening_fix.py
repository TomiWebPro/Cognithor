"""Batch-A auth hardening regressions (#517/#518/#519/#520/#526/#503/#504).

Covers the fixes with no prior baseline pin:

* #517 — only failed logins consume the brute-force budget; successes refund.
* #518 — the per-IP throttle state is bounded (no defaultdict growth, stale
  sweep + LRU eviction under a lock).
* #519 — check-and-record is a single atomic helper called before the first
  await (verified structurally + under threaded contention).
* #520 — unknown-user verification pays the bcrypt work factor (dummy hash).
* #526 — token refresh requires password re-authentication and is throttled.
* #503 — the encryption toggle runs off the event loop and is throttled.
* #504 — user-management bcrypt runs in the worker threadpool + rate limited.

No DB, no network; recording stand-ins plus the real route/helper functions.
"""

from __future__ import annotations

import asyncio
import inspect
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api_service.routers import auth_router, security_router, settings_router
from api_service.routers.auth_router import (
    _check_and_record_login_attempt,
    _refund_login_attempt,
)
from api_service.routers.security_router import refresh_token
from api_service.database import ApiConfigManager


def _reset_login_state() -> None:
    auth_router._login_attempts.clear()


def test_only_failures_consume_the_brute_force_budget() -> None:
    """Fixed (#517): five successes never lock out the sixth request."""
    _reset_login_state()
    ip = "10.0.0.517"
    for _ in range(5):
        _check_and_record_login_attempt(ip)
        _refund_login_attempt(ip)  # what login() does on success
    # Sixth legitimate login still passes the gate.
    _check_and_record_login_attempt(ip)
    _refund_login_attempt(ip)


def test_five_failures_still_yield_429() -> None:
    """Fixed (#517): the brute-force cap itself is unchanged."""
    _reset_login_state()
    ip = "10.0.0.518"
    for _ in range(5):
        _check_and_record_login_attempt(ip)
    with pytest.raises(HTTPException) as exc:
        _check_and_record_login_attempt(ip)
    assert exc.value.status_code == 429


def test_login_state_is_bounded_across_many_ips() -> None:
    """Fixed (#518): one request per address cannot grow the map forever."""
    _reset_login_state()
    for i in range(auth_router._MAX_TRACKED_IPS + 500):
        _check_and_record_login_attempt(f"192.0.2.{i // 256}.{i % 256}")
    assert len(auth_router._login_attempts) <= auth_router._MAX_TRACKED_IPS
    # Stale entries (older than the window) are swept on pressure.
    assert len(auth_router._login_attempts) == auth_router._MAX_TRACKED_IPS


def test_check_and_record_is_atomic_under_contention() -> None:
    """Fixed (#519): 50 concurrent arrivals from one IP yield ≤5 admissions."""
    _reset_login_state()
    ip = "10.0.0.519"
    admitted = []
    lock = threading.Lock()

    def attempt() -> None:
        try:
            _check_and_record_login_attempt(ip)
        except HTTPException:
            return
        with lock:
            admitted.append(1)

    threads = [threading.Thread(target=attempt) for _ in range(50)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(admitted) == 5


def test_login_route_records_before_first_await() -> None:
    """Fixed (#519): no suspension point sits inside the check→record window."""
    src = inspect.getsource(auth_router.login)
    check_pos = src.index("_check_and_record_login_attempt")
    await_pos = src.index("await request.json()")
    assert check_pos < await_pos
    assert "_login_attempts[client_ip].append" not in src


def test_unknown_user_costs_a_bcrypt_work_factor() -> None:
    """Fixed (#520): misses burn comparable work to hits (timing oracle closed)."""
    mgr = object.__new__(ApiConfigManager)
    mgr._svc = SimpleNamespace(
        query_one=lambda sql, params=None: None  # unknown user
    )
    start = time.perf_counter()
    assert mgr.verify_user("nobody", "SomePass1") is False
    elapsed_ms = (time.perf_counter() - start) * 1000
    assert elapsed_ms > 50  # a bare early-return would take ~1ms


def test_refresh_requires_password_reauthentication(monkeypatch) -> None:
    """Fixed (#526): a bare access token no longer extends itself."""

    class _Mgr:
        def __init__(self) -> None:
            self.config = {
                "secret_key": "s" * 32,
                "algorithm": "HS256",
                "access_token_expire_minutes": "10",
            }
            self.versions = {"alice": 3}

        def get_token_version(self, username: str) -> int:
            return self.versions[username]

        def verify_user(self, username: str, password: str) -> bool:
            return password == "Correct1Pass"

        def get_config(self, key: str, default=None):
            return self.config.get(key, default)

    mgr = _Mgr()
    # No password at all → 401.
    with pytest.raises(HTTPException) as exc:
        asyncio.run(refresh_token({}, mgr, "alice"))
    assert exc.value.status_code == 401
    # Wrong password → 401.
    with pytest.raises(HTTPException) as exc:
        asyncio.run(refresh_token({"password": "Wrong1Pass"}, mgr, "alice"))
    assert exc.value.status_code == 401
    # Correct password → fresh token at the current version.
    monkeypatch.setattr("api_service.encryption.load_server_key", lambda _config: "test-key")
    out = asyncio.run(refresh_token({"password": "Correct1Pass"}, mgr, "alice"))
    assert out["token_type"] == "bearer"
    assert out["access_token"]

    src = inspect.getsource(refresh_token)
    assert "verify_user" in src
    assert "_check_refresh_rate" in src


def test_encryption_toggle_is_offloaded_and_throttled() -> None:
    """Fixed (#503): full-DB rewrites leave the event loop; back-to-back
    toggles are rejected."""
    src = inspect.getsource(security_router.update_security_settings)
    assert "run_in_threadpool" in src
    assert "_TOGGLE_MIN_INTERVAL" in src

    security_router._last_toggle_at = time.time()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            security_router.update_security_settings(
                {"database_encryption_enabled": "true"},
                SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
                    encryption_in_progress=False,
                    endpoint_mgr=SimpleNamespace(
                        log=SimpleNamespace(db=SimpleNamespace(
                            toggle_encryption=lambda e: None
                        ))
                    ),
                ))),
                SimpleNamespace(
                    toggle_encryption=lambda e: None,
                    set_config=lambda k, v: None,
                ),
                "admin",
            )
        )
    assert exc.value.status_code == 429


def test_user_routes_offload_bcrypt_and_rate_limit() -> None:
    """Fixed (#504): bcrypt runs in a worker thread; bursts are throttled."""
    for fn in (settings_router.create_user, settings_router.change_password):
        src = inspect.getsource(fn)
        assert "run_in_threadpool" in src
        assert "_check_user_route_rate" in src
