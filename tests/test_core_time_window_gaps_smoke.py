"""core/time alarm progression + core/context window build, observed as state.

Two seams are held here: an alarm must fire exactly once as the agent clock
advances (and the ringing decoration must stay bounded), and a context-window
build must persist the same budget whether a human drives ``_dispatch`` or
production drives ``AgentRunner._build_agent_context``.

Observations are stored budgets, trigger flags and bounded result structure —
never the wording of a rendered interface or an error message.
"""

from __future__ import annotations

import datetime
import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.agent.runner import AgentRunner
from core.time.alarm_service import build_alarm_notification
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


def _build(services: dict, aid: str, path: str) -> None:
    agent = services["agent_mgr"].get_agent(aid)
    if path == "sim":
        _dispatch(json.dumps({"command": "context"}), services, aid, agent=agent)
    else:
        _runner(services)._build_agent_context(aid, agent, 15)


def _stored_budget(services: dict, aid: str) -> int:
    tab = next(t for t in services["app_tab_mgr"].list_open_apps(aid)
               if t.app_id == "__context_window__")
    return json.loads(tab.params)["max_tokens"]


def test_alarm_fires_once_when_agent_clock_advances() -> None:
    """A future alarm is pending, fires once after a clock jump, then clears."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            time_svc = services["time_svc"]
            alarm_svc = services["alarm_svc"]
            aid = services["agent_mgr"].create_agent(name="progress").agent_id
            future = (time_svc.now() + datetime.timedelta(seconds=60)).isoformat()
            alarm_id = alarm_svc.set_alarm(aid, future, message="wake")

            assert alarm_id is not None
            assert alarm_svc.count_pending_alarms(aid) == 1
            assert alarm_svc.check_alarms(aid) == []

            jumped = time_svc.now() + datetime.timedelta(hours=2)
            time_svc.set_config(agent_epoch=jumped.isoformat())

            fired = alarm_svc.check_alarms(aid)
            assert [a["id"] for a in fired] == [alarm_id]
            assert alarm_svc.check_alarms(aid) == []
            assert alarm_svc.count_pending_alarms(aid) == 0
            assert alarm_svc.count_triggered_alarms(aid) == 1
            assert alarm_svc.get_triggered_alarm_ids(aid, limit=3) == [alarm_id]

            assert alarm_svc.acknowledge_alarm(alarm_id, aid) is True
            assert alarm_svc.count_triggered_alarms(aid) == 0
        finally:
            stop_services(services)


def test_ringing_notice_bounds_a_long_message() -> None:
    """A freshly fired 700-char message reaches the notice only as a stub."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            time_svc = services["time_svc"]
            alarm_svc = services["alarm_svc"]
            aid = services["agent_mgr"].create_agent(name="banner").agent_id
            message = "Z" * 700
            future = (time_svc.now() + datetime.timedelta(seconds=60)).isoformat()
            alarm_id = alarm_svc.set_alarm(aid, future, message=message)
            jumped = time_svc.now() + datetime.timedelta(hours=2)
            time_svc.set_config(agent_epoch=jumped.isoformat())

            notice = build_alarm_notification(alarm_svc.check_alarms(aid), [],
                                              previous_count=0)

            assert alarm_id in notice
            assert message not in notice
            assert len(notice) < 400
        finally:
            stop_services(services)


@pytest.mark.parametrize("cap", [1024, 4096])
def test_window_build_stores_same_budget_on_both_paths(cap: int) -> None:
    """An ordinary explicit cap resolves identically on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"budget-{cap}-{path}", context_window=cap,
                    show_context_window=True).agent_id
                _build(services, aid, path)
                observed[path] = _stored_budget(services, aid)
            assert observed["sim"] == observed["run"] == cap
        finally:
            stop_services(services)


def test_window_build_tracks_a_cap_change_on_both_paths() -> None:
    """A mid-life cap change is reflected on the next build on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"cap-change-{path}", context_window=2048,
                    show_context_window=True).agent_id
                _build(services, aid, path)
                before = _stored_budget(services, aid)

                services["agent_mgr"].update_agent(aid, context_window=512)
                _build(services, aid, path)
                observed[path] = (before, _stored_budget(services, aid))
            assert observed["sim"] == observed["run"] == (2048, 512)
        finally:
            stop_services(services)
