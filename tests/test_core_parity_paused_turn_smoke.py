"""Smoke: a paused agent refuses the whole turn on both dispatch paths.

core/agent/runner.py and sim_agent_service/simulator.py share the ``is_paused``
gate (core/agent/command_input.py). A paused agent must get no time advance, no
command execution and no domain writes — rehearsing in the simulator must not
show a turn production would never perform. The simulator additionally resolves
status fresh from the agent manager, so a stale in-memory object cannot smuggle
a turn past the gate.

Observations are state we set — alarm/note/tab rows, outcome presence, and the
failed-run telemetry the real ``run()`` writes — never the wording of a message.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

FUTURE = "2099-01-01T00:00:00+00:00"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see siblings)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


class _CaptureEndpoint:
    """Minimal EndpointManager stand-in; records the failed-run telemetry."""

    def __init__(self, response: str):
        self.response = response
        self.tracker = self
        self.runs: list[dict] = []

    def chat(self, messages, **kwargs):
        return self.response, None

    def record_run(self, **kwargs):
        self.runs.append(kwargs)


def _runner(services: dict, endpoint: _CaptureEndpoint) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=endpoint,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _seed_world(services: dict, aid: str) -> None:
    """Domain state a refused turn must not disturb."""
    services["notes_manager"].create_note(aid, title="seed", content="body")
    services["alarm_svc"].set_alarm(aid, FUTURE, message="seed")
    install_app(services, aid, "list_directory")
    services["app_tab_mgr"].open_app(aid, "list_directory", is_persistent=False)


def _world_state(services: dict, aid: str) -> tuple:
    return (
        [len(a["message"]) for a in services["alarm_svc"].list_alarms(aid)],
        [n["title"] for n in services["notes_manager"].list_notes(aid)],
        sorted(r.app_id for r in services["app_tab_mgr"].list_open_apps(aid)),
    )


def test_paused_turn_leaves_same_domain_state_on_both_paths() -> None:
    """A set_alarm while paused writes nothing on either path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"paused-{path}").agent_id
                _seed_world(services, aid)
                before = _world_state(services, aid)
                services["agent_mgr"].update_agent(aid, status="paused")
                payload = {"command": "set_alarm", "time": FUTURE, "message": "refuse-me"}
                if path == "sim":
                    results = dispatch(services, aid, payload)
                    assert any(
                        isinstance(r, dict) and r.get("type") == "error" and "error" in r["data"]
                        for r in results
                    )
                else:
                    with pytest.raises(ValueError):
                        _runner(services, _CaptureEndpoint(json.dumps(payload))).run(aid)
                observed[path] = (before, _world_state(services, aid))
            assert observed["sim"] == observed["run"]
            assert observed["run"][0] == observed["run"][1]  # unchanged, not just equal
        finally:
            stop_services(services)


def test_paused_turn_stale_agent_object_is_refreshed() -> None:
    """Simulator re-reads status: a caller's stale active object cannot bypass."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            from sim_agent_service.simulator import _dispatch

            aid = services["agent_mgr"].create_agent(name="paused-stale").agent_id
            stale_active = services["agent_mgr"].get_agent(aid)
            assert getattr(stale_active, "status", "active") == "active"
            services["agent_mgr"].update_agent(aid, status="paused")
            results = _dispatch(
                json.dumps({"command": "set_alarm", "time": FUTURE}),
                services, aid, agent=stale_active,
            )
            assert any(
                isinstance(r, dict) and r.get("type") == "error" and "error" in r["data"]
                for r in results
            )
            assert services["alarm_svc"].list_alarms(aid) == []
        finally:
            stop_services(services)


def test_failed_paused_turn_records_bounded_telemetry() -> None:
    """run() re-raises but still records one failed row with closed timers."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(name="paused-telemetry").agent_id
            services["agent_mgr"].update_agent(aid, status="paused")
            endpoint = _CaptureEndpoint(json.dumps({"command": "set_alarm", "time": FUTURE}))
            with pytest.raises(ValueError):
                _runner(services, endpoint).run(aid)
            assert len(endpoint.runs) == 1
            row = endpoint.runs[-1]
            assert row["status"] == "failed"
            assert row["error"].startswith("ValueError:")
            assert "paused" in row["error"]
            assert row["llm_duration_ms"] == 0.0
            assert row["harness_duration_ms"] == 0.0
        finally:
            stop_services(services)


@pytest.mark.xfail(
    reason="known drift: paused simulator records user+assistant past actions, "
           "production run() refuses before any past-action write",
    strict=False,
)
def test_paused_turn_past_action_trace_parity() -> None:
    """The refused turn should leave the same past-action trace on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            counts = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"paused-pa-{path}").agent_id
                services["agent_mgr"].update_agent(aid, status="paused")
                payload = json.dumps({"command": "set_alarm", "time": FUTURE})
                if path == "sim":
                    dispatch(services, aid, payload)
                else:
                    with pytest.raises(ValueError):
                        _runner(services, _CaptureEndpoint(payload)).run(aid)
                counts[path] = len(services["past_actions_svc"].get_recent_actions(aid, 50))
            assert counts["sim"] == counts["run"]
        finally:
            stop_services(services)
