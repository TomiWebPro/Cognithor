"""Window-build parity: an explicit ``context_window=None`` must resolve the same way.

Issue #205 fixed the zero-cap divergence by resolving the cap on an explicit
``None`` only (runner.py:82-87: ``agent.context_window if is not None else 4096``).
The simulator's shared flag resolver (simulator.py:230-236) still keeps ``None``
(``getattr(agent, "context_window", 4096)``), and that value flows unchanged into
``ContextWindowHandler.generate_interface`` where ``max_tokens > 0``
(core/context_window/handler.py:18) raises ``TypeError``. So a human stepping into
an agent whose cap is NULL crashes the rehearsal while the production agent builds
a 4096-token window — a window-build drift of the same class as #205.

Observations are the stored ``max_tokens`` budget (state we set), never rendered
wording. Ordinary caps pass; the ``None`` case is a non-strict xfail so a
symmetric fix flips it to XPASS.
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


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _stored_max_tokens(services: dict, aid: str) -> int:
    """The budget persisted in the ``__context_window__`` tab params."""
    tab = next(t for t in services["app_tab_mgr"].list_open_apps(aid)
               if t.app_id == "__context_window__")
    return json.loads(tab.params)["max_tokens"]


def _drive(services: dict, aid: str, path: str, cap) -> int:
    """Build the window on one path and return the stored budget.

    Both paths receive the same agent object (created with ``cap``), so the only
    variable is which resolution rule the path applies.
    """
    agent = services["agent_mgr"].get_agent(aid)
    if path == "sim":
        _dispatch(json.dumps({"command": "context"}), services, aid, agent=agent)
    else:
        _runner(services)._build_agent_context(aid, agent, 15)
    return _stored_max_tokens(services, aid)


@pytest.mark.parametrize("cap", [4096, 256])
def test_explicit_cap_stored_budget_same(cap: int) -> None:
    """Control: ordinary explicit caps resolve identically on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"cap-{cap}-{path}", context_window=cap,
                    show_context_window=True).agent_id
                observed[path] = _drive(services, aid, path, cap)
            assert observed["sim"] == observed["run"] == cap
        finally:
            stop_services(services)


@pytest.mark.xfail(
    strict=False,
    reason=("runner.py:82-87 resolves an explicit context_window=None to the "
            "4096 default, but simulator.py:230-236 keeps None and "
            "core/context_window/handler.py:18 raises TypeError on "
            "`None > 0`, so the rehearsal crashes where production builds a window"),
)
def test_none_cap_stored_budget_same() -> None:
    """A NULL cap must resolve to the same stored budget on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"cap-none-{path}", context_window=None,
                    show_context_window=True).agent_id
                observed[path] = _drive(services, aid, path, None)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
