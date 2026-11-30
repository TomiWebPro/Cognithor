"""Baseline flipped: per-agent API routes now bind the authenticated owner (#214).

This file used to pin the known-baseline bug where every per-agent route
depended on ``get_current_user`` but bound it to ``_`` and ``AgentRecord`` had
no owner field.  The #214 fix added ``agents.owner`` and
``require_agent_owner`` in ``api_service/auth.py`` and routed every per-agent
read/write through it.  The assertions below now pin the fixed contract; the
end-to-end regression lives in ``tests/test_api_agent_ownership_fix.py``.

Observation smokes, no DB or network: inspect the real route signatures and
drive ``require_agent_owner`` with a recording stub manager.
"""

from __future__ import annotations

import dataclasses
import inspect

import pytest
from fastapi import HTTPException
from fastapi.params import Depends as DependsParam

from agents_service.models import AgentRecord
from api_service.auth import get_current_user, require_agent_owner, require_agent_scope
from api_service.routers import (
    agents_router,
    alarms_router,
    apps_router,
    diary_router,
    notes_router,
)
from api_service.routers.security_router import refresh_token

ATTACKER = "attacker"
VICTIM = "victim"
VICTIM_CONTEXT = "SECRET VICTIM PROMPT: open tabs, notes, diary, past actions"


class _Record:
    def __init__(self, agent_id: str, last_context: str, owner: str | None) -> None:
        self.agent_id = agent_id
        self.name = "victim agent"
        self.owner = owner
        self.last_context = last_context
        self.status = "active"


class _AgentMgr:
    def __init__(self, record: _Record) -> None:
        self.record = record

    def get_agent(self, agent_id: str):
        return self.record


class _Config:
    def __init__(self, admin: bool = False) -> None:
        self._admin = admin

    def is_admin(self, username: str) -> bool:
        return self._admin


def test_per_agent_routers_install_the_ownership_guard() -> None:
    """Fixed (#214): every per-agent route runs ``require_agent_scope``."""
    for module in (agents_router, notes_router, diary_router, alarms_router, apps_router):
        for route in module.router.routes:
            path = getattr(route, "path", "")
            if "agents/{agent_id}" in path or path in (
                "/notes/{note_id}",
                "/alarms/{alarm_id}",
                "/tabs/{tab_id}/persist",
            ):
                deps = [d.dependency for d in route.dependencies]
                assert require_agent_scope in deps, f"{path} has no ownership guard"


def test_control_jwt_identity_is_used_on_a_sibling_route() -> None:
    """Control (#214): the identity is available — refresh_token uses it."""
    params = inspect.signature(refresh_token).parameters
    assert "current_user" in params
    assert isinstance(params["current_user"].default, DependsParam)
    assert params["current_user"].default.dependency is get_current_user


def test_agent_record_has_an_owner_field() -> None:
    """Fixed (#214): the schema can bind an agent to a user."""
    fields = {f.name for f in dataclasses.fields(AgentRecord)}
    assert "owner" in fields


def test_foreign_jwt_cannot_read_victim_context() -> None:
    """Fixed (#214): a non-owner gets the same 404 as an unknown agent."""
    mgr = _AgentMgr(_Record(VICTIM, VICTIM_CONTEXT, owner=VICTIM))
    with pytest.raises(HTTPException) as exc:
        require_agent_owner(mgr, VICTIM, ATTACKER, _Config(admin=False))
    assert exc.value.status_code == 404


def test_owner_and_admin_can_still_access_the_agent() -> None:
    """Control (#214): the owner and the single admin/operator are allowed."""
    mgr = _AgentMgr(_Record(VICTIM, VICTIM_CONTEXT, owner=VICTIM))
    assert require_agent_owner(mgr, VICTIM, VICTIM, _Config()).agent_id == VICTIM
    assert require_agent_owner(mgr, VICTIM, ATTACKER, _Config(admin=True)).agent_id == VICTIM
