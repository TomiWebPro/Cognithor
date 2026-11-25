"""Smoke: a missing-time set_alarm must leave an existing alarm untouched.

agent.md (Testing rules) makes the simulator the contract: driving the same
command through ``_dispatch`` and through ``AgentRunner._handle_commands_in_order``
must leave the same observable state. The "time required" branch is covered for
an empty world, but not for an agent that already owns a valid future alarm —
a rejected command must not clobber that row, and both paths must record the
same single structured outcome in ``__past_actions__``.

Observations are stored state (alarm rows, count of error outcomes), never the
wording of a rendered message.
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
        endpoint_mgr=None,  # _handle_commands_in_order never calls the LLM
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


def _stored_alarm_messages(services: dict, aid: str) -> list[str]:
    return sorted(a["message"] for a in services["alarm_svc"].list_alarms(aid))


def _time_error_outcomes(services: dict, aid: str) -> int:
    """Count assistant past actions that are structured time-required errors."""
    count = 0
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        if (isinstance(payload, dict) and "error" in payload
                and "time" in str(payload["error"])):
            count += 1
    return count


@pytest.mark.parametrize("payload", [
    {"command": "set_alarm"},
    {"command": "set_alarm", "time": ""},
    {"command": "set_alarm", "time": None},
])
def test_missing_time_preserves_existing_alarm_same_state(payload: dict) -> None:
    """A rejected set_alarm keeps the prior alarm and records one error on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"mt-{path}").agent_id
                # Seed one valid future alarm with no past-action noise.
                assert services["alarm_svc"].set_alarm(aid, FUTURE, message="keep")
                _drive(services, aid, path, payload)
                observed[path] = (
                    _stored_alarm_messages(services, aid),
                    _time_error_outcomes(services, aid),
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (["keep"], 1)
        finally:
            stop_services(services)
