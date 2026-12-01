"""Only the operator can switch at-rest encryption via PUT /settings/security (#322, FIXED).

``PUT /settings/security`` now binds the caller through ``require_admin``
instead of discarding the identity into ``_`` — a low-privilege or
self-created JWT gets 403 before any toggle runs. The downgrade branch itself
is unchanged (both DBs toggle, config persists), and the benign TTL key still
never touches encryption.

Regression tests: structural signature checks plus real route calls with
recording stand-ins (no DB, no network). The throttle global is reset between
toggle tests so each observes one isolated toggle.
"""

from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace

from fastapi.params import Depends as DependsParam

from api_service.auth import get_current_user, require_admin
from api_service.database import ApiConfigManager
from api_service.routers import security_router
from api_service.routers.security_router import update_security_settings

ATTACKER = "self-created-low-privilege-user"
ADMIN = "admin-operator"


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


def _reset_throttle() -> None:
    security_router._last_toggle_at = 0.0


def test_security_put_route_requires_admin() -> None:
    """Fixed (#322): the route binds an admin identity, not a discarded `_`."""
    params = inspect.signature(update_security_settings).parameters
    assert "_" not in params
    assert "admin" in params
    assert isinstance(params["admin"].default, DependsParam)
    assert params["admin"].default.dependency is require_admin


def test_admin_signal_is_enforced_on_the_downgrade_route() -> None:
    """Fixed (#322): the #339 admin gate covers this global security control."""
    import api_service.auth as auth

    assert hasattr(auth, "require_admin")
    ddl = inspect.getsource(ApiConfigManager._init_tables)
    assert "CREATE TABLE IF NOT EXISTS api_users" in ddl
    assert "is_admin" in ddl
    params = inspect.signature(update_security_settings).parameters
    assert isinstance(params["admin"].default, DependsParam)
    assert params["admin"].default.dependency is require_admin


def test_admin_downgrade_still_toggles_both_dbs() -> None:
    """Fixed (#322): the operator flow still works — both DBs toggle off."""
    _reset_throttle()
    req = _Req()
    cfg = _Cfg()
    payload = {"database_encryption_enabled": "false"}

    out = asyncio.run(
        update_security_settings(payload, req, config_mgr=cfg, admin=ADMIN)
    )

    assert out == {"updated": True}
    assert cfg.toggled == [False]
    assert req.app.state.endpoint_mgr.log.db.toggled == [False]
    assert ("database_encryption_enabled", "false") in cfg.set_calls
    assert req.app.state.encryption_in_progress is False


def test_control_benign_ttl_key_does_not_touch_encryption() -> None:
    """Control (#322): the route only toggles when the flag is present."""
    req = _Req()
    cfg = _Cfg()
    asyncio.run(
        update_security_settings(
            {"access_token_expire_minutes": "0.5"},
            req,
            config_mgr=cfg,
            admin=ADMIN,
        )
    )
    assert cfg.toggled == []
    assert req.app.state.endpoint_mgr.log.db.toggled == []
