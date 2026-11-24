"""Smoke: four named runner/_dispatch parity edges at untested angles.

agent.md (Testing rules) makes the simulator the contract: the same command
driven through ``_dispatch`` and ``AgentRunner._handle_commands_in_order`` must
leave the same observable state. Sibling smokes pin the common clamp/missing-
time, canonical-slash and coercion cases; this file covers four adjacent angles:

* a long *truthy non-string* alarm message (coerce-then-clamp order),
* missing ``set_alarm`` time with the outcome recording now in place (a clean,
  non-xfail counterpart to the older drift test),
* a slash-prefixed command *inside a batch* next to a valid sibling, and
* numeric-string / int params on note and diary commands.

Observations are stored rows and parsed outcome shapes, never rendered wording.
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


def _drive(services: dict, aid: str, path: str, payload) -> None:
    if path == "sim":
        dispatch(services, aid, payload)
    else:
        agent = services["agent_mgr"].get_agent(aid)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def _agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _alarm_messages(services: dict, aid: str) -> list[str]:
    return [a["message"] for a in services["alarm_svc"].list_alarms(aid)]


def _assistant_outcomes(services: dict, aid: str) -> list[dict]:
    """Parsed assistant past actions (user rows are path-specific noise)."""
    outcomes = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            outcomes.append(json.loads(row.content))
        except (ValueError, TypeError):
            outcomes.append(row.content)
    return outcomes


@pytest.mark.parametrize("message", [
    ["x" * 600],            # truthy list: str() adds brackets/quotes, then clamps
    {"k": "y" * 600},       # truthy dict: same coerce-then-clamp order
])
def test_long_truthy_nonstr_message_same_exact_clamp(message) -> None:
    """Coercion happens before the 500-char clamp, identically on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _agent(services, f"long-nonstr-{path}")
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE, "message": message,
                })
                observed[path] = _alarm_messages(services, aid)
            assert observed["sim"] == observed["run"]
            assert observed["run"] == [str(message)[:500]]
        finally:
            stop_services(services)


def test_missing_set_alarm_time_one_error_no_alarm_both_paths() -> None:
    """A missing time records exactly one assistant error and no alarm row."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _agent(services, f"amissing-clean-{path}")
                _drive(services, aid, path, {"command": "set_alarm"})
                observed[path] = (
                    services["alarm_svc"].list_alarms(aid),
                    _assistant_outcomes(services, aid),
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (
                [], [{"error": "time required for set_alarm"}],
            )
        finally:
            stop_services(services)


def test_slash_command_in_batch_leaves_only_sibling_alarm() -> None:
    """A leading-slash command beside a valid one cannot block its sibling."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            payload = [
                {"command": "/set_alarm", "time": FUTURE, "message": "slash"},
                {"command": "set_alarm", "time": FUTURE, "message": "valid"},
            ]
            observed = {}
            for path in ("sim", "run"):
                aid = _agent(services, f"batch-slash-{path}")
                _drive(services, aid, path, payload)
                observed[path] = [
                    (a["message"], a["time_type"])
                    for a in services["alarm_svc"].list_alarms(aid)
                ]
            assert observed["sim"] == observed["run"]
            assert observed["run"] == [("valid", "agent")]
        finally:
            stop_services(services)


def test_note_numeric_string_bound_and_diary_int_content_same_state() -> None:
    """A numeric-string note bound and int diary content coerce identically."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _agent(services, f"coerce-extra-{path}")
                _drive(services, aid, path, {
                    "command": "create_note", "title": "T", "content": "C",
                    "max_interactions": "7",
                })
                _drive(services, aid, path, {"command": "write_diary", "content": 7})
                notes = services["notes_manager"].list_notes(aid)
                assert len(notes) == 1
                observed[path] = (
                    notes[0]["title"], notes[0]["content"],
                    notes[0]["max_interactions"],
                    [e.content for e in services["diary_svc"].list_entries(aid)],
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == ("T", "C", 7, ["7"])
        finally:
            stop_services(services)
