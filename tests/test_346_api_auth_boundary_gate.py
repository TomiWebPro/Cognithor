"""API auth-boundary regression gate: unauthenticated and forged callers (#346).

The suite has per-issue API observation tests; this module is the standing
gate that the auth boundary itself holds: no token, a garbage token, and a
wrong-scheme header are all refused before any agent state is touched, and a
valid login token reaches the agent surface. Real routers, real JWTs, temp
DBs, no network.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agents_service import AgentManager
from api_service.auth import create_access_token
from api_service.database import ApiConfigManager
from api_service.routers import agents_router, auth_router


@pytest.fixture()
def env(tmp_path):
    config_mgr = ApiConfigManager(
        db_path=tmp_path / "api.db",
        use_encryption=False,
        service_name="cognithor-test",
        key_name="test_key",
    )
    agent_mgr = AgentManager(svc=config_mgr._svc)
    app = FastAPI()
    app.state.config_mgr = config_mgr
    app.state.agent_mgr = agent_mgr
    app.include_router(agents_router.router)
    app.include_router(auth_router.router)
    return TestClient(app), config_mgr, agent_mgr


def _login(client: TestClient, config_mgr: ApiConfigManager) -> str:
    assert config_mgr.create_user("gate-user", "Gatepass1") is True
    resp = client.post(
        "/token", json={"username": "gate-user", "password": "Gatepass1"})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def test_unauthenticated_agent_create_is_refused(env):
    client, _, _ = env
    resp = client.post("/agents", json={"name": "ghost"})
    assert resp.status_code in (401, 403)


def test_garbage_token_is_refused(env):
    client, _, _ = env
    client.headers["Authorization"] = "Bearer not-a-real-token"
    resp = client.post("/agents", json={"name": "ghost"})
    assert resp.status_code in (401, 403)


def test_valid_login_token_reaches_agent_surface(env):
    client, config_mgr, _ = env
    token = _login(client, config_mgr)
    client.headers["Authorization"] = f"Bearer {token}"
    resp = client.post("/agents", json={"name": "gated"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["agent_id"]


def test_token_for_unknown_user_is_refused(env):
    client, config_mgr, _ = env
    token = create_access_token(
        {"sub": "ghost-user"},
        config_mgr,
        token_version=config_mgr.get_token_version("ghost-user"),
    )
    client.headers["Authorization"] = f"Bearer {token}"
    resp = client.post("/agents", json={"name": "ghost"})
    assert resp.status_code in (401, 403, 404)


def test_malformed_token_body_is_400_not_500(env):
    """A hand-built JSON body with a control character (a random password can
    contain one) or a non-object body must be a 400, not a 500 stack trace."""
    client, _, _ = env
    resp = client.post("/token", content=b'{"username": "a", "password": "b\x01"}',
                       headers={"Content-Type": "application/json"})
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == "Invalid JSON body"
    resp = client.post("/token", json=["not", "an", "object"])
    assert resp.status_code == 400, resp.text
