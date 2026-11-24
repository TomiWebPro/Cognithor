"""Parity: app-command outcomes stay observable in ``__past_actions__`` (#178).

``core/past_action/past_actions.py`` renders ``summary`` *instead of* the
recorded JSON ``content``. The runner writes a short summary label for denied /
no-handler / open / close outcomes; the simulator writes the full structured
payload with no summary. A human rehearsing a turn therefore sees why a command
failed while the production agent sees only a label on every later turn.

Observations are outcome *shapes* (parsed JSON keys vs a bare label) — never
error wording, ids or timestamps. A non-strict xfail documents the open drift so
a fix flips it to XPASS; the control smoke pins an already-agreeing structured
outcome.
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
APP_CASES = [
    ("no-handler", {"command": "execute", "app_id": "__nope__", "action": {}}),
    ("execute-denied", {"command": "execute", "app_id": "list_directory", "action": {}}),
    ("open-denied", {"command": "open", "app_id": "list_directory", "params": {}}),
    ("close-missing", {"command": "close", "tab_id": "does_not_exist"}),
]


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


def _display_shapes(services: dict, aid: str) -> list[tuple]:
    """What ``__past_actions__`` would render: parsed JSON keys or a label.

    Keys (not values) are used so random alarm ids / timestamps cannot create a
    false divergence. A ``summary`` replaces the payload entirely, so a label
    and a structured payload are deliberately different shapes.
    """
    shapes = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        display = row.summary or row.content
        try:
            payload = json.loads(display)
        except (ValueError, TypeError):
            shapes.append(("label",))
            continue
        if isinstance(payload, dict):
            shapes.append(("json",) + tuple(sorted(payload)))
        else:
            shapes.append(("other",))
    return shapes


def _drive(services: dict, aid: str, path: str, payload: dict) -> list[tuple]:
    if path == "sim":
        dispatch(services, aid, payload)
    else:
        agent = services["agent_mgr"].get_agent(aid)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)
    return _display_shapes(services, aid)


def test_structured_alarm_outcome_same_shape_on_both_paths() -> None:
    """Control: a structured outcome (no summary) renders identically."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"outcome-alarm-{path}").agent_id
                observed[path] = _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE, "message": "m",
                })
            assert observed["sim"] == observed["run"]
            assert observed["run"] == [("json", "alarm_id", "message", "success", "time")]
        finally:
            stop_services(services)


@pytest.mark.parametrize("_name,payload", APP_CASES, ids=[n for n, _ in APP_CASES])
@pytest.mark.xfail(
    strict=False,
    reason=("known drift #178: runner stores a short `summary` for app command "
            "outcomes while the simulator stores the full structured payload, "
            "so __past_actions__ renders different information on each path"),
)
def test_app_command_outcome_same_shape_on_both_paths(_name: str, payload: dict) -> None:
    """An app command's recorded outcome must render the same on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"outcome-{_name}-{path}").agent_id
                observed[path] = _drive(services, aid, path, payload)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
