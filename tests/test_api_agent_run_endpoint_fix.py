"""Issue #340: authenticated ``POST /agents/{agent_id}/runs`` entrypoint.

The endpoint wires the existing ``AgentRunner`` + ``EndpointManager`` +
``AgentAppManager`` from ``app.state`` into a bounded turn loop, persists the
goal as a user past action, and returns a run record (also retrievable via
``GET /agents/{agent_id}/runs/{run_id}``).

Fully offline: the provider call is a scripted fake, no network is touched.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import sqlite3
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.params import Depends as DependsParam

import secure_db_service.service as secure_db_service
from api_service.agent_runs import AgentRunRegistry
from api_service.auth import get_current_user
from api_service.routers.agents_router import (
    cancel_agent_run,
    create_agent_run,
    get_agent_run,
    router,
)
from app_check import make_services, stop_services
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


class _FakeEndpointManager:
    def __init__(self, responses):
        self.responses = list(responses)
        self.prompts: list[str] = []
        self.tracker = self

    def chat(self, messages, **kwargs):
        self.prompts.append(messages[-1].content)
        if not self.responses:
            raise AssertionError("unexpected extra model call")
        item = self.responses.pop(0)
        if callable(item):
            item = item(messages[-1].content)
        return item, UsageInfo(
            input_tokens=7, output_tokens=3, cost=0.0005, model="fake-endpoint")

    def record_run(self, **kwargs):
        pass


def _request(services: dict, endpoint) -> SimpleNamespace:
    state = SimpleNamespace(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=endpoint,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services["past_actions_svc"],
        notes_manager=services["notes_manager"],
        diary_svc=services["diary_svc"],
        alarm_svc=services["alarm_svc"],
        agent_app_mgr=services["agent_app_mgr"],
        time_svc=services["time_svc"],
        agent_run_registry=AgentRunRegistry(),
    )
    return SimpleNamespace(app=SimpleNamespace(state=state))


def test_run_routes_are_registered_and_jwt_protected() -> None:
    routes = {(r.path, tuple(sorted(r.methods))) for r in router.routes
              if hasattr(r, "methods")}
    assert ("/agents/{agent_id}/runs", ("POST",)) in routes
    assert ("/agents/{agent_id}/runs/{run_id}", ("GET",)) in routes
    assert ("/agents/{agent_id}/runs/{run_id}/cancel", ("POST",)) in routes

    params = inspect.signature(create_agent_run).parameters
    assert isinstance(params["_"].default, DependsParam)
    assert params["_"].default.dependency is get_current_user


def test_goal_runs_tool_loop_and_is_retrievable() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            def second_turn(prompt: str) -> str:
                assert "alpha-note" in prompt  # tool result reached next turn
                return "Goal achieved."

            endpoint = _FakeEndpointManager([
                json.dumps({
                    "command": "create_note",
                    "title": "alpha-note",
                    "content": "created by the tool loop",
                }),
                second_turn,
            ])
            request = _request(services, endpoint)
            goal = "Create a note and then report back."

            result = asyncio.run(create_agent_run(
                agent_id=aid,
                payload={"goal": goal, "max_turns": 4},
                request=request,
                agent_mgr=services["agent_mgr"],
                _="tester",
            ))

            assert result["status"] == "completed"
            assert result["turn_count"] == 2
            assert result["final_response"] == "Goal achieved."
            assert result["goal"] == goal
            assert result["run_id"]
            assert result["usage"]["input_tokens"] == 14
            assert len(endpoint.prompts) == 2
            assert goal in endpoint.prompts[0]

            records = services["past_actions_svc"].get_recent_actions(aid, 20)
            assert any(r.role == "user" and r.content == goal for r in records)

            fetched = asyncio.run(get_agent_run(
                agent_id=aid, run_id=result["run_id"], request=request,
                agent_mgr=services["agent_mgr"], _="tester"))
            assert fetched["status"] == "completed"
            assert fetched["turn_count"] == 2
        finally:
            stop_services(services)


def test_unknown_agent_missing_goal_and_paused_agent_are_rejected() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            request = _request(services, _FakeEndpointManager([]))

            with pytest.raises(Exception) as missing:
                asyncio.run(create_agent_run(
                    agent_id="nope", payload={"goal": "x"}, request=request,
                    agent_mgr=services["agent_mgr"], _="tester"))
            assert getattr(missing.value, "status_code", None) == 404

            with pytest.raises(Exception) as no_goal:
                asyncio.run(create_agent_run(
                    agent_id=aid, payload={}, request=request,
                    agent_mgr=services["agent_mgr"], _="tester"))
            assert getattr(no_goal.value, "status_code", None) == 422

            services["agent_mgr"].update_agent(aid, status="paused")
            with pytest.raises(Exception) as paused:
                asyncio.run(create_agent_run(
                    agent_id=aid, payload={"goal": "x"}, request=request,
                    agent_mgr=services["agent_mgr"], _="tester"))
            assert getattr(paused.value, "status_code", None) == 409
        finally:
            stop_services(services)


def test_turn_cap_is_clamped_to_one_minimum() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            command = json.dumps(
                {"command": "create_note", "title": "cap", "content": "x"})
            endpoint = _FakeEndpointManager([command, command])
            request = _request(services, endpoint)
            result = asyncio.run(create_agent_run(
                agent_id=aid,
                payload={"goal": "loop forever", "max_turns": 0},
                request=request,
                agent_mgr=services["agent_mgr"],
                _="tester",
            ))
            assert result["status"] == "max_turns"
            assert result["turn_count"] == 1
            assert len(endpoint.prompts) == 1
        finally:
            stop_services(services)


def test_cancelled_and_unknown_run_ids() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            request = _request(services, _FakeEndpointManager([]))
            registry = request.app.state.agent_run_registry
            run = registry.create(agent_id=aid, goal="pending")
            cancelled = asyncio.run(cancel_agent_run(
                agent_id=aid, run_id=run.run_id, request=request,
                agent_mgr=services["agent_mgr"], _="tester"))
            assert cancelled["cancel_requested"] is True
            assert registry.is_cancelled(run.run_id)

            with pytest.raises(Exception) as unknown:
                asyncio.run(get_agent_run(
                    agent_id=aid, run_id="missing", request=request,
                    agent_mgr=services["agent_mgr"], _="tester"))
            assert getattr(unknown.value, "status_code", None) == 404
        finally:
            stop_services(services)


def test_worker_thread_does_not_reuse_event_loop_sqlite_connection() -> None:
    """The DB middleware pins a connection to the event-loop thread.

    The run executes in a worker thread, where a SQLite connection created on
    another thread is unusable, so the endpoint must detach that copied handle
    before the runner opens its own connections.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            request = _request(services, _FakeEndpointManager(["Done."]))
            # Same DB the middleware would pin, but created on this thread:
            # reusing it in the worker must be impossible (sqlite thread check).
            pinned = sqlite3.connect(str(Path(tmp) / "cognithor.db"))
            pinned.row_factory = sqlite3.Row
            token = secure_db_service._request_cnx.set((services["agent_mgr"]._svc, pinned))
            try:
                result = asyncio.run(create_agent_run(
                    agent_id=aid, payload={"goal": "just finish"}, request=request,
                    agent_mgr=services["agent_mgr"], _="tester"))
            finally:
                secure_db_service._request_cnx.reset(token)
                pinned.close()
            assert result["status"] == "completed"
        finally:
            stop_services(services)
