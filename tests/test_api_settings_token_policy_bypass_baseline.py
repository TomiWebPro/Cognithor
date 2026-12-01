"""The generic PUT /settings writer bypasses the JWT policy enforced by PUT /settings/security (#198).

``update_settings`` (``api_service/routers/settings_router.py:63-78``) blocks
only ``secret_key`` and then hands every other key straight to
``config_mgr.set_config`` — a raw ``INSERT OR REPLACE``.  The sibling route
``update_security_settings`` (``api_service/routers/security_router.py:36-53``)
clamps ``access_token_expire_minutes`` to ``[0.5, 10.0]`` and rejects anything
else with 400.  ``auth.get_expire_minutes`` / ``auth.get_algorithm`` read those
raw config values back for every minted JWT, so a poisoned value means
near-permanent tokens or a persistent global auth lockout.

Observation smokes: call both real route functions with a recording config
manager (no DB, no JWT signing, no network) and watch which writes land.  The
missing validation is pinned as a KNOWN BASELINE so adding it flips these
assertions; controls prove the sibling route clamps the same value and that the
existing #153 ``secret_key`` guard still holds.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from api_service.auth import get_algorithm, get_expire_minutes
from api_service.routers.security_router import MAX_TOKEN_TTL, update_security_settings
from api_service.routers.settings_router import update_settings

USER = "alice"
OUT_OF_RANGE_TTL = "525600"  # ~1 year, far above MAX_TOKEN_TTL
BOGUS_ALGORITHM = "bogus"


class _Mgr:
    """Recording stand-in for ApiConfigManager (no service DB required)."""

    def __init__(self, **config) -> None:
        self.config: dict[str, str] = dict(config)

    def set_config(self, key: str, value: str) -> None:
        self.config[key] = value

    def get_config(self, key: str, default=None):
        return self.config.get(key, default)

    def get_all_config(self) -> dict:
        return dict(self.config)


def _put_settings(payload: dict, mgr: _Mgr) -> dict:
    return asyncio.run(update_settings(payload, mgr, USER))


def _put_security(payload: dict, mgr: _Mgr) -> dict:
    # `request` is only touched by the encryption branch, absent in these smokes.
    return asyncio.run(update_security_settings(payload, None, mgr))


def test_generic_settings_rejects_out_of_range_ttl() -> None:
    """Fixed (#198): the generic writer enforces the same TTL bounds."""
    mgr = _Mgr()
    with pytest.raises(HTTPException) as exc:
        _put_settings({"access_token_expire_minutes": OUT_OF_RANGE_TTL}, mgr)
    assert exc.value.status_code == 400
    assert "access_token_expire_minutes" not in mgr.config


def test_security_route_rejects_the_same_ttl() -> None:
    """Control (#198): the sibling route clamps that exact value to 400."""
    mgr = _Mgr()
    with pytest.raises(HTTPException) as exc:
        _put_security({"access_token_expire_minutes": OUT_OF_RANGE_TTL}, mgr)
    assert exc.value.status_code == 400
    assert "access_token_expire_minutes" not in mgr.config


def test_generic_settings_rejects_arbitrary_algorithm() -> None:
    """Fixed (#198): only the supported JOSE algorithms are writable."""
    mgr = _Mgr()
    with pytest.raises(HTTPException) as exc:
        _put_settings({"algorithm": BOGUS_ALGORITHM}, mgr)
    assert exc.value.status_code == 400
    assert "algorithm" not in mgr.config
    _put_settings({"algorithm": "HS256"}, mgr)
    assert mgr.config["algorithm"] == "HS256"


def test_auth_reads_only_validated_values() -> None:
    """Fixed (#198): poisoned values cannot be written, so auth never sees them."""
    mgr = _Mgr()
    _put_settings(
        {
            "access_token_expire_minutes": "5",
            "algorithm": "HS256",
        },
        mgr,
    )
    assert get_expire_minutes(mgr) == 5.0
    assert get_algorithm(mgr) == "HS256"


def test_control_secret_key_is_still_blocked_on_generic_route() -> None:
    """Control (#198): the existing #153 secret_key guard still holds."""
    mgr = _Mgr()
    with pytest.raises(HTTPException) as exc:
        _put_settings({"secret_key": "new-secret"}, mgr)
    assert exc.value.status_code == 400
    assert "secret_key" not in mgr.config


def test_generic_settings_rejects_nonfinite_ttl() -> None:
    """Fixed (#198/#456): NaN/inf never reach the config table."""
    for raw in ("nan", "inf", "-inf"):
        mgr = _Mgr()
        with pytest.raises(HTTPException) as exc:
            _put_settings({"access_token_expire_minutes": raw}, mgr)
        assert exc.value.status_code == 400
        assert "access_token_expire_minutes" not in mgr.config


def test_generic_settings_rejects_encryption_flag_and_unknown_keys() -> None:
    """Fixed (#198/#459): the at-rest flag and unknown keys are not writable here."""
    for payload in (
        {"database_encryption_enabled": "true"},
        {"some_future_key": "1"},
    ):
        mgr = _Mgr()
        with pytest.raises(HTTPException) as exc:
            _put_settings(payload, mgr)
        assert exc.value.status_code == 400
