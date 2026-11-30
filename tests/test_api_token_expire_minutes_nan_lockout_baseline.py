"""``PUT /settings/security`` accepts ``access_token_expire_minutes="nan"`` (#456).

``float("nan")`` compares false to both ``MIN_TOKEN_TTL`` and ``MAX_TOKEN_TTL``,
so the only TTL validator passes a non-finite value. The loop then persists the
raw payload string, not the parsed ``ttl``; ``auth.get_expire_minutes`` re-reads
that raw value and ``create_access_token`` builds ``timedelta(minutes=nan)``,
which raises. Every ``POST /token`` and ``POST /settings/token/refresh`` then
500s until the poisoned ``api_config`` row is repaired by hand.

Observation smokes, no wording snapshots: functional calls through the real
route with a stub config manager (nan accepted + persisted, inf rejected), plus
the real ``auth`` helpers reading the poisoned config and failing to mint a
token. Pinned as a KNOWN BASELINE so an ``isfinite`` guard / normalized write
flips these. No api_service edits.
"""

from __future__ import annotations

import asyncio
import inspect
import math

import pytest
from fastapi import HTTPException

from api_service.auth import create_access_token, get_expire_minutes
from api_service.routers.security_router import update_security_settings


class _StubConfigMgr:
    """In-memory config: records exactly what the route writes."""

    def __init__(self, initial: dict[str, str] | None = None) -> None:
        self.config = dict(initial or {})

    def get_config(self, key: str) -> str | None:
        return self.config.get(key)

    def set_config(self, key: str, value: str) -> None:
        self.config[key] = value


def test_nan_passes_ttl_validator_and_raw_string_is_persisted_known_baseline() -> None:
    """KNOWN BASELINE (#456): nan returns 200 and is stored verbatim, while
    inf is rejected by the ordinary upper bound.
    """
    cfg = _StubConfigMgr()
    result = asyncio.run(
        update_security_settings(
            {"access_token_expire_minutes": "nan"}, None, config_mgr=cfg, _="u"
        )
    )
    assert result == {"updated": True}
    assert cfg.config["access_token_expire_minutes"] == "nan"

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            update_security_settings(
                {"access_token_expire_minutes": "inf"}, None, config_mgr=cfg, _="u"
            )
        )
    assert exc.value.status_code == 400


def test_validator_has_no_finite_guard_known_baseline() -> None:
    """KNOWN BASELINE (#456): the bound check is bare comparisons and the loop
    writes the raw payload value, not the parsed/normalized ``ttl``.
    """
    src = inspect.getsource(update_security_settings)
    assert "if ttl < MIN_TOKEN_TTL or ttl > MAX_TOKEN_TTL:" in src
    assert "isfinite" not in src
    assert "config_mgr.set_config(key, value)" in src


def test_poisoned_config_breaks_token_minting_known_baseline() -> None:
    """KNOWN BASELINE (#456): the persisted "nan" is returned by
    ``get_expire_minutes`` and makes ``create_access_token`` raise, so logins
    and refreshes cannot mint a token at all.
    """
    cfg = _StubConfigMgr(
        {
            "secret_key": "SECRET456",
            "algorithm": "HS256",
            "access_token_expire_minutes": "nan",
        }
    )
    assert math.isnan(get_expire_minutes(cfg))

    with pytest.raises(ValueError):
        create_access_token({"sub": "u"}, cfg)
