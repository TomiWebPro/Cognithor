"""``PUT /settings/security`` stores non-canonical truthy values (#495).

The sanctioned toggle accepts a broader truthy grammar than startup does:
``security_router.update_security_settings`` treats ``"true"``/``"1"``/``"yes"``
(case-insensitive) as enabled, writes its own canonical ``str(enable).lower()``,
then the generic loop overwrites that with the raw payload string. Startup's
``cli_service.server._check_config_encryption`` accepts only
``val.strip().lower() == "true"``. On an already-encrypted DB the toggle is a
no-op, so the raw value lands in ``api_config`` while the request still returns
``{"updated": True}``.

KNOWN BASELINE observation smokes: drive the real route with recording
stand-ins (no DB, no JWT, no network) and READ the stored flag plus the startup
predicate's boolean result — never response wording. No api_service or
cli_service edits, no issue Status flips. Normalizing the payload once at the
boundary flips these pins.
"""

from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace

import pytest

from api_service.routers.security_router import update_security_settings
from cli_service.server import _check_config_encryption

FLAG = "database_encryption_enabled"


class _RecordingMgr:
    """ApiConfigManager stand-in: records toggle + set_config writes, no DB."""

    def __init__(self) -> None:
        self.toggles: list[bool] = []
        self.writes: list[tuple[str, str]] = []
        self._cfg: dict[str, str] = {}

    def toggle_encryption(self, enable: bool) -> None:
        self.toggles.append(enable)

    def set_config(self, key: str, value: str) -> None:
        self.writes.append((key, value))
        self._cfg[key] = value

    def get_all_config(self) -> dict[str, str]:
        return dict(self._cfg)


class _LogDb:
    def __init__(self) -> None:
        self.toggles: list[bool] = []

    def toggle_encryption(self, enable: bool) -> None:
        self.toggles.append(enable)


class _Request:
    """Minimal request: only .app.state fields the route touches."""

    def __init__(self) -> None:
        self._log_db = _LogDb()
        endpoint_mgr = SimpleNamespace(log=SimpleNamespace(db=self._log_db))
        self.app = SimpleNamespace(
            state=SimpleNamespace(
                encryption_in_progress=False,
                endpoint_mgr=endpoint_mgr,
            ),
        )


def _put(payload: dict[str, str]):
    mgr = _RecordingMgr()
    request = _Request()
    result = asyncio.run(update_security_settings(payload, request, mgr, "alice"))
    return mgr, request, result


class _StartupSvc:
    """Stand-in whose query_one returns whatever flag value was stored."""

    def __init__(self, stored: str) -> None:
        self.stored = stored

    def query_one(self, _sql: str) -> dict[str, str]:
        return {"value": self.stored}


def _startup_sees_encrypted(stored: str):
    return _check_config_encryption(_StartupSvc(stored))


@pytest.mark.parametrize("raw", ["yes", "1", "YES"])
def test_noncanonical_spellings_are_rejected(raw: str) -> None:
    """Fixed (#495): only canonical "true"/"false" reach the store; the old
    broad truthy grammar is gone, so nothing desyncs from startup."""
    from fastapi import HTTPException as _HTTPException
    from api_service.routers import security_router as _router

    _router._last_toggle_at = 0.0
    mgr, request = _RecordingMgr(), _Request()
    with pytest.raises(_HTTPException) as exc:
        asyncio.run(
            update_security_settings({FLAG: raw}, request, mgr, "alice")
        )
    assert exc.value.status_code == 400
    assert mgr.toggles == []
    assert mgr.writes == []


def test_whitespace_true_is_accepted_but_stored_canonically() -> None:
    """Fixed (#495): surrounding whitespace is tolerated at the boundary yet
    the store only ever holds the canonical spelling startup understands."""
    from api_service.routers import security_router as _router

    _router._last_toggle_at = 0.0
    mgr, request, result = _put({FLAG: "true "})

    assert result == {"updated": True}
    assert mgr.toggles == [True]
    assert mgr.writes == [(FLAG, "true")]
    assert _startup_sees_encrypted(mgr._cfg[FLAG]) is True


def test_canonical_true_round_trips_to_startup() -> None:
    """Fixed (#495): "true" toggles on, stores canonically, startup agrees."""
    from api_service.routers import security_router as _router

    _router._last_toggle_at = 0.0
    mgr, request, result = _put({FLAG: "true"})

    assert result == {"updated": True}
    assert mgr.toggles == [True]
    assert mgr.writes == [(FLAG, "true")]
    assert _startup_sees_encrypted(mgr._cfg[FLAG]) is True


def test_canonical_false_round_trips_to_startup() -> None:
    """Fixed (#495): "false" toggles off, stores canonically, startup agrees."""
    from api_service.routers import security_router as _router

    _router._last_toggle_at = 0.0
    mgr, _request, result = _put({FLAG: "false"})

    assert result == {"updated": True}
    assert mgr.toggles == [False]
    assert mgr.writes == [(FLAG, "false")]
    assert _startup_sees_encrypted(mgr._cfg[FLAG]) is False


def test_route_uses_one_canonical_parser() -> None:
    """Fixed (#495): the broad grammar and the raw clobbering loop are gone;
    only validated, normalized values are persisted."""
    route_src = inspect.getsource(update_security_settings)
    assert 'in ("true", "1", "yes")' not in route_src
    assert "config_mgr.set_config(key, value)" not in route_src
    assert "normalized" in route_src

    startup_src = inspect.getsource(_check_config_encryption)
    assert 'val = row["value"].strip().lower()' in startup_src
    assert 'return val == "true"' in startup_src
