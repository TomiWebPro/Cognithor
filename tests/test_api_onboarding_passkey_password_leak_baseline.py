"""The onboarding passkey identifies the caller and carries no password (#285, FIXED).

``_get_passkey_data`` now takes the authenticated ``current_user`` and returns
only that account's username plus connection metadata — the old code returned
the first ``api_users`` row's username together with the live
``frontend_password`` to whoever held any JWT (base64 is an encoding, not
protection). Both GET routes bind the caller as ``current_user`` and pass it
through; the password field is gone entirely, so there is nothing for a
low-privilege holder to decode.

Regression tests: structural route checks plus real function calls with
recording stubs (no DB, no network). The QR PNG step is stubbed to keep the
observation on the payload.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
from types import SimpleNamespace

import pytest
from fastapi.params import Depends as DependsParam

from api_service.auth import get_current_user
from api_service.routers import onboarding_router
from api_service.routers.onboarding_router import (
    _encode_passkey,
    _get_passkey_data,
    get_onboarding_passkey,
    get_onboarding_passkey_qr,
)

ATTACKER = "low-privilege-jwt-holder"
ADMIN_USER = "admin"
LIVE_PASSWORD = "LIVE-ADMIN-LOGIN-PASSWORD"


def _stub_config_mgr():
    """First DB row is the admin; its frontend_password must stay server-side."""
    svc = SimpleNamespace(
        _cipher_available=True,
        query_one=lambda sql: {"username": ADMIN_USER},
    )
    return SimpleNamespace(
        _svc=svc,
        get_all_config=lambda: {"api_host": "127.0.0.1", "api_port": "8000"},
        get_config=lambda key: LIVE_PASSWORD if key == "frontend_password" else None,
    )


@pytest.fixture(autouse=True)
def _no_qr_png(monkeypatch):
    """Keep the observation on the passkey payload, not QR PNG encoding."""
    monkeypatch.setattr(onboarding_router, "_generate_qr", lambda _text: b"QR")


@pytest.mark.parametrize("route", (get_onboarding_passkey, get_onboarding_passkey_qr))
def test_control_routes_require_a_jwt(route) -> None:
    """Control (#285): both routes are still gated by Depends(get_current_user)."""
    params = inspect.signature(route).parameters
    assert isinstance(params["current_user"].default, DependsParam)
    assert params["current_user"].default.dependency is get_current_user


def test_get_passkey_data_returns_caller_identity_without_password() -> None:
    """Fixed (#285): the helper returns the caller's username and no password."""
    data = _get_passkey_data(_stub_config_mgr(), ATTACKER)
    assert data["username"] == ATTACKER
    assert "password" not in data
    src = inspect.getsource(_get_passkey_data)
    assert "ORDER BY id LIMIT 1" not in src
    assert 'get_config("frontend_password")' not in src


@pytest.mark.parametrize("route", (get_onboarding_passkey, get_onboarding_passkey_qr))
def test_routes_pass_the_caller_identity_through(route) -> None:
    """Fixed (#285): the authenticated caller is bound and forwarded."""
    src = inspect.getsource(route)
    body = src.split("\n):\n", 1)[1]
    assert "_get_passkey_data(config_mgr, current_user)" in body


def test_any_jwt_holder_gets_only_their_own_user_blob() -> None:
    """Fixed (#285): an attacker JWT decodes to their own username, no secret."""
    result = asyncio.run(
        get_onboarding_passkey(current_user=ATTACKER, config_mgr=_stub_config_mgr())
    )
    decoded = json.loads(base64.urlsafe_b64decode(result["passkey"]))
    assert decoded["username"] == ATTACKER
    assert "password" not in decoded
    assert LIVE_PASSWORD not in json.dumps(decoded)


def test_qr_route_publishes_no_credential_blob() -> None:
    """Fixed (#285): the sibling QR route carries the same redacted payload."""
    src = inspect.getsource(get_onboarding_passkey_qr)
    assert "_get_passkey_data(config_mgr, current_user)" in src
    result = asyncio.run(
        get_onboarding_passkey_qr(current_user=ATTACKER, config_mgr=_stub_config_mgr())
    )
    assert result.media_type == "image/png"


def test_encode_passkey_carries_no_secret_by_construction() -> None:
    """Fixed (#285): the encoder is unchanged, but no password ever reaches it."""
    blob = _encode_passkey({"username": ADMIN_USER, "host": "h"})
    assert json.loads(base64.urlsafe_b64decode(blob)) == {"username": ADMIN_USER, "host": "h"}
