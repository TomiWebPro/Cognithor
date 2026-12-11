"""Live run-event lane: schema, ordering, replay, redaction (issue #355).

The frontend cannot observe an agent mid-run without a live lane. The backend
half is: a versioned event schema with monotonic seq ids, runner emission
hooks (run/turn/inference/tool/error markers — never fabricated thinking),
a bounded per-run log with secret redaction, and an authenticated SSE replay
endpoint. No network, no provider: a scripted fake endpoint drives the run.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agents_service import AgentManager
from api_service.auth import create_access_token
from api_service.database import ApiConfigManager
from api_service.routers import agents_router
from api_service.run_events import (
    EVENT_TYPES,
    EVENT_SCHEMA_VERSION,
    RunEventLog,
    redact_event_data,
)
from app_check import make_services, stop_services
from core.agent.runner import AgentRunner
from endpoint.providers import UsageInfo
from log_service import DbLogHandler


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def test_event_schema_is_versioned_and_known() -> None:
    assert EVENT_SCHEMA_VERSION == 1
    for required in ("run_started", "turn_started", "inference_started",
                     "inference_finished", "tool_finished", "turn_ended",
                     "run_ended", "cancelled", "error"):
        assert required in EVENT_TYPES


def test_redaction_masks_secrets_and_bounds_strings() -> None:
    data = redact_event_data({
        "provider": "openai",
        "api_key": "sk-live-secret",
        "nested": {"password": "hunter2", "model": "m"},
        "huge": "x" * 5000,
    })
    assert data["provider"] == "openai"
    assert data["api_key"] == "[redacted]"
    assert data["nested"]["password"] == "[redacted]"
    assert data["nested"]["model"] == "m"
    assert len(data["huge"]) < 5000 and "chars" in data["huge"]



def test_redaction_recurses_through_lists_and_produces_json_safe_values() -> None:
    data = redact_event_data({
        "items": [{"api_key": "secret", "nested": [{"password": "hidden"}]}],
        "other": object(),
        "nonfinite": float("nan"),
    })
    assert data["items"][0]["api_key"] == "[redacted]"
    assert data["items"][0]["nested"][0]["password"] == "[redacted]"
    assert data["other"] == "[unsupported value redacted]"
    json.dumps(data, allow_nan=False)

def test_log_orders_replays_and_bounds() -> None:
    log = RunEventLog(max_events_per_run=3)
    for i in range(5):
        log.append("run-1", "agent-1", "turn_started", {"turn": i + 1})
    events = log.read("run-1", "agent-1")
    # Bounded to the last 3, seq still monotonic across eviction.
    assert [e["data"]["turn"] for e in events] == [3, 4, 5]
    seqs = [e["seq"] for e in events]
    assert seqs == sorted(seqs)
    assert all(e["v"] == 1 for e in events)
    # Replay after a seq, cross-agent isolation, unknown-run empty.
    assert [e["data"]["turn"] for e in log.read("run-1", "agent-1", after_seq=seqs[0])] == [4, 5]
    assert [e["seq"] for e in log.read("run-1", "agent-1", after_seq=seqs[0], limit=1)] == [seqs[1]]
    assert log.read("run-1", "other-agent") == []
    assert log.read("missing-run", "agent-1") == []
    with pytest.raises(ValueError):
        log.append("run-1", "agent-1", "thinking_delta", {})


@pytest.mark.parametrize("operation", ["append", "read"])
def test_log_returns_independent_event_snapshots(operation: str) -> None:
    log = RunEventLog()
    original = {"steps": [{"label": "initial"}]}
    appended = log.append("run-1", "agent-1", "turn_started", original)
    original["steps"][0]["label"] = "changed by producer"

    snapshot = appended if operation == "append" else log.read("run-1", "agent-1")[0]
    snapshot["data"]["steps"][0]["label"] = "changed by consumer"
    snapshot["data"]["steps"].append({"label": "added by consumer"})

    assert log.read("run-1", "agent-1")[0]["data"] == {"steps": [{"label": "initial"}]}


class _FakeEndpoint:
    def __init__(self):
        self.tracker = self
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        if self.calls == 1:
            text = '{"command": "context"}'
        else:
            text = 'all done'
        return text, UsageInfo(
            input_tokens=5, output_tokens=3, cost=0.0, model="fake")

    def record_run(self, **kwargs):
        pass


def _runner(services: dict, sink) -> AgentRunner:
    runner = AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=_FakeEndpoint(),
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )
    runner.event_sink = sink
    return runner


def test_runner_emits_ordered_live_lane() -> None:
    """A one-turn run emits run/turn/inference/tool/run markers in seq order."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            seen: list[dict] = []
            log = RunEventLog()

            def sink(run_id, event_type, data):
                seen.append(log.append(run_id, aid, event_type, data))

            runner = _runner(services, sink)
            summary = runner.run_loop(aid, max_turns=2, run_id="run-live-1")

            types = [e["type"] for e in seen]
            assert types[0] == "run_started"
            assert types[-1] == "run_ended"
            assert "inference_started" in types
            assert "inference_finished" in types
            assert "turn_started" in types and "turn_ended" in types
            assert [e["seq"] for e in seen] == sorted(e["seq"] for e in seen)
            # Replay from the log matches emission order.
            replayed = log.read("run-live-1", aid)
            assert [e["type"] for e in replayed] == types
            assert summary["status"] == "completed"
        finally:
            stop_services(services)


