from types import SimpleNamespace

import pytest

from api_service.agent_runs import AgentRunRegistry, RunCapacityError
from api_service.run_events import RunEventLog
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api_service.auth import get_current_user
from api_service.routers import apps_router, stats_router, time_router


class Config:
    def is_admin(self, user):
        return user == "admin"


class Agents:
    def get_agent(self, agent_id):
        return {"mine": SimpleNamespace(owner="user"),
                "theirs": SimpleNamespace(owner="other")}.get(agent_id)


class Tracker:
    def get_token_usage_by_period(self, periods, agent_id=None):
        return {"agent": agent_id}


def test_stats_are_owner_scoped_and_global_mutations_admin_only():
    app = FastAPI()
    app.state.config_mgr = Config()
    app.state.agent_mgr = Agents()
    app.state.endpoint_mgr = SimpleNamespace(tracker=Tracker())
    app.include_router(stats_router.router)
    app.include_router(time_router.router)
    app.include_router(apps_router.router)
    app.dependency_overrides[get_current_user] = lambda: "user"
    with TestClient(app) as client:
        assert client.get('/stats/tokens?agent_id=mine').status_code == 200
        assert client.get('/stats/tokens?agent_id=theirs').status_code == 404
        assert client.get('/stats/tokens').status_code == 403
        assert client.get('/stats/tokens/by-agent').status_code == 403
        assert client.get('/stats/timing/by-agent').status_code == 403
        assert client.put('/time/config', json={'ratio': 2}).status_code == 403
        assert client.post('/apps', json={}).status_code == 403
        assert client.put('/apps/foo', json={}).status_code == 403
        assert client.delete('/apps/foo').status_code == 403


def test_run_capacity_preserves_active_run_and_evicts_finished():
    registry = AgentRunRegistry(max_runs=2)
    active = registry.create("mine", "active")
    finished = registry.create("mine", "finished")
    with pytest.raises(RunCapacityError):
        registry.create("mine", "overflow")
    assert registry.request_cancel(active.run_id) is not None
    assert registry.is_cancelled(active.run_id)
    log = RunEventLog()
    log.append(finished.run_id, "mine", "run_started")
    registry.finish(finished.run_id, "completed")
    replacement = registry.create("mine", "replacement", on_evict=log.discard)
    assert log.latest_seq(finished.run_id) == 0
    assert registry.get(active.run_id) is not None
    assert registry.get(finished.run_id) is None
    assert registry.get(replacement.run_id) is not None
