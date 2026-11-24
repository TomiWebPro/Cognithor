"""Adjacent runner/simulator parity edges on the four owned command gaps.

agent.md's Testing rules make the simulator the contract: ``_dispatch`` and
``AgentRunner._handle_commands_in_order`` must accept the same command and leave
the same observable state. Sibling smokes cover the canonical inputs; this file
drives the adjacent forms that fall through them: a real-clock alarm whose
message still needs clamping, a rejected set_alarm that carries the optional
fields, a slash-prefixed alarm with an otherwise valid payload, and falsy
note/diary params combined in one turn.

All assertions are on state we supplied (stored alarm/note/diary rows and the
presence of an error outcome) — never on the wording of a rendered result.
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


def _drive(services: dict, agent_id: str, path: str, payload: dict):
    if path == "sim":
        return dispatch(services, agent_id, payload)
    agent = services["agent_mgr"].get_agent(agent_id)
    return _runner(services)._handle_commands_in_order(
        json.dumps(payload), agent, agent_id)


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _alarms(services: dict, agent_id: str) -> list[tuple[str, str]]:
    return [(a["message"], a["time_type"])
            for a in services["alarm_svc"].list_alarms(agent_id)]


def _has_error_outcome(services: dict, agent_id: str) -> bool:
    for row in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict) and "error" in payload:
            return True
    return False


def test_real_type_alarm_clamps_exact_message_on_both_paths() -> None:
    """A real-clock alarm clamps a multibyte message to the same stored value."""
    message = "x" * 480 + "界" * 40  # 520 code points -> clamped to 500
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"real-clamp-{path}")
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE,
                    "time_type": "real", "message": message,
                })
                observed[path] = _alarms(services, aid)
            assert observed["sim"] == observed["run"]
            assert observed["run"] == [(message[:500], "real")]
        finally:
            stop_services(services)


def test_missing_alarm_time_with_optional_fields_same_error_state() -> None:
    """Message/time_type present but time absent -> clean error, no alarm row."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"notime-extras-{path}")
                _drive(services, aid, path, {
                    "command": "set_alarm", "message": "m" * 600,
                    "time_type": "agent",
                })
                observed[path] = (
                    _alarms(services, aid),
                    _has_error_outcome(services, aid),
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == ([], True)
        finally:
            stop_services(services)


def test_slash_alarm_with_valid_payload_leaves_no_state_on_both_paths() -> None:
    """A slash-prefixed name is inert here even with a valid time + long message."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"slash-alarm-{path}")
                _drive(services, aid, path, {
                    "command": "/set_alarm", "time": FUTURE,
                    "message": "y" * 700,
                })
                observed[path] = _alarms(services, aid)
            assert observed["sim"] == observed["run"] == []
        finally:
            stop_services(services)


def test_falsy_note_and_float_diary_params_same_state() -> None:
    """Falsy note params and a float diary body coerce identically in one turn."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"coerce-extras-{path}")
                _drive(services, aid, path, {
                    "command": "create_note", "title": 0, "content": False,
                })
                _drive(services, aid, path, {
                    "command": "write_diary", "content": 12.5,
                })
                observed[path] = (
                    [(n["title"], n["content"])
                     for n in services["notes_manager"].list_notes(aid)],
                    [e.content for e in services["diary_svc"].list_entries(aid)],
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == ([("", "")], ["12.5"])
        finally:
            stop_services(services)
