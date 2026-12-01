"""PUT /settings writes database_encryption_enabled raw, bypassing the toggle (#459).

``_SENSITIVE_SETTINGS_KEYS`` (settings_router.py:17) guards only secret_key /
encryption_key / frontend_password.  The at-rest-encryption flag is not among
them, so ``update_settings()`` forwards it straight to ``config_mgr.set_config()``
without the driver check, key handling or DB conversion the sanctioned
``PUT /settings/security`` toggle performs.  Startup then trusts that stored
flag (``cli_service.server._check_config_encryption`` ->
``detect_db_encryption``) ahead of the database's real format.

Observation smokes, no wording snapshots: drive the real route with a recording
config manager (no DB, no JWT, no network) and watch the raw write; pin the
startup flag-precedence structurally.  The gap is a KNOWN BASELINE so routing
the flag through the toggle flips these.  No api_service or cli_service edits.
"""

from __future__ import annotations

import asyncio
import inspect

import pytest
from fastapi import HTTPException

from api_service.routers.settings_router import (
    _FORBIDDEN_SETTINGS_KEYS,
    _SENSITIVE_SETTINGS_KEYS,
    update_settings,
)
from cli_service.server import _check_config_encryption, detect_db_encryption

FLAG = "database_encryption_enabled"
FORGED_VALUE = "true"


class _RecordingMgr:
    """Stands in for ApiConfigManager: records set_config writes, no service DB."""

    def __init__(self) -> None:
        self.writes: list[tuple[str, str]] = []
        self._cfg: dict[str, str] = {}

    def set_config(self, key: str, value: str) -> None:
        self.writes.append((key, value))
        self._cfg[key] = value

    def get_all_config(self) -> dict[str, str]:
        return dict(self._cfg)


def _put(mgr: _RecordingMgr, payload: dict[str, str]) -> dict[str, str]:
    return asyncio.run(update_settings(payload, mgr, "alice"))


def test_put_settings_rejects_encryption_flag() -> None:
    """Fixed (#459): the generic writer refuses the at-rest flag — only the
    sanctioned toggle route (which performs the conversion) may set it."""
    mgr = _RecordingMgr()
    with pytest.raises(HTTPException) as exc:
        _put(mgr, {FLAG: FORGED_VALUE})
    assert exc.value.status_code == 400
    assert mgr.writes == []

    assert FLAG not in _SENSITIVE_SETTINGS_KEYS  # still not a "secret" ...
    assert FLAG in _FORBIDDEN_SETTINGS_KEYS  # ... but forbidden here regardless


def test_secret_key_is_still_rejected_control() -> None:
    """Control (#459): the route guards secret_key but not the encryption flag."""
    mgr = _RecordingMgr()
    with pytest.raises(HTTPException) as exc:
        _put(mgr, {"secret_key": "anysigningkey"})
    assert exc.value.status_code == 400
    assert mgr.writes == []


def test_startup_trusts_db_format_over_stored_flag() -> None:
    """Fixed (#459): the on-disk format decides; the flag is only a hint that
    must agree with it."""
    detect_src = inspect.getsource(detect_db_encryption)
    assert "plain_ok" in detect_src
    assert "encrypted_ok" in detect_src
    assert "Trusting the on-disk format" in detect_src
    # The old flag-first behavior is gone: no bare `return result` that lets
    # a forged flag override the probed format.
    assert "if result is not None:\n            return result\n        return False" not in detect_src
