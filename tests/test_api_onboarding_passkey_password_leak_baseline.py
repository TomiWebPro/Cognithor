"""/onboarding/passkey hands any JWT holder the first account's live password (#285).

``_get_passkey_data`` selects the first ``api_users`` row and returns the
configured ``frontend_password``; both GET routes (``get_onboarding_passkey``
and its ``.qr`` sibling) bind the authenticated identity to ``_`` and never
compare it to the returned ``username``. ``base64.urlsafe_b64encode`` is only
an encoding — the CLI decodes exactly that shape — and ``/onboarding`` is on
the encryption middleware's excluded-prefix list, so the credential travels in
cleartext. A low-privilege JWT is therefore a working login for the admin
account.

Observation smokes, no DB or network: (1) structural — inspect the real route
signatures, source and middleware exclusion; (2) functional — call the real
functions with recording stubs and an attacker identity, watching the sentinel
password flow into the decoded passkey blob. Pinned as a KNOWN BASELINE so an
auth-layer fix flips these assertions; a control proves the JWT gate still
exists. No api_service edits.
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
from api_service.middleware import EXCLUDED_PREFIXES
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
    """First DB row is the admin; its frontend_password is a live credential."""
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
    assert isinstance(params["_"].default, DependsParam)
    assert params["_"].default.dependency is get_current_user


def test_get_passkey_data_returns_first_user_and_live_password_known_baseline() -> None:
    """KNOWN BASELINE (#285): the helper selects the first api_users row (not
    the caller's) and returns frontend_password verbatim in the payload.
    """
    data = _get_passkey_data(_stub_config_mgr())
    assert data["username"] == ADMIN_USER
    assert data["password"] == LIVE_PASSWORD
    assert "password" in data
    src = inspect.getsource(_get_passkey_data)
    assert "SELECT username FROM api_users ORDER BY id LIMIT 1" in src
    assert 'get_config("frontend_password")' in src


@pytest.mark.parametrize("route", (get_onboarding_passkey, get_onboarding_passkey_qr))
def test_routes_bind_caller_to_underscore_never_compare_identity_known_baseline(
    route,
) -> None:
    """KNOWN BASELINE (#285): the authenticated caller is discarded and the
    helper is called with only config_mgr — no sub/username ownership check.
    """
    src = inspect.getsource(route)
    body = src.split("\n):\n", 1)[1]
    assert "_get_passkey_data(config_mgr)" in body
    for marker in (".sub", "current_user", "==", "!=", "username"):
        assert marker not in body, (route.__name__, marker)
    assert isinstance(inspect.signature(route).parameters["_"].default, DependsParam)


def test_any_jwt_holder_gets_the_admin_password_blob_known_baseline() -> None:
    """KNOWN BASELINE (#285): drive the real GET route with an attacker JWT
    holder and decode the returned blob with the CLI's exact inverse — the
    admin's live login password is there for the taking.
    """
    result = asyncio.run(
        get_onboarding_passkey(_=ATTACKER, config_mgr=_stub_config_mgr())
    )
    decoded = json.loads(base64.urlsafe_b64decode(result["passkey"]))
    assert decoded["username"] == ADMIN_USER
    assert decoded["password"] == LIVE_PASSWORD


def test_qr_route_publishes_the_same_credential_blob_known_baseline() -> None:
    """KNOWN BASELINE (#285): the sibling QR route calls the same helper with
    the same discarded identity, so it leaks the credential too.
    """
    src = inspect.getsource(get_onboarding_passkey_qr)
    assert "_get_passkey_data(config_mgr)" in src
    assert "_encode_passkey(data)" in src
    result = asyncio.run(
        get_onboarding_passkey_qr(_=ATTACKER, config_mgr=_stub_config_mgr())
    )
    assert result.media_type == "image/png"


def test_encode_passkey_is_plain_base64_not_protection_known_baseline() -> None:
    """KNOWN BASELINE (#285): base64 is reversible by anyone; no encryption,
    signature or expiry wraps the credential.
    """
    blob = _encode_passkey({"username": ADMIN_USER, "password": LIVE_PASSWORD})
    assert json.loads(base64.urlsafe_b64decode(blob))["password"] == LIVE_PASSWORD
    assert "encrypt" not in inspect.getsource(_encode_passkey).lower()


def test_onboarding_is_excluded_from_encryption_middleware_known_baseline() -> None:
    """KNOWN BASELINE (#285): /onboarding is on the excluded-prefix list, so
    the leaked credential is returned as cleartext JSON, not an AES payload.
    """
    assert "/onboarding" in EXCLUDED_PREFIXES
    assert "/onboarding/passkey".startswith(EXCLUDED_PREFIXES[0])
