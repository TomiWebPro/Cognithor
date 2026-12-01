"""Baseline flipped: provider mutations are admin-only (#339).

This file used to pin the known-baseline bug where ``PUT /providers/{name}``
was gated only by ``get_current_user`` and a low-privilege JWT could repoint a
provider while its stored API key was silently preserved.  The #339 fix put
create/update/delete/test behind ``require_admin`` (the seeded ``admin``
account is the single administrator).  The end-to-end regression lives in
``tests/test_api_provider_update_admin_only_fix.py``.

The last test still pins the credential-replay wiring in ``endpoint/``: it is
*why* the authorization gate matters, and remains true as defense in depth.
"""

from __future__ import annotations

import asyncio
import inspect

import pytest
from fastapi import HTTPException
from fastapi.params import Depends as DependsParam
from pathlib import Path

from api_service.auth import get_current_user, require_admin
from api_service.routers import providers_router
from app_check import ROOT
from endpoint.providers import HttpProvider


class _Config:
    def __init__(self, admin: bool) -> None:
        self._admin = admin

    def is_admin(self, username: str) -> bool:
        return self._admin


def test_mutating_provider_routes_require_admin() -> None:
    """Fixed (#339): every mutating provider route runs ``require_admin``."""
    mutating = {
        ("POST", "/providers"),
        ("PUT", "/providers/{name}"),
        ("DELETE", "/providers/{name}"),
        ("POST", "/providers/{name}/test"),
        ("POST", "/providers/{name}/test-model/{model}"),
    }
    seen = set()
    for route in providers_router.router.routes:
        key = (sorted(route.methods)[0], route.path)
        if key not in mutating:
            continue
        seen.add(key)
        deps = [d.dependency for d in route.dependencies]
        assert require_admin in deps, f"{key} is not admin-gated"
        # Authentication is still required as well (defence in depth).
        params = inspect.signature(route.endpoint).parameters
        assert isinstance(params["_"].default, DependsParam)
        assert params["_"].default.dependency is get_current_user
    assert seen == mutating


def test_require_admin_rejects_low_privilege_and_allows_the_operator() -> None:
    """Fixed (#339): ordinary accounts get 403 before any state is touched."""
    with pytest.raises(HTTPException) as exc:
        asyncio.run(require_admin(current_user="low-privilege-user", config_mgr=_Config(admin=False)))
    assert exc.value.status_code == 403
    assert asyncio.run(require_admin(current_user="admin", config_mgr=_Config(admin=True))) == "admin"


def test_preserved_key_is_attached_to_the_new_origin_structural_pin() -> None:
    """Defense-in-depth pin: HttpProvider pairs record.api_key with record.base_url,
    so a repointed record would replay the preserved secret to the new host.
    """
    src = Path(ROOT).joinpath("endpoint", "providers.py").read_text(encoding="utf-8")
    assert 'headers["Authorization"] = f"Bearer {self.record.api_key}"' in src
    assert "client = self._get_client()" in src
    build_src = inspect.getsource(HttpProvider._build_client)
    assert "httpx.Client(base_url=self.record.base_url" in build_src
    target_src = inspect.getsource(HttpProvider._request_target)
    assert "self.record.base_url" in target_src

    manager_src = Path(ROOT).joinpath("endpoint", "manager.py").read_text(encoding="utf-8")
    # Issue #300: the cached instance shares the manager's (encryption-aware)
    # logger so a first chat turn cannot open a plaintext logger on the path.
    assert "HttpProvider(record, log_service=self.log)" in manager_src
