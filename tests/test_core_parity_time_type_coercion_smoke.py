"""Parity: a bogus ``set_alarm`` time_type normalizes to ``agent`` on both paths.

agent.md (Testing rules) makes the simulator the contract: the same command
driven through ``_dispatch`` and through ``AgentRunner._handle_commands_in_order``
must leave the same observable state. The sibling coercion smokes cover an
unparseable ``time`` and a non-string ``time``, and the real-type smokes cover a
valid ``time_type``. The remaining input class is a *bogus* ``time_type`` (a
model hallucination such as ``"REAL"``/``"someday"``, or a non-string value).
Both paths route it through ``core.agent.command_input.normalize_time_type``, so
the stored row must say ``agent`` on both and no path may crash.

Observations are the stored alarm rows and the count of assistant outcomes —
never banner wording or rendered result text.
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
        endpoint_mgr=None,  # command handling never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _stored(services: dict, agent_id: str) -> list[tuple[str, str]]:
    """Only the two columns this command writes — never ids or timestamps."""
    return [
        (a["time_type"], a["message"])
        for a in services["alarm_svc"].list_alarms(agent_id)
    ]


def _assistant_success_count(services: dict, agent_id: str) -> int:
    count = 0
    for row in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if row.role != "assistant":
            continue
        try:
            if json.loads(row.content).get("success") is True:
                count += 1
        except (ValueError, TypeError):
            pass
    return count


def _drive(services: dict, agent_id: str, path: str, time_type) -> bool:
    """Drive the command on one path; return True if the dispatch crashed."""
    payload = {"command": "set_alarm", "time": FUTURE,
               "message": "probe", "time_type": time_type}
    try:
        if path == "sim":
            dispatch(services, agent_id, payload)
        else:
            agent = services["agent_mgr"].get_agent(agent_id)
            _runner(services)._handle_commands_in_order(
                json.dumps(payload), agent, agent_id)
    except Exception:
        return True
    return False


@pytest.mark.parametrize("bad_type", [
    "bogus", "REAL", "someday", "", None, 5, ["agent"],
], ids=["word", "uppercase", "alias", "empty", "null", "int", "list"])
def test_bogus_time_type_same_stored_row_on_both_paths(bad_type) -> None:
    """A hallucinated time_type becomes the default ``agent`` row on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"tt-{path}")
                crashed = _drive(services, aid, path, bad_type)
                observed[path] = (
                    crashed,
                    _stored(services, aid),
                    _assistant_success_count(services, aid),
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (False, [("agent", "probe")], 1)
        finally:
            stop_services(services)


def test_valid_real_time_type_is_not_normalized_away() -> None:
    """Control: a genuine ``real`` time_type survives on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"tt-real-{path}")
                assert _drive(services, aid, path, "real") is False
                observed[path] = _stored(services, aid)
            assert observed["sim"] == observed["run"] == [("real", "probe")]
        finally:
            stop_services(services)
