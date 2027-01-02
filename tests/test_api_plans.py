"""The routes that set up a subscription: only for the administrator, no secrets."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api_service.auth import get_current_user, require_admin
from api_service.routers import providers_router
from endpoint import EndpointManager
from endpoint.database import Tracker
from log_service import LogService
from log_service.database import LogDatabase


@pytest.fixture
def api(tmp_path):
    log = LogService(database=LogDatabase(db_path=tmp_path / "log.db", use_encryption=False))
    tracker = Tracker(db_path=tmp_path / "db.db", use_encryption=False, log_service=log)
    app = FastAPI()
    app.include_router(providers_router.router)
    app.state.endpoint_mgr = EndpointManager(tracker=tracker, log_service=log)
    app.dependency_overrides[get_current_user] = lambda: "admin"
    app.dependency_overrides[require_admin] = lambda: "admin"
    yield TestClient(app), app.state.endpoint_mgr
    app.state.endpoint_mgr.close()


def test_every_plan_route_is_for_the_administrator():
    routes = [r for r in providers_router.router.routes if r.path.startswith("/plans")]
    assert len(routes) == 3
    for route in routes:
        assert require_admin in [d.dependency for d in route.dependencies], route.path


def test_chatgpt_signs_in_on_openais_page(api):
    client, _ = api
    page = client.post("/plans/chatgpt/sign-in", json={}).json()
    assert page["url"].startswith("https://auth.openai.com/api/accounts/authorize?")
    now = client.get("/plans").json()["chatgpt"]
    assert now["waiting"] and not now["signed_in"] and now["provider"] is None
    out = client.post("/plans/chatgpt/sign-out")
    assert out.json() == {"signed_in": False, "ended_at_openai": True}
    assert not client.get("/plans").json()["chatgpt"]["waiting"]
