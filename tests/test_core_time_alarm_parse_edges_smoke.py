"""Alarm progression: an unparseable time reaches both paths identically.

The sibling alarm smokes cover past/future, naive and real-clock targets —
all *parseable* ISO strings. This file closes the remaining edge: a model-
supplied time that ``datetime.fromisoformat`` cannot parse. Observing both
paths here protects the human-simulation loop in two ways:

* ``set_alarm`` used to let the parse error escape on BOTH paths; issue #172
  made both paths surface an observable error outcome instead, so rehearsal
  stays alive and no partial alarm row is written.
* ``wait_until`` already guards the parse (runner.py:599 / simulator.py:917)
  and must record the same error outcome with no alarm side effect.

Only state we set is compared — alarm rows, crash-vs-no-crash and the presence
of an error key in structured outcomes — never the wording of a message.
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

FUTURE = "2099-01-01T00:00:00+00:00"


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


def _drive(services: dict, agent_id: str, path: str, payload: dict) -> bool:
    """Drive the command on one path; return True if it raised."""
    try:
        if path == "sim":
            dispatch(services, agent_id, payload)
        else:
            agent = services["agent_mgr"].get_agent(agent_id)
            _runner(services)._handle_commands_in_order(json.dumps(payload), agent, agent_id)
    except Exception:
        return True
    return False


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _alarm_count(services: dict, agent_id: str) -> int:
    return len(services["alarm_svc"].list_alarms(agent_id))


def _assistant_outcomes(services: dict, agent_id: str) -> list:
    outcomes = []
    for row in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if row.role != "assistant":
            continue
        try:
            outcomes.append(json.loads(row.content))
        except (ValueError, TypeError):
            outcomes.append({"raw": row.content})
    return outcomes


@pytest.mark.parametrize("bad_time", ["not-a-time", "2020-13-99"])
def test_unparseable_alarm_time_same_error_and_no_state(bad_time) -> None:
    """Both paths surface one error outcome for a bad time, no alarm written."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"bad-alarm-{path}")
                crashed = _drive(services, aid, path, {
                    "command": "set_alarm", "time": bad_time, "message": "m",
                })
                outcomes = _assistant_outcomes(services, aid)
                observed[path] = (crashed, len(outcomes),
                                  "error" in outcomes[-1] if outcomes else False,
                                  _alarm_count(services, aid))
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (False, 1, True, 0)
        finally:
            stop_services(services)


def test_unparseable_alarm_time_leaves_existing_alarm_intact() -> None:
    """A malformed set_alarm must not corrupt an alarm already set on either path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"bad-after-good-{path}")
                assert _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE, "message": "good",
                }) is False
                before = _alarm_count(services, aid)
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": "not-a-time", "message": "bad",
                })
                observed[path] = (before, _alarm_count(services, aid))
            assert observed["sim"] == observed["run"] == (1, 1)
        finally:
            stop_services(services)


def test_unparseable_wait_until_time_same_outcome_both_paths() -> None:
    """wait_until guards the parse: both paths record one error, no alarm."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"bad-wait-{path}")
                crashed = _drive(services, aid, path, {
                    "command": "wait_until", "time": "not-a-time",
                })
                outcomes = _assistant_outcomes(services, aid)
                observed[path] = (crashed, len(outcomes),
                                  "error" in outcomes[-1] if outcomes else False,
                                  _alarm_count(services, aid))
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (False, 1, True, 0)
        finally:
            stop_services(services)
