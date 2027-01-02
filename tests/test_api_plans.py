"""The routes that set up a subscription: only for the administrator, no secrets."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api_service.auth import get_current_user, require_admin
from api_service.routers import providers_router
from endpoint import EndpointManager, claude_code
from endpoint.database import Tracker
from log_service import LogService
from log_service.database import LogDatabase


@pytest.fixture
def api(tmp_path, monkeypatch):
    log = LogService(database=LogDatabase(db_path=tmp_path / "log.db", use_encryption=False))
    tracker = Tracker(db_path=tmp_path / "db.db", use_encryption=False, log_service=log)
    app = FastAPI()
    app.include_router(providers_router.router)
    app.state.endpoint_mgr = EndpointManager(tracker=tracker, log_service=log)
    app.dependency_overrides[get_current_user] = lambda: "admin"
    app.dependency_overrides[require_admin] = lambda: "admin"
    state = {"installed": True, "signed_in": False, "on_plan": False, "account": None, "guide_url": "x"}
    monkeypatch.setattr(claude_code, "status", lambda: dict(state))
    yield TestClient(app), app.state.endpoint_mgr, state
    app.state.endpoint_mgr.close()


def test_every_plan_route_is_for_the_administrator():
    routes = [r for r in providers_router.router.routes if r.path.startswith("/plans")]
    assert len(routes) == 4
    for route in routes:
        assert require_admin in [d.dependency for d in route.dependencies], route.path


def test_chatgpt_signs_in_on_openais_page(api):
    client, manager, _ = api
    opened = []
    manager.chatgpt.open_page = lambda url: not opened.append(url)
    page = client.post("/plans/chatgpt/sign-in", json={}).json()
    assert page["url"].startswith("https://auth.openai.com/api/accounts/authorize?")
    assert page["opened"] and opened == [page["url"]]
    now = client.get("/plans").json()["chatgpt"]
    assert now["waiting"] and not now["signed_in"] and now["provider"] is None
    out = client.post("/plans/chatgpt/sign-out")
    assert out.json() == {"signed_in": False, "ended_at_openai": True}
    assert not client.get("/plans").json()["chatgpt"]["waiting"]


def test_claude_code_connects_only_when_it_can_answer(api):
    client, manager, state = api
    refused = client.post("/plans/claude-code/connect")
    assert refused.status_code == 400 and "claude auth login" in refused.json()["detail"]
    state["signed_in"] = state["on_plan"] = True
    assert client.post("/plans/claude-code/connect").json()["name"] == "claude-code"
    assert client.get("/plans").json()["claude_code"]["provider"] == "claude-code"

    offer = client.get("/providers/claude-code/catalog").json()
    assert offer["source"] == "plan" and all(m["added"] and m["usable"] for m in offer["models"])
    assert [m["tier"] for m in offer["models"]] == ["flagship", "second", "flash", "flagship"]
    client.post("/providers/claude-code/models", json={"remove": ["fable"]})
    added = client.post("/providers/claude-code/models", json={"add": ["fable"]})
    assert added.json()["added"] == ["fable"]
    refused = client.post("/providers/claude-code/sync", json={})
    assert refused.status_code >= 400 and "subscription" in refused.text
