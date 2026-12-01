"""bcrypt's 72-byte password limit is handled via pre-hashing (#236, FIXED).

bcrypt 5.0.0 rejects passwords longer than 72 bytes with ``ValueError``. The
fix pre-hashes every password with SHA-256 (base64, 44 bytes) inside
``hash_password`` / ``verify_password`` (``api_service/database.py``), so any
length is accepted without silent truncation. ``verify_password`` additionally
falls back to a legacy raw-bcrypt check so hashes written before the migration
keep working, and returns ``False`` (never raises) on garbage input.
``create_user`` still returns a bool, but the route now checks it and answers
500 instead of claiming success for a phantom user.

Regression tests: real helpers plus the real route with recording stand-ins
(no DB, no JWT, no network). Controls prove a normal password still hashes,
verifies and creates cleanly.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import bcrypt
import pytest
from fastapi import HTTPException

from api_service.database import ApiConfigManager, hash_password, verify_password
from api_service.routers.settings_router import _validate_password, create_user

# Satisfies _validate_password's min-8 / upper / lower / digit checks, but is
# 83 bytes — past bcrypt's hard 72-byte limit.
LONG = "Aa1" + "x" * 80
SHORT = "Short9Aa"


def test_validation_has_no_upper_bound_because_prehash_removes_it() -> None:
    """Fixed (#236): any length passes validation; bcrypt never sees it raw."""
    assert len(LONG.encode("utf-8")) > 72
    assert _validate_password(LONG) is None


def test_long_password_hashes_and_verifies_without_raising() -> None:
    """Fixed (#236): pre-hashed inputs never trigger the 72-byte ValueError."""
    hashed = hash_password(LONG)
    assert verify_password(LONG, hashed)
    assert not verify_password(LONG + "y", hashed)


def test_legacy_raw_bcrypt_hashes_still_verify() -> None:
    """Fixed (#236): migration fallback — a pre-fix hash for a short password
    still authenticates after the pre-hash change."""
    legacy = bcrypt.hashpw(SHORT.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
    assert verify_password(SHORT, legacy)
    assert not verify_password("Wrong9Aa", legacy)


def test_verify_password_returns_false_instead_of_raising() -> None:
    """Fixed (#236): over-long input against a legacy hash is a clean miss."""
    legacy = bcrypt.hashpw(SHORT.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
    assert verify_password(LONG, legacy) is False
    assert verify_password("anything", "not-a-hash") is False


def test_create_user_route_surfaces_a_failed_insert() -> None:
    """Fixed (#236): the route no longer claims success when nothing was written."""

    class _Mgr:
        def user_exists(self, username: str) -> bool:
            return False

        def create_user(self, username: str, password: str) -> bool:
            return False  # e.g. a DB-level failure

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            create_user(
                {"username": "bob", "password": LONG},
                SimpleNamespace(client=None),
                _Mgr(),
                "tester",
            )
        )
    assert exc.value.status_code == 500


def test_create_user_route_reports_success_for_a_long_password() -> None:
    """Fixed (#236): a >72-byte password creates a real account, honestly."""

    class _Mgr:
        def __init__(self) -> None:
            self.created: list[str] = []

        def user_exists(self, username: str) -> bool:
            return False

        def create_user(self, username: str, password: str) -> bool:
            self.created.append(username)
            hash_password(password)  # would have raised pre-fix
            return True

    mgr = _Mgr()
    result = asyncio.run(
        create_user(
            {"username": "bob", "password": LONG},
            SimpleNamespace(client=None),
            mgr,
            "tester",
        )
    )
    assert result == {"username": "bob", "created": True}
    assert mgr.created == ["bob"]


def test_control_normal_password_still_round_trips() -> None:
    """Control (#236): a <=72-byte password hashes and verifies normally."""
    hashed = hash_password(SHORT)
    assert verify_password(SHORT, hashed)
    assert not verify_password("Wrong9Aa", hashed)
