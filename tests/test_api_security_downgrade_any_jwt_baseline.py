"""Any JWT holder can permanently switch off at-rest encryption (#322).

``PUT /settings/security`` is gated only by ``_: str = Depends(get_current_user)``
(``api_service/routers/security_router.py:35-41``) — the caller identity is
discarded, with no role/privilege check. The downgrade branch (``:55-71``) calls
``config_mgr.toggle_encryption(False)`` and
``endpoint_mgr.log.db.toggle_encryption(False)`` with no key, no current
password and no ``confirm`` flag, then persists the ``false`` config. There is
no privilege signal anywhere in ``api_service/``: ``api_users`` has only
username / hashed_password / created_at / token_version, and ``auth.py``
exports only ``get_current_user``. A single request from any token holder
therefore declassifies both service DBs irreversibly (issue text).

Observation smokes, no DB or network: (1) structural — inspect the real route
signature, the auth module and the real ``api_users`` DDL; (2) functional — call
the real route function with recording stand-ins and an attacker identity,
sending only ``{"database_encryption_enabled": "false"}``, and watch both DBs
get ``toggle_encryption(False)`` and the config flip with no confirmation. Pinned
as a KNOWN BASELINE so adding an admin gate flips these facts; a control proves
the route still handles its benign TTL key normally.
"""

from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace

from fastapi.params import Depends as DependsParam

from api_service.auth import get_current_user
from api_service.database import ApiConfigManager
from api_service.routers.security_router import update_security_settings

ATTACKER = "self-created-low-privilege-user"


class _Db:
    def __init__(self) -> None:
        self.toggled: list[bool] = []

    def toggle_encryption(self, enable: bool) -> None:
        self.toggled.append(enable)


class _EndpointMgr:
    def __init__(self) -> None:
        self.log = SimpleNamespace(db=_Db())


class _Req:
    def __init__(self) -> None:
        self.app = SimpleNamespace(
            state=SimpleNamespace(
                encryption_in_progress=False,
                endpoint_mgr=_EndpointMgr(),
            )
        )


class _Cfg:
    def __init__(self) -> None:
        self.toggled: list[bool] = []
        self.set_calls: list[tuple[str, str]] = []

    def toggle_encryption(self, enable: bool) -> None:
        self.toggled.append(enable)

    def set_config(self, key: str, value: str) -> None:
        self.set_calls.append((key, value))


def test_security_put_route_discards_the_jwt_identity() -> None:
    """KNOWN BASELINE (#322): the downgrade route binds the user to `_`."""
    params = inspect.signature(update_security_settings).parameters
    assert "_" in params
    assert isinstance(params["_"].default, DependsParam)
    assert params["_"].default.dependency is get_current_user
    assert "current_user" not in params
    assert "require_admin" not in params


def test_admin_signal_exists_but_the_downgrade_route_ignores_it() -> None:
    """KNOWN BASELINE (#322): #339 added an admin concept, yet this route has
    no role gate — it still binds the caller identity to ``_``.
    """
    import api_service.auth as auth

    assert hasattr(auth, "require_admin")
    ddl = inspect.getsource(ApiConfigManager._init_tables)
    assert "CREATE TABLE IF NOT EXISTS api_users" in ddl
    assert "is_admin" in ddl
    params = inspect.signature(update_security_settings).parameters
    assert isinstance(params["_"].default, DependsParam)
    assert params["_"].default.dependency is get_current_user
    assert "require_admin" not in params


def test_any_jwt_sends_a_confirmation_free_downgrade() -> None:
    """KNOWN BASELINE (#322): one key toggles both DBs off, no second factor."""
    req = _Req()
    cfg = _Cfg()
    payload = {"database_encryption_enabled": "false"}  # no key/confirm

    out = asyncio.run(
        update_security_settings(payload, req, config_mgr=cfg, _=ATTACKER)
    )

    assert out == {"updated": True}
    assert cfg.toggled == [False]
    assert req.app.state.endpoint_mgr.log.db.toggled == [False]
    assert ("database_encryption_enabled", "false") in cfg.set_calls
    assert req.app.state.encryption_in_progress is False


def test_control_benign_ttl_key_does_not_touch_encryption() -> None:
    """Control (#322): the route only downgrades when the flag is present."""
    req = _Req()
    cfg = _Cfg()
    asyncio.run(
        update_security_settings(
            {"access_token_expire_minutes": "0.5"},
            req,
            config_mgr=cfg,
            _=ATTACKER,
        )
    )
    assert cfg.toggled == []
    assert req.app.state.endpoint_mgr.log.db.toggled == []
