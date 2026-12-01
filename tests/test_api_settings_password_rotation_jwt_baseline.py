"""Password rotation leaves `token_version` untouched, so old JWTs stay valid (#194).

``change_password`` (``api_service/routers/settings_router.py:109-126``) rewrites
the password hash with a raw ``UPDATE api_users SET hashed_password = ?`` and
never calls ``config_mgr.increment_token_version``.  The only superseded-token
check (``api_service/auth.py:100-104``) compares the JWT ``ver`` claim to that
version, and login (``auth_router.py:52``) is its only increment site — so a
token stolen before the documented rotation survives rotation.

Observation smokes: call the real route with a recording config manager and
watch which writes happen — no DB, no JWT signing, no network.  The missing
version bump is pinned as a KNOWN BASELINE so adding it flips these assertions;
a control proves the increment method itself exists and works.
"""

from __future__ import annotations

import asyncio

from api_service.routers.settings_router import change_password

USERNAME = "alice"
OLD_PASSWORD = "OldPass9x"
NEW_PASSWORD = "Rotated9Password"


class _Svc:
    def __init__(self) -> None:
        self.executes: list[tuple[str, tuple]] = []

    def execute(self, sql: str, params: tuple) -> None:
        self.executes.append((sql, params))


class _Mgr:
    """Recording stand-in for ApiConfigManager (no service DB required)."""

    def __init__(self) -> None:
        self._svc = _Svc()
        self.version_bumps: list[str] = []
        self.verified: list[tuple[str, str]] = []

    def verify_user(self, username: str, password: str) -> bool:
        self.verified.append((username, password))
        return True

    def increment_token_version(self, username: str) -> int:
        self.version_bumps.append(username)
        return len(self.version_bumps)


def _rotate(mgr: _Mgr) -> dict:
    return asyncio.run(
        change_password(
            {"old_password": OLD_PASSWORD, "new_password": NEW_PASSWORD},
            None,
            mgr,
            USERNAME,
        )
    )


def test_rotation_rewrites_the_hash_and_bumps_token_version() -> None:
    """Fixed (#194): the password changes AND every prior JWT is revoked."""
    mgr = _Mgr()
    assert _rotate(mgr) == {"updated": True}
    assert mgr.verified == [(USERNAME, OLD_PASSWORD)]
    assert len(mgr._svc.executes) == 1
    sql, params = mgr._svc.executes[0]
    assert "hashed_password" in sql and "api_users" in sql
    assert params[1] == USERNAME
    assert mgr.version_bumps == [USERNAME]


def test_increment_method_exists_and_bumps_when_called_directly() -> None:
    """Control (#194): revocation is available — change_password just skips it."""
    mgr = _Mgr()
    assert mgr.increment_token_version(USERNAME) == 1
    assert mgr.increment_token_version(USERNAME) == 2
    assert mgr.version_bumps == [USERNAME, USERNAME]
