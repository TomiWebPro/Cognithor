"""bcrypt's 72-byte password limit is unhandled: phantom users and 500s (#236).

bcrypt 5.0.0 rejects passwords longer than 72 bytes with ``ValueError``.  No
layer above ``hash_password`` / ``verify_password`` (``api_service/database.py:31-36``)
checks or catches it:

* ``_validate_password`` (``settings_router.py:27-51``) has a minimum and
  character-class checks but no maximum, so an 80-character password passes.
* ``ApiConfigManager.create_user`` (``database.py:185-194``) catches every
  exception and returns ``False``; the route (``settings_router.py:105-106``)
  discards that bool and still answers ``{"created": true}`` — a phantom user.
* ``verify_password`` (``database.py:196-203``) calls ``bcrypt.checkpw``
  unguarded, so a long password at ``POST /token`` raises instead of failing
  verification cleanly.

Observation smokes: call the real helpers and the real route with recording
stand-ins (no DB, no JWT, no network).  The current behavior is pinned as a
KNOWN BASELINE so adding a bound flips these assertions; controls prove a
normal password still hashes, verifies and creates cleanly.
"""

from __future__ import annotations

import asyncio

import pytest

from api_service.database import ApiConfigManager, hash_password, verify_password
from api_service.routers.settings_router import _validate_password, create_user

# Satisfies _validate_password's min-8 / upper / lower / digit checks, but is
# 83 bytes — past bcrypt's hard 72-byte limit.
LONG = "Aa1" + "x" * 80
SHORT = "Short9Aa"


def test_validation_accepts_a_password_bcrypt_refuses() -> None:
    """KNOWN BASELINE (#236): no max length, so the long password passes."""
    assert len(LONG.encode("utf-8")) > 72
    assert _validate_password(LONG) is None  # no HTTPException(400)


def test_raw_bcrypt_helpers_raise_on_long_password() -> None:
    """KNOWN BASELINE (#236): hash/verify both raise ValueError, not False."""
    with pytest.raises(ValueError, match="72 bytes"):
        hash_password(LONG)
    hashed = hash_password(SHORT)
    with pytest.raises(ValueError, match="72 bytes"):
        verify_password(LONG, hashed)


def test_create_user_route_claims_success_for_a_phantom_user() -> None:
    """KNOWN BASELINE (#236): the route ignores create_user()'s False."""

    class _Mgr:
        def __init__(self) -> None:
            self.created: list[str] = []

        def user_exists(self, username: str) -> bool:
            return False

        def create_user(self, username: str, password: str) -> bool:
            # Mirrors the real manager: bcrypt raises, the exception is
            # swallowed, no row is inserted and False is returned.
            try:
                hash_password(password)
            except ValueError:
                return False
            self.created.append(username)
            return True

    mgr = _Mgr()
    result = asyncio.run(create_user({"username": "bob", "password": LONG}, mgr, "tester"))
    assert result == {"username": "bob", "created": True}  # claims success
    assert mgr.created == []  # but no account was ever written


def test_real_manager_swallows_the_value_error_and_returns_false() -> None:
    """KNOWN BASELINE (#236): create_user eats bcrypt's ValueError."""

    class _Svc:
        def execute(self, sql: str, params: tuple) -> None:
            raise AssertionError("no INSERT should be attempted for a refused hash")

    mgr = object.__new__(ApiConfigManager)  # no constructor / service DB
    mgr._svc = _Svc()
    assert mgr.create_user("bob", LONG) is False


def test_control_normal_password_still_round_trips() -> None:
    """Control (#236): a <=72-byte password hashes and verifies normally."""
    hashed = hash_password(SHORT)
    assert verify_password(SHORT, hashed)
    assert not verify_password("Wrong9Aa", hashed)
