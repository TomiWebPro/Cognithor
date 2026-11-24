"""Window-build parity: a zero context-window cap must mean the same thing.

The runner resolves the cap as ``agent.context_window or 4096``
(runner.py:69), so an explicit ``0`` silently becomes the 4096 default. The
simulator resolves it with ``getattr(agent, "context_window", 4096)``
(simulator.py:223), which keeps ``0``. A human stepping into an agent whose cap
is zero therefore sees a different ``__context_window__`` tab budget than the
production agent does — a window-build divergence between the two paths.

Observations are the stored ``max_tokens`` budget (state we set), never the
rendered wording or token counts. The non-zero controls pass; the zero-cap case
is a non-strict xfail so a symmetric fix flips it to XPASS.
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


def _drive(services: dict, aid: str, path: str, cap: int) -> int:
    """Build the window on one path and return the stored budget.

    Both paths receive the *same* agent object, so the only variable is which
    resolution rule the path applies.
    """
    services["agent_mgr"].update_agent(
        aid, context_window=cap, show_context_window=True)
    agent = services["agent_mgr"].get_agent(aid)
    if path == "sim":
        _dispatch(json.dumps({"command": "context"}), services, aid, agent=agent)
    else:
        _runner(services)._build_agent_context(aid, agent, 15)
    return _stored_max_tokens(services, aid)


@pytest.mark.parametrize("cap", [4096, 300])
def test_nonzero_cap_stored_budget_same(cap: int) -> None:
    """Control: ordinary non-zero caps resolve identically on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"cap-{cap}-{path}").agent_id
                observed[path] = _drive(services, aid, path, cap)
            assert observed["sim"] == observed["run"] == cap
        finally:
            stop_services(services)


@pytest.mark.xfail(
    strict=False,
    reason=("runner.py:69 turns an explicit context_window=0 into 4096 via "
            "`or`, while simulator.py:223 keeps 0, so the stored "
            "__context_window__ budget diverges between the two paths"),
)
def test_zero_cap_stored_budget_same() -> None:
    """An explicit zero cap must stay zero on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"cap-zero-{path}").agent_id
                observed[path] = _drive(services, aid, path, 0)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
