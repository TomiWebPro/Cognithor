"""Regression (#361): a NULL context-window cap resolves identically everywhere.

``create_agent(context_window=None)`` is legal and stores NULL. Production
mapped only explicit ``None`` to 4096; the simulator forwarded ``None`` into
``ContextWindowHandler`` where ``None > 0`` raised ``TypeError`` and aborted
rehearsal (including the startup panel). ``resolve_context_window`` in
``core/agent/command_input.py`` is now the single resolver for both dispatch
paths and the simulator's startup flag collection.

Observation only: does the window build, and which ``max_tokens`` is persisted.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.agent.command_input import resolve_context_window
from core.agent.runner import AgentRunner
from log_service import DbLogHandler
from sim_agent_service.simulator import _context_kwargs_from_agent, _dispatch

CONTEXT = json.dumps({"command": "context"})


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


class _StubEndpoint:
    def __init__(self) -> None:
        self.tracker = self

    def chat(self, messages, **kwargs):
        return "ok", None

    def record_run(self, **kwargs):
        pass


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=_StubEndpoint(),
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _stored_max_tokens(services: dict, aid: str) -> int:
    tab = next(t for t in services["app_tab_mgr"].list_open_apps(aid)
               if t.app_id == "__context_window__")
    return json.loads(tab.params)["max_tokens"]


def test_resolver_maps_only_none() -> None:
    assert resolve_context_window(None) == 4096
    assert resolve_context_window(0) == 0
    assert resolve_context_window(300) == 300
    assert resolve_context_window(4096) == 4096


@pytest.mark.parametrize("cap,expected", [(None, 4096), (0, 0), (300, 300),
                                          (4096, 4096)])
def test_both_paths_build_and_persist_the_same_budget(cap, expected: int) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"cw-{cap}-{path}", context_window=cap,
                    show_context_window=True).agent_id
                agent = services["agent_mgr"].get_agent(aid)
                if path == "sim":
                    _dispatch(CONTEXT, services, aid, agent=agent)
                else:
                    _runner(services)._build_agent_context(aid, agent, 15)
                observed[path] = _stored_max_tokens(services, aid)
            assert observed["sim"] == observed["run"] == expected
        finally:
            stop_services(services)


def test_startup_flag_collection_resolves_none(monkeypatch) -> None:
    """The startup panel's independent read uses the shared resolver too."""

    class _Agent:
        context_window = None
        max_past_actions = 15
        show_context_window = True
        agent_can_change_max_past_actions = False
        show_notes = True
        show_diary = True
        show_time = True

    assert _context_kwargs_from_agent(_Agent())["context_window"] == 4096
