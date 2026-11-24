"""Parity: a non-string ``set_alarm`` time is an observable error on both paths.

``test_core_time_alarm_parse_edges_smoke.py`` covers *unparseable strings*
(``"not-a-time"`` and friends). The remaining input class is a model-supplied
``time`` that is not a string at all (int, float, list, dict, bool). Issue #172
moved the str coercion into the shared ``core.agent.command_input`` module and
guarded the service call on both paths, so neither a raw ``TypeError`` nor an
unhandled ``ValueError`` escapes dispatch any more.

This smoke observes that both paths stay alive, write no alarm row and record
one assistant error outcome for the same input (agent.md testing rule #1:
observe state, never assert wording).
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
        endpoint_mgr=None,  # command handling never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, agent_id: str, path: str, payload: dict) -> tuple[bool, int, int, bool]:
    """Return (crashed, alarm_row_count, assistant_outcome_count, has_error)."""
    crashed = False
    try:
        if path == "sim":
            dispatch(services, agent_id, payload)
        else:
            agent = services["agent_mgr"].get_agent(agent_id)
            _runner(services)._handle_commands_in_order(
                json.dumps(payload), agent, agent_id)
    except Exception:
        crashed = True
    outcomes = 0
    has_error = False
    for row in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if row.role != "assistant":
            continue
        outcomes += 1
        try:
            has_error = has_error or "error" in json.loads(row.content)
        except (ValueError, TypeError):
            pass
    return crashed, len(services["alarm_svc"].list_alarms(agent_id)), outcomes, has_error


@pytest.mark.parametrize("bad_time", [12345, 123.45, [1, 2], {"x": 1}, True])
def test_nonstring_alarm_time_same_state_on_both_paths(bad_time) -> None:
    """A non-string time becomes one observable error, no alarm, no crash."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"alarm-time-{path}").agent_id
                observed[path] = _drive(services, aid, path, {
                    "command": "set_alarm", "time": bad_time, "message": "m",
                })
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (False, 0, 1, True)
        finally:
            stop_services(services)


def test_nonstring_alarm_time_leaves_an_earlier_alarm_intact() -> None:
    """A malformed non-string time must not corrupt an already-pending alarm."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"alarm-time-after-{path}").agent_id
                assert _drive(services, aid, path, {
                    "command": "set_alarm", "time": "2099-01-01T00:00:00+00:00",
                    "message": "good",
                })[0] is False
                before = len(services["alarm_svc"].list_alarms(aid))
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": [1, 2], "message": "bad",
                })
                observed[path] = (before, len(
                    services["alarm_svc"].list_alarms(aid)))
            assert observed["sim"] == observed["run"] == (1, 1)
        finally:
            stop_services(services)