def test_runner_silent_without_sink() -> None:
    """No sink/run id: zero emission, unchanged run result."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            runner = _runner(services, None)
            summary = runner.run_loop(aid, max_turns=2)
            assert summary["status"] == "completed"
        finally:
            stop_services(services)


def _api_env(tmp_path):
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
    client = TestClient(app)
    assert config_mgr.create_user("stream-user", "Streampass1") is True
    token = create_access_token(
        {"sub": "stream-user"},
        config_mgr,
        token_version=config_mgr.get_token_version("stream-user"),
    )
    client.headers["Authorization"] = f"Bearer {token}"
    agent = agent_mgr.create_agent(name="stream-agent", owner="stream-user")
    return client, app, agent.agent_id


def test_events_endpoint_replays_as_sse_with_ownership(tmp_path) -> None:
    from api_service.agent_runs import AgentRunRegistry
    from api_service.run_events import RunEventLog

    client, app, agent_id = _api_env(tmp_path)
    registry = AgentRunRegistry()
    app.state.agent_run_registry = registry
    log = RunEventLog()
    app.state.agent_run_event_log = log
    run = registry.create(agent_id=agent_id, goal="observe me")
    log.append(run.run_id, agent_id, "run_started", {"max_turns": 2})
    log.append(run.run_id, agent_id, "inference_started",
               {"provider": "fake", "model": "m"})
    log.append(run.run_id, agent_id, "run_ended", {"status": "completed"})

    resp = client.get(f"/agents/{agent_id}/runs/{run.run_id}/events")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert "event: run_started" in resp.text
    assert "event: run_ended" in resp.text
    seqs = [int(line.split("id: ", 1)[1])
            for line in resp.text.splitlines() if line.startswith("id: ")]
    assert seqs == sorted(seqs) and len(seqs) == 3

    replay = client.get(
        f"/agents/{agent_id}/runs/{run.run_id}/events?after_seq={seqs[0]}")
    assert replay.status_code == 200
    assert f"id: {seqs[0]}\n" not in replay.text
    assert "event: run_ended" in replay.text

    # Cross-agent read is a 404, not a leak.
    other = client.post("/agents", json={"name": "other"}).json()["agent_id"]
    assert client.get(f"/agents/{other}/runs/{run.run_id}/events").status_code == 404


def test_events_endpoint_requires_auth(tmp_path) -> None:
    client, _app, agent_id = _api_env(tmp_path)
    client.headers.pop("Authorization", None)
    assert client.get(
        f"/agents/{agent_id}/runs/some-run/events").status_code in (401, 403)


def test_login_refresh_and_background_run_through_encryption_middleware(tmp_path, monkeypatch):
    from base64 import b64decode
    from types import SimpleNamespace

    from api_service.encryption import decrypt_payload, encrypt_payload, request_aad
    from api_service.middleware import EncryptionMiddleware
    from api_service.routers import auth_router, security_router

    monkeypatch.delenv("COGNITHOR_TRANSPORT_KEY", raising=False)
    client, app, aid = _api_env(tmp_path)
    app.include_router(auth_router.router)
    app.include_router(security_router.router)
    app.add_middleware(EncryptionMiddleware)

    def fake_worker(runner, agent_id, options, should_cancel, run_id, event_log):
        event_log.append(run_id, agent_id, "run_started")
        event_log.append(run_id, agent_id, "run_ended", {"status": "completed"})
        return {"status": "completed"}

    monkeypatch.setattr(agents_router, "build_agent_runner", lambda _: SimpleNamespace())
    monkeypatch.setattr(agents_router, "_run_goal_in_worker", fake_worker)
    credentials = {"username": "stream-user", "password": "Streampass1"}
    login = client.post("/token", json=credentials)
    assert login.status_code == 200 and login.headers["cache-control"] == "no-store"

    def install_session(response):
        session = response.json()
        client.headers["Authorization"] = "Bearer " + session["access_token"]
        return b64decode(session["transport_key"], validate=True)

    key = install_session(login)
    path = "/settings/token/refresh"
    aad = request_aad("POST", path)
    response = client.post(path, json=encrypt_payload(json.dumps({"password": credentials["password"]}), key, aad))
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    refreshed = json.loads(decrypt_payload(response.json(), key, aad))
    client.headers["Authorization"] = "Bearer " + refreshed["access_token"]
    key = b64decode(refreshed["transport_key"], validate=True)

    path = f"/agents/{aid}/runs"
    aad = request_aad("POST", path)
    response = client.post(path, params={"background": "true"},
                           json=encrypt_payload('{"goal":"observe me"}', key, aad))
    assert response.status_code == 202
    run = json.loads(decrypt_payload(response.json(), key, aad))
    assert run["status"] == "running"
    discovery = client.get(path)
    assert json.loads(decrypt_payload(discovery.json(), key, request_aad("GET", path)))["run"]["run_id"] == run["run_id"]

    events_path = f"{path}/{run['run_id']}/events"
    replay = client.get(events_path, params={"follow": "true", "limit": 1})
    assert replay.headers["content-type"].startswith("text/event-stream")
    events = [
        json.loads(decrypt_payload(json.loads(line[6:]), key, request_aad("GET", events_path)))
        for line in replay.text.splitlines() if line.startswith("data: ")
    ]
    assert [event["type"] for event in events] == ["run_started", "run_ended"]
    assert events[0]["seq"] < events[1]["seq"]
