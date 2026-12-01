"""A handler that returns a non-dict cannot abort the turn (#582).

``_do_execute`` isolates a handler that *raises* (issue #047), but a
buggy/third-party handler that *returns* ``None``/a list/a string instead of
a dict escaped that guard: ``process_tab_operations`` and ``result.get(...)``
assume a dict, so ``AttributeError`` aborted the whole turn on both dispatch
paths (production ``run()`` records ``status="failed"`` and re-raises; the
simulator lets it out of ``_dispatch``). Both paths now convert the wrong
return into the same bounded observable error, skip tab operations from a
result that was never produced, and keep the turn alive. The funnel itself
tolerates a non-dict as defense in depth.

Observation smokes: structural facts only (error shape, in-turn kind, no
raise, stored rows), never rendered wording, ids or timestamps.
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

APP = "list_directory"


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


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,  # command handling never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _break_handler(services: dict, monkeypatch, bad):
    """Make the installed app's execute return (not raise) a non-dict."""
    handler = services["app_tab_mgr"]._handlers[APP]
    monkeypatch.setattr(handler, "execute", lambda action: bad)


@pytest.mark.parametrize("bad", [None, [], "ok", 42])
def test_non_dict_execute_return_stays_bounded_on_both_paths(monkeypatch, bad) -> None:
    """Parity (#582): the same observable error, no AttributeError, turns live."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            _break_handler(services, monkeypatch, bad)
            payload = {"command": "execute", "app_id": APP, "action": {}}

            # Simulator path: bounded error result + context, session alive.
            sim_aid = services["agent_mgr"].create_agent(name="sim-nondict").agent_id
            install_app(services, sim_aid, APP)
            results = dispatch(services, sim_aid, payload)
            sim_err = [r for r in results
                       if r.get("type") == "error" and "non-dict" in str(r.get("data", {}).get("error", ""))]
            assert len(sim_err) == 1
            assert any(r.get("type") == "context" for r in results)

            # Runner path: same error kind in-turn, empty residual, no raise.
            run_aid = services["agent_mgr"].create_agent(name="run-nondict").agent_id
            install_app(services, run_aid, APP)
            agent = services["agent_mgr"].get_agent(run_aid)
            response, _wait, visible, _only = _runner(services)._handle_commands_in_order(
                json.dumps(payload), agent, run_aid)
            run_err = [v for v in visible
                       if v.get("command") == "error" and "non-dict" in str(v.get("data", {}).get("error", ""))]
            assert len(run_err) == 1
            assert run_err[0]["data"] == sim_err[0]["data"]
            assert response.strip() == ""

            # Both paths persisted the observable error row.
            for aid in (sim_aid, run_aid):
                rows = services["past_actions_svc"].get_recent_actions(aid, 50)
                assert any("non-dict" in (r.content or "") for r in rows)
        finally:
            stop_services(services)


@pytest.mark.parametrize("bad", [None, [], "ok", 42])
def test_tab_operations_funnel_tolerates_non_dict(bad) -> None:
    """Defense in depth (#582): the shared funnel never raises on bad input."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            # No raise, no tab mutation, no history write.
            services["app_tab_mgr"].process_tab_operations(bad, aid)
            assert services["app_tab_mgr"].list_open_apps(aid) == []
        finally:
            stop_services(services)
