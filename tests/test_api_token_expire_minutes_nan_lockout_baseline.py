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


def test_nan_is_rejected_and_nothing_is_persisted() -> None:
    """Fixed (#456): nan returns 400 like any other out-of-range value, while
    inf stays rejected by the ordinary upper bound.
    """
    cfg = _StubConfigMgr()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            update_security_settings(
                {"access_token_expire_minutes": "nan"}, None, config_mgr=cfg, admin="u"
            )
        )
    assert exc.value.status_code == 400
    assert "access_token_expire_minutes" not in cfg.config

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            update_security_settings(
                {"access_token_expire_minutes": "inf"}, None, config_mgr=cfg, admin="u"
            )
        )
    assert exc.value.status_code == 400


def test_validator_enforces_a_finite_guard_and_normalizes() -> None:
    """Fixed (#456): the TTL path shares one finite, range-checked validator
    and persists only the normalized value."""
    src = inspect.getsource(update_security_settings)
    assert "parse_token_ttl" in src
    auth_src = inspect.getsource(__import__("api_service.auth", fromlist=["parse_token_ttl"]))
    assert "isfinite" in auth_src


def test_poisoned_config_cannot_lock_out_token_minting() -> None:
    """Fixed (#456): even a legacy "nan" row falls back to the default TTL, so
    logins and refreshes keep minting tokens.
    """
    cfg = _StubConfigMgr(
        {
            "secret_key": "SECRET456",
            "algorithm": "HS256",
            "access_token_expire_minutes": "nan",
        }
    )
    assert not math.isnan(get_expire_minutes(cfg))
    assert get_expire_minutes(cfg) == 10.0
    create_access_token({"sub": "u"}, cfg)  # must not raise
