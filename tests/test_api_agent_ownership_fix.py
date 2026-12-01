"""Regression: per-agent API routes enforce JWT -> agent ownership (#214).

Before the fix every per-agent route depended on ``get_current_user`` but
bound it to ``_``, so any JWT holder (including a second account created via
``POST /settings/users``) could read another agent's rebuilt prompt and inject
notes/diary/alarms.  ``AgentRecord`` had no owner column to check against.

The fix adds ``agents.owner`` (set from the JWT ``sub`` on create) and
``require_agent_owner`` in ``api_service/auth.py``.  The single admin/operator
keeps access to every agent (including legacy rows with no owner), so the
existing frontend flow is unchanged; other users get the same 404 as an
unknown agent.

Observation smokes, no network: a real FastAPI app with the real routers,
real ``ApiConfigManager``/``AgentManager``/``NotesManager`` on an isolated
temp DB, and real JWTs.  We READ the HTTP status/body each caller gets.
"""

from __future__ import annotations

import dataclasses
import inspect

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agents_service import AgentManager
from agents_service.models import AgentRecord
from api_service.auth import create_access_token, require_agent_scope
from api_service.database import ApiConfigManager
from api_service.routers import (
    agents_router,
    alarms_router,
    apps_router,
    diary_router,
    notes_router,
)
from core import NotesManager

ADMIN = "admin"
OTHER = "other-user"
VICTIM_CONTEXT = "SECRET VICTIM PROMPT: open tabs, notes, diary, past actions"


def _set_auth(client: TestClient, config_mgr: ApiConfigManager, username: str) -> None:
    token = create_access_token(
        {"sub": username},
        config_mgr,
        token_version=config_mgr.get_token_version(username),
    )
    client.headers["Authorization"] = f"Bearer {token}"


@pytest.fixture()
def env(tmp_path):
    config_mgr = ApiConfigManager(
        db_path=tmp_path / "api.db",
        use_encryption=False,
        service_name="cognithor-test",
        key_name="test_key",
    )
    assert config_mgr.create_user(OTHER, "Otherpass1") is True

    agent_mgr = AgentManager(svc=config_mgr._svc)
    notes_manager = NotesManager(svc=config_mgr._svc)

    app = FastAPI()
    app.state.config_mgr = config_mgr
    app.state.agent_mgr = agent_mgr
    app.state.notes_manager = notes_manager
    for module in (agents_router, notes_router, diary_router, alarms_router, apps_router):
        app.include_router(module.router)

    return TestClient(app), config_mgr, agent_mgr, notes_manager


def test_admin_and_ordinary_account_are_distinguished(env):
    _, config_mgr, _, _ = env
    assert config_mgr.is_admin(ADMIN) is True
    assert config_mgr.is_admin(OTHER) is False


def test_foreign_agent_is_404_and_victim_context_is_not_leaked(env):
    client, config_mgr, agent_mgr, _ = env

    _set_auth(client, config_mgr, ADMIN)
    victim = client.post("/agents", json={"name": "victim"}).json()
    victim_id = victim["agent_id"]
    assert victim["owner"] == ADMIN
    agent_mgr.save_agent_context(victim_id, VICTIM_CONTEXT)

    _set_auth(client, config_mgr, OTHER)
    assert client.get(f"/agents/{victim_id}").status_code == 404
    assert client.get(f"/agents/{victim_id}/context").status_code == 404
    assert client.get(f"/agents/{victim_id}/runtime").status_code == 404
    assert client.put(f"/agents/{victim_id}", json={"name": "pwned"}).status_code == 404
    assert client.delete(f"/agents/{victim_id}").status_code == 404

    # Admin (the single operator) still observes the victim agent unchanged.
    _set_auth(client, config_mgr, ADMIN)
    body = client.get(f"/agents/{victim_id}")
    assert body.status_code == 200
    assert body.json()["last_context"] == VICTIM_CONTEXT
    assert body.json()["name"] == "victim"


