"""A NULL agent context-window cap aborts the simulator but not production (#361).

``agent.md`` Testing rule 3 makes the simulator the contract: a human must be
able to step into the same agent record the deployed runner sees. The service
layer accepts ``context_window=None``; production resolves only that explicit
``None`` to the 4096 default (runner.py:82-87), while the simulator's shared
flag resolver keeps the ``None`` (simulator.py:230-236). That value flows into
``ContextWindowHandler.generate_interface()`` where ``max_tokens > 0`` raises
``TypeError`` on ``None`` (core/context_window/handler.py:18). The same raw read
feeds simulator startup (simulator.py:1189-1207), so the rehearsal can abort
before it builds a world.

These are observation smokes: structural facts only (does the command build a
window, and what budget is persisted), never rendered wording, ids or
timestamps. The divergence is pinned as a KNOWN BASELINE so a shared resolver
that maps only ``None`` to 4096 flips the simulator assertion to parity.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler
from sim_agent_service.simulator import _dispatch

CONTEXT = json.dumps({"command": "context"})


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


class _StubEndpoint:
    """Minimal EndpointManager stand-in so run() needs no real provider."""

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


def _new_agent(services: dict, name: str, cap) -> str:
    return services["agent_mgr"].create_agent(
        name=name, context_window=cap, show_context_window=True).agent_id


def _stored_max_tokens(services: dict, aid: str) -> int:
    """The budget persisted in the ``__context_window__`` tab params."""
    tab = next(t for t in services["app_tab_mgr"].list_open_apps(aid)
               if t.app_id == "__context_window__")
    return json.loads(tab.params)["max_tokens"]


@pytest.mark.parametrize("cap", [256, 4096])
def test_explicit_cap_builds_window_on_both_paths(cap: int) -> None:
    """Control: a real cap resolves identically and is stored by both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _new_agent(services, f"cap-{cap}-{path}", cap)
                agent = services["agent_mgr"].get_agent(aid)
                if path == "sim":
                    _dispatch(CONTEXT, services, aid, agent=agent)
                else:
                    _runner(services)._build_agent_context(aid, agent, 15)
                observed[path] = _stored_max_tokens(services, aid)
            assert observed["sim"] == observed["run"] == cap
        finally:
            stop_services(services)


def test_simulator_null_cap_raises_known_baseline() -> None:
    """KNOWN BASELINE (#361): the simulator passes ``None`` into ``max_tokens > 0``.

    Production resolves this same agent record to the 4096 default below. A
    shared resolver used on both paths must flip this to a successful build.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = _new_agent(services, "null-cap-sim", None)
            agent = services["agent_mgr"].get_agent(aid)
            with pytest.raises(TypeError, match="NoneType"):
                _dispatch(CONTEXT, services, aid, agent=agent)
        finally:
            stop_services(services)


def test_runner_null_cap_resolves_to_default() -> None:
    """Control: production builds a window and stores the 4096 default."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = _new_agent(services, "null-cap-run", None)
            _runner(services)._build_agent_context(
                aid, services["agent_mgr"].get_agent(aid), 15)
            assert _stored_max_tokens(services, aid) == 4096
        finally:
            stop_services(services)
