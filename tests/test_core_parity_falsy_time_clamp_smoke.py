"""Runner <-> simulator parity: falsy non-string ``set_alarm`` times.

The missing-time past-action smokes drive only an omitted time, ``""`` and
``None`` for ``set_alarm``; ``0`` / ``False`` / ``[]`` / ``{}`` are covered for
``wait_until`` but never for the alarm command. These values are still falsy,
so both dispatch paths must take the same "time required" branch: no alarm row,
one bounded assistant outcome, and the supplied 600-char message nowhere
persisted. A following valid command with the same message pins the real
500-char clamp on both paths, so the no-write assertion is not vacuous.

Observations are stored alarm messages and assistant outcome *shapes* (error
vs success + stored message length) — never rendered wording.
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
FALSY_TIMES = [0, False, [], {}]
LONG_MESSAGE = "m" * 600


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


def _drive(services: dict, aid: str, path: str, payload: dict) -> None:
    if path == "sim":
        dispatch(services, aid, payload)
    else:
        agent = services["agent_mgr"].get_agent(aid)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def _stored_messages(services: dict, aid: str) -> list[str]:
    return [a["message"] for a in services["alarm_svc"].list_alarms(aid)]


def _outcomes(services: dict, aid: str) -> list:
    """Assistant past-action payloads we own — never the user echo or wording."""
    outcomes = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (TypeError, ValueError):
            payload = row.content
        if isinstance(payload, dict) and "error" in payload:
            outcomes.append({"error": bool(payload["error"])})
        elif isinstance(payload, dict) and payload.get("success") is True:
            outcomes.append({"success": True,
                             "message_len": len(payload.get("message", ""))})
        else:
            outcomes.append("other")
    return outcomes


@pytest.mark.parametrize("bad_time", FALSY_TIMES, ids=["zero", "false", "empty-list", "empty-dict"])
def test_falsy_time_records_same_error_and_no_alarm(bad_time) -> None:
    """A falsy non-string time is a clean missing-time error on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"falsy-time-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": bad_time,
                    "message": LONG_MESSAGE,
                })
                observed[path] = (_stored_messages(services, aid),
                                  _outcomes(services, aid))
            assert observed["sim"] == observed["run"]
            assert observed["run"] == ([], [{"error": True}])
        finally:
            stop_services(services)


def test_valid_sibling_after_falsy_time_clamps_on_both_paths() -> None:
    """The same long message clamps to 500 once a time is actually supplied."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"falsy-then-valid-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": {}, "message": LONG_MESSAGE,
                })
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE,
                    "message": LONG_MESSAGE,
                })
                observed[path] = (_stored_messages(services, aid),
                                  _outcomes(services, aid))
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (
                [LONG_MESSAGE[:500]],
                [{"error": True}, {"success": True, "message_len": 500}],
            )
        finally:
            stop_services(services)