def test_foreign_notes_are_404_and_cannot_be_poisoned(env):
    client, config_mgr, agent_mgr, notes_manager = env

    _set_auth(client, config_mgr, ADMIN)
    victim_id = client.post("/agents", json={"name": "victim"}).json()["agent_id"]
    seed_note = client.post(
        f"/agents/{victim_id}/notes",
        json={"title": "private", "content": "operator note"},
    )
    assert seed_note.status_code == 200

    _set_auth(client, config_mgr, OTHER)
    assert client.get(f"/agents/{victim_id}/notes").status_code == 404
    injected = client.post(
        f"/agents/{victim_id}/notes",
        json={"title": "injected", "content": "read this next turn"},
    )
    assert injected.status_code == 404
    # Bare-id routes name the owning agent; a foreign owner is still 404.
    note_id = seed_note.json()["note_id"]
    assert client.get(f"/notes/{note_id}", params={"agent_id": victim_id}).status_code == 404
    assert (
        client.put(
            f"/notes/{note_id}",
            params={"agent_id": victim_id},
            json={"content": "rewritten"},
        ).status_code
        == 404
    )
    assert client.delete(f"/notes/{note_id}", params={"agent_id": victim_id}).status_code == 404

    # Nothing was written: the victim still has exactly the operator's note.
    _set_auth(client, config_mgr, ADMIN)
    notes = client.get(f"/agents/{victim_id}/notes").json()["notes"]
    assert [n["content"] for n in notes] == ["operator note"]
    assert notes_manager.list_notes(victim_id)[0]["content"] == "operator note"


def test_other_user_agent_is_listed_and_usable_only_by_its_owner(env):
    client, config_mgr, _, _ = env

    _set_auth(client, config_mgr, ADMIN)
    victim_id = client.post("/agents", json={"name": "victim"}).json()["agent_id"]

    _set_auth(client, config_mgr, OTHER)
    own = client.post("/agents", json={"name": "own"}).json()
    assert own["owner"] == OTHER
    own_id = own["agent_id"]

    listed = client.get("/agents").json()
    assert {a["agent_id"] for a in listed} == {own_id}
    runtime = client.get("/agents/runtime").json()
    assert [a["agent"]["agent_id"] for a in runtime] == [own_id]

    assert client.get(f"/agents/{own_id}").status_code == 200
    assert client.post(
        f"/agents/{own_id}/notes", json={"title": "mine", "content": "hello"}
    ).status_code == 200
    assert client.get(f"/agents/{own_id}/notes").json()["notes"][0]["content"] == "hello"

    # Admin still sees every agent (single-operator flow).
    _set_auth(client, config_mgr, ADMIN)
    assert {a["agent_id"] for a in client.get("/agents").json()} == {victim_id, own_id}
    assert client.get(f"/agents/{victim_id}").status_code == 200


def test_legacy_agent_without_owner_stays_usable_by_admin_only(env):
    client, config_mgr, agent_mgr, _ = env
    legacy = agent_mgr.create_agent(name="legacy-agent")
    assert legacy.owner is None

    _set_auth(client, config_mgr, ADMIN)
    assert client.get(f"/agents/{legacy.agent_id}").status_code == 200

    _set_auth(client, config_mgr, OTHER)
    assert client.get(f"/agents/{legacy.agent_id}").status_code == 404


def test_every_per_agent_route_runs_the_ownership_guard():
    """Completeness guard: no per-agent route bypasses ``require_agent_scope``."""
    per_agent_routes = []
    for module in (agents_router, notes_router, diary_router, alarms_router, apps_router):
        for route in module.router.routes:
            path = getattr(route, "path", "")
            if "agents/{agent_id}" in path:
                per_agent_routes.append((path, route))
            elif path in ("/notes/{note_id}", "/alarms/{alarm_id}", "/tabs/{tab_id}/persist"):
                per_agent_routes.append((path, route))

    assert per_agent_routes, "expected per-agent routes to inspect"
    for path, route in per_agent_routes:
        deps = [d.dependency for d in route.dependencies]
        assert require_agent_scope in deps, f"{path} has no ownership guard"

    assert "owner" in {f.name for f in dataclasses.fields(AgentRecord)}
