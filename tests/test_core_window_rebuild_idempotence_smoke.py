"""core/context window build: budget parity and a no-op rebuild guard.

VISION.md calls out wasted tokens as a recurring cost because the context is
rebuilt every turn. ``AppTabManager.update_tab_params`` has a no-op guard when
the merged params equal what is stored; the production build path should take
it when nothing changed. This smoke pins that guard next to the budget parity
a human rehearsing the same build through ``_dispatch`` expects.

Observations are the stored budget, the ``updated_at`` stamp and the number of
window tabs we control — never the rendered interface or a token figure
computed from its wording. The simulator's ``context`` command also records an
observation past action per call, so raw stamp equality is only asserted on the
production build path, where no past action is added between builds.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler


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


def _build(services: dict, aid: str, path: str) -> None:
    agent = services["agent_mgr"].get_agent(aid)
    if path == "sim":
        dispatch(services, aid, {"command": "context"})
    else:
        _runner(services)._build_agent_context(aid, agent, 15)


def _window_tabs(services: dict, aid: str) -> list:
    return [t for t in services["app_tab_mgr"].list_open_apps(aid)
            if t.app_id == "__context_window__"]


def _snapshot(services: dict, aid: str) -> tuple:
    tabs = _window_tabs(services, aid)
    return (
        len(tabs),
        json.loads(tabs[0].params)["max_tokens"] if tabs else None,
        tabs[0].updated_at if tabs else None,
    )


@pytest.mark.parametrize("cap", [1024, 2048])
def test_repeated_build_keeps_one_tab_and_budget_on_both_paths(cap: int) -> None:
    """Two consecutive builds leave one tab with the same cap on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"budget-{cap}-{path}", context_window=cap,
                    show_context_window=True).agent_id
                _build(services, aid, path)
                before = _snapshot(services, aid)
                _build(services, aid, path)
                after = _snapshot(services, aid)
                observed[path] = (before[0], after[0],
                                  before[1], after[1])

            assert observed["sim"] == observed["run"] == (1, 1, cap, cap)
        finally:
            stop_services(services)


@pytest.mark.parametrize("cap", [1024, 2048])
def test_production_rebuild_is_a_no_write(cap: int) -> None:
    """An unchanged production build does not churn the window tab's stamp."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid = services["agent_mgr"].create_agent(
                name=f"no-write-{cap}", context_window=cap,
                show_context_window=True).agent_id
            _build(services, aid, "run")
            before = _snapshot(services, aid)

            _build(services, aid, "run")
            after = _snapshot(services, aid)

            assert before[0] == after[0] == 1
            assert before[1] == after[1] == cap
            assert before[2] == after[2]
        finally:
            stop_services(services)


def test_cap_change_is_persisted_on_both_paths() -> None:
    """A changed cap moves the stored budget and the stamp on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"cap-write-{path}", context_window=2048,
                    show_context_window=True).agent_id
                _build(services, aid, path)
                before = _snapshot(services, aid)

                services["agent_mgr"].update_agent(aid, context_window=512)
                _build(services, aid, path)
                after = _snapshot(services, aid)

                observed[path] = (after[1], after[2] != before[2])

            assert observed["sim"] == observed["run"] == (512, True)
        finally:
            stop_services(services)
