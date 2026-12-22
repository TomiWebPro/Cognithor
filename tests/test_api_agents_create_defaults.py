"""Observation smoke: POST /agents without tuning knobs is usable by default.

The console wizard defaults to a 1M context window / 128 past actions
(``cli_service.interactive``); the REST API used to keep 4096 / 15, which
truncates legitimate work for any human or agent creating its first agent over
HTTP. These tests READ the created record back from a real FastAPI app with the
real router, ``ApiConfigManager``/``AgentManager`` on an isolated temp DB and a
real JWT - no network, no mocks of the code under test.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agents_service import AgentManager
from api_service.auth import create_access_token
from api_service.database import ApiConfigManager
from api_service.routers import agents_router

ADMIN = "admin"


@pytest.fixture()
def client(tmp_path):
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

    http = TestClient(app)
    token = create_access_token(
        {"sub": ADMIN},
        config_mgr,
        token_version=config_mgr.get_token_version(ADMIN),
    )
    http.headers["Authorization"] = f"Bearer {token}"
    return http


def test_create_agent_defaults_match_the_console(client):
    r = client.post("/agents", json={"name": "default-agent"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["context_window"] == 1_000_000
    assert body["max_past_actions"] == 128


def test_create_agent_explicit_values_still_win(client):
    r = client.post(
        "/agents",
        json={"name": "explicit", "context_window": 8192, "max_past_actions": 20},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["context_window"] == 8192
    assert body["max_past_actions"] == 20


def test_create_agent_rejects_a_tiny_past_cap(client):
    r = client.post("/agents", json={"name": "tiny", "max_past_actions": 2})
    assert r.status_code == 422
