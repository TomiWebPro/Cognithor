"""Runner <-> simulator parity for non-string ``set_alarm`` messages (#148).

The main parity file now runs this case unmarked after the sim-side fix. This
file is a second regression guard: the same non-string ``message`` driven through
``_dispatch`` and through ``AgentRunner._handle_commands_in_order`` must coerce
to the same stored alarm row, and the #102 length clamp must survive coercion.
The frozen core accepts only unslashed command names on both paths.

Per agent.md we observe state we supplied (stored alarm message and its length),
never the wording of a result.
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


def _drive(services: dict, agent_id: str, path: str, command: dict) -> list[dict] | None:
    """Drive one command on a path; return the sim's structured results or None."""
    if path == "sim":
        return dispatch(services, agent_id, command)
    agent = services["agent_mgr"].get_agent(agent_id)
    _runner(services)._handle_commands_in_order(json.dumps(command), agent, agent_id)
    return None


def _stored_messages(services: dict, agent_id: str) -> list[tuple[int, str]]:
    return [
        (len(a["message"]), a["message"])
        for a in services["alarm_svc"].list_alarms(agent_id)
    ]


@pytest.mark.parametrize("message", [
    {"note": "x"},
    [1, "a"],
    12345,
    False,
    0,
    [],
])
def test_nonstr_message_same_stored_state_both_paths(message) -> None:
    """A non-string message coerces to the same stored row on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"msg-{path}-{type(message).__name__}").agent_id
                results = _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE, "message": message,
                })
                if path == "sim":
                    # The rehearsal path must surface a clean structured result,
                    # not abort on an unsupported SQLite bind (#148).
                    assert any(
                        r.get("type") == "result" and r.get("command") == "set_alarm"
                        for r in (results or [])
                    )
                observed[path] = _stored_messages(services, aid)
            assert observed["sim"] == observed["run"]
            assert len(observed["run"]) == 1
        finally:
            stop_services(services)


def test_long_nonstr_message_stays_clamped_on_both_paths() -> None:
    """The #102 clamp still applies after string coercion, identically.

    The frozen core recognizes only unslashed command names, so the plain name
    is used here (slash form is inert on both paths — see test_core_parity.py).
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"msg-long-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE,
                    "message": {"note": "L" * 700},
                })
                observed[path] = [length for length, _ in _stored_messages(services, aid)]
            assert observed["sim"] == observed["run"] == [500]
        finally:
            stop_services(services)
