"""A signed JWT with no `ver` claim bypasses the only revocation check (#290).

``get_current_user`` (``api_service/auth.py:100-104``) gates the
``get_token_version`` comparison behind ``if token_ver is not None``, while both
legitimate token issuers always embed ``ver``. Anyone holding the HS256 signing
key can therefore mint a ``{"sub": "admin", "exp": <far future>}`` token with
no ``ver`` claim, and no login, password rotation or version bump can ever
revoke it — a permanent admin credential.

Observation smokes: call the *real* ``get_current_user`` with recording stubs
and forged JWTs — no service DB, no network. The missing-``ver`` bypass is
pinned as a KNOWN BASELINE so an auth-layer fix flips these assertions;
controls prove a stale ``ver`` is still rejected and a current one accepted.
No api_service edits.
"""

from __future__ import annotations

import asyncio
import inspect
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from jose import jwt

from api_service.auth import create_access_token, get_current_user

SECRET = "FORGED-HS256-SIGNING-KEY"
ALGORITHM = "HS256"
ADMIN = "admin"
CURRENT_VERSION = 7
SUPERSEDED_DETAIL = "Token superseded by another login"


class _Mgr:
    """Recording stand-in for ApiConfigManager (no service DB required)."""

    def __init__(self) -> None:
        self.version = CURRENT_VERSION
        self.token_version_calls: list[str] = []

    def get_config(self, key: str):
        return {
            "secret_key": SECRET,
            "algorithm": ALGORITHM,
            "access_token_expire_minutes": 10,
        }.get(key)

    def user_exists(self, username: str) -> bool:
        return username == ADMIN

    def get_token_version(self, username: str) -> int:
        self.token_version_calls.append(username)
        return self.version


def _request() -> SimpleNamespace:
    """Minimal request: no auth_token override, so the passed token is used."""
    return SimpleNamespace(state=SimpleNamespace(auth_token=None))


def _call(mgr: _Mgr, token: str) -> str:
    return asyncio.run(get_current_user(_request(), token=token, config_mgr=mgr))


def _decode(token: str) -> dict:
    return jwt.decode(token, SECRET, algorithms=[ALGORITHM])


def _forged(mgr: _Mgr, payload: dict) -> str:
    """Sign with the leaked key (issue #182): a far-future exp, any claims."""
    claims = dict(payload)
    claims["exp"] = datetime.now(timezone.utc) + timedelta(days=3650)
    return jwt.encode(claims, mgr.get_config("secret_key"), algorithm=ALGORITHM)


def test_control_current_ver_token_is_accepted() -> None:
    """Control (#290): a fresh, legitimate token with the current ver works."""
    mgr = _Mgr()
    token = create_access_token({"sub": ADMIN}, mgr, token_version=CURRENT_VERSION)
    assert _call(mgr, token) == ADMIN
    assert mgr.token_version_calls == [ADMIN]


def test_control_stale_ver_token_is_rejected() -> None:
    """Control (#290): the revocation mechanism works when `ver` is present."""
    mgr = _Mgr()
    token = _forged(mgr, {"sub": ADMIN, "ver": CURRENT_VERSION - 1})
    with pytest.raises(HTTPException) as exc:
        _call(mgr, token)
    assert exc.value.status_code == 401
    assert exc.value.detail == SUPERSEDED_DETAIL
    assert mgr.token_version_calls == [ADMIN]


def test_forged_token_without_ver_is_rejected() -> None:
    """Fixed (#290): a signed token with no `ver` is rejected as superseded —
    the check no longer short-circuits on a missing claim.
    """
    mgr = _Mgr()
    token = _forged(mgr, {"sub": ADMIN})  # no ver claim at all
    with pytest.raises(HTTPException) as exc:
        _call(mgr, token)
    assert exc.value.status_code == 401
    assert exc.value.detail == SUPERSEDED_DETAIL
    assert mgr.token_version_calls == [ADMIN]


def test_explicit_null_ver_is_rejected() -> None:
    """Fixed (#290): `"ver": null` compares unequal to the stored version, so
    it is rejected exactly like any other stale claim.
    """
    mgr = _Mgr()
    token = _forged(mgr, {"sub": ADMIN, "ver": None})
    with pytest.raises(HTTPException) as exc:
        _call(mgr, token)
    assert exc.value.status_code == 401
    assert exc.value.detail == SUPERSEDED_DETAIL
    assert mgr.token_version_calls == [ADMIN]


def test_revocation_check_is_unconditional() -> None:
    """Fixed (#290): the version comparison is not gated on claim presence."""
    src = inspect.getsource(get_current_user)
    assert 'token_ver = payload.get("ver")' in src
    assert "if token_ver is not None:" not in src
    assert "get_token_version" in src


def test_create_access_token_embeds_ver_only_when_given_known_baseline() -> None:
    """KNOWN BASELINE (#290): legitimate issuers always get `ver`; a forger
    simply omits it, so a missing claim is indistinguishable from a legacy
    token on the verification side.
    """
    mgr = _Mgr()
    with_ver = _decode(
        create_access_token({"sub": ADMIN}, mgr, token_version=CURRENT_VERSION)
    )
    without = _decode(create_access_token({"sub": ADMIN}, mgr))
    assert with_ver["ver"] == CURRENT_VERSION
    assert "ver" not in without
