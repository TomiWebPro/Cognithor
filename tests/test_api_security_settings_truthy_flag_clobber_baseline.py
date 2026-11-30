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
def test_noncanonical_truthy_is_canonicalized_then_clobbered_known_baseline(raw: str) -> None:
    """KNOWN BASELINE (#495): toggle sees True, store keeps raw, startup sees False."""
    mgr, request, result = _put({FLAG: raw})

    assert result == {"updated": True}
    assert mgr.toggles == [True]  # route's broad truthy grammar
    assert request._log_db.toggles == [True]
    assert (FLAG, "true") in mgr.writes  # its own canonical write ...
    assert mgr.writes[-1] == (FLAG, raw)  # ... overwritten by the raw loop
    assert mgr._cfg[FLAG] == raw
    assert _startup_sees_encrypted(mgr._cfg[FLAG]) is False


def test_whitespace_true_decrypts_but_startup_reports_encrypted_known_baseline() -> None:
    """KNOWN BASELINE (#495): "true " toggles OFF yet startup reads it as ON."""
    mgr, _request, result = _put({FLAG: "true "})

    assert result == {"updated": True}
    assert mgr.toggles == [False]  # "true " not in the broad truthy tuple
    assert mgr.writes[-1] == (FLAG, "true ")  # raw survives verbatim
    assert _startup_sees_encrypted(mgr._cfg[FLAG]) is True


def test_route_truthy_grammar_diverges_from_startup_predicate_known_baseline() -> None:
    """KNOWN BASELINE (#495): two different parsers, canonical write discarded."""
    route_src = inspect.getsource(update_security_settings)
    assert 'in ("true", "1", "yes")' in route_src
    assert 'config_mgr.set_config(\n                "database_encryption_enabled", str(enable).lower(),\n            )' in route_src
    assert "for key, value in payload.items():" in route_src
    assert "config_mgr.set_config(key, value)" in route_src

    startup_src = inspect.getsource(_check_config_encryption)
    assert 'val = row["value"].strip().lower()' in startup_src
    assert 'return val == "true"' in startup_src
