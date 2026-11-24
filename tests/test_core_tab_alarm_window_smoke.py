"""Smoke: tab ops, alarm progression and context window build.

Three protocol-level observations that protect the human-simulation loop:

* open -> execute -> close a real app tab through the simulator path, asserting
  the open result only reports ``status``/``app_id`` (results appear on execute);
* an alarm set on each dispatch path fires only after the agent clock advances;
* a labeled ephemeral tab enters and leaves the rebuilt context window.

Only state we control is observed — result flags, stored alarm ids and a unique
tab label — never the wording of a rendered interface.
"""

from __future__ import annotations

import datetime
import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, result_of, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

APP = "list_directory"
LABEL = "WindowProbe-ZZ"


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


def _drive(services: dict, aid: str, payload: dict) -> None:
    agent = services["agent_mgr"].get_agent(aid)
    _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def _open_tabs(services: dict, aid: str) -> list[str]:
    return [t.app_id for t in services["app_tab_mgr"].list_open_apps(aid)
            if not t.is_persistent]


def test_open_execute_close_protocol_loop() -> None:
    """A real app open/execute/close round-trips through the simulator path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)

            # Open reports only status + app_id; the interface is not the result.
            opened = result_of(dispatch(services, aid, {
                "command": "open", "app_id": APP, "params": {"path": str(tmp)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP
            assert APP in _open_tabs(services, aid)

            # Results appear only on execute.
            executed = result_of(dispatch(services, aid, {
                "command": "execute", "app_id": APP, "action": {"path": str(tmp)},
            }), "execute")
            assert executed["success"] is True

            closed = result_of(dispatch(services, aid, {
                "command": "close", "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
            assert APP not in _open_tabs(services, aid)
        finally:
            stop_services(services)


def test_alarm_fires_only_after_clock_advance_on_both_paths() -> None:
    """Both dispatch paths store a future alarm that fires on clock advance."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            now = datetime.datetime.now(datetime.timezone.utc)
            time_svc.set_config(
                real_epoch=now.isoformat(), agent_epoch=now.isoformat(), ratio=1.0)
            target = (time_svc.now() + datetime.timedelta(seconds=1)).isoformat()

            ids: dict[str, str] = {}
            agents: dict[str, str] = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"alarm-progress-{path}").agent_id
                agents[path] = aid
                payload = {"command": "set_alarm", "time": target, "message": "m"}
                if path == "sim":
                    dispatch(services, aid, payload)
                else:
                    _drive(services, aid, payload)
                rows = alarms.list_alarms(aid)
                assert len(rows) == 1
                ids[path] = rows[0]["id"]
                assert alarms.check_alarms(aid) == []  # not due yet

            time_svc.set_config(
                agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat())
            for path, aid in agents.items():
                assert [a["id"] for a in alarms.check_alarms(aid)] == [ids[path]]
                assert [a["id"] for a in alarms.get_triggered_alarms(aid)] == [ids[path]]
        finally:
            stop_services(services)


def test_context_window_rebuilt_around_tab_lifecycle() -> None:
    """A labeled tab enters and leaves the assembled context on rebuild."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]

            before = mgr.get_agent_context(aid)
            assert LABEL not in before

            tab_id, _ = mgr.open_app(
                aid, APP, tab_label=LABEL, params={"path": str(tmp)})
            after_open = mgr.get_agent_context(aid)
            assert LABEL in after_open

            mgr.close_tab(tab_id, agent_id=aid)
            after_close = mgr.get_agent_context(aid)
            assert LABEL not in after_close
        finally:
            stop_services(services)
