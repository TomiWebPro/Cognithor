"""Unmarked guards for in-turn result payload shape parity.

agent.md (Testing rules) makes the simulator the contract: a command driven
through ``_dispatch`` and through ``AgentRunner`` must surface the same
observation, not merely leave the same domain state. Older sibling tests still
mark these four result cases ``xfail(strict=False)`` and now XPASS, so a future
regression would not fail the suite. ``test_core_parity_command_results_smoke.py``
only compares command *names*; this file compares the stable result fields too
(ignoring per-run generated ids), so a silently empty or reshaped payload is
caught on either path.

Observations are result payload fields we supplied — never rendered wording.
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
GENERATED_KEYS = frozenset({"alarm_id", "note_id"})

# (label, payload, stable fields both paths must report, generated key expected)
CASES = [
    ("config",
     {"command": "config", "max_past_actions": 8},
     {"status": "updated", "max_past_actions": 8}, frozenset()),
    ("set_alarm",
     {"command": "set_alarm", "time": FUTURE, "message": "m"},
     {"success": True, "time": FUTURE, "message": "m"}, frozenset({"alarm_id"})),
    ("wait",
     {"command": "wait", "duration": 3},
     {"status": "finished_waiting", "duration_seconds": 3.0}, frozenset()),
    ("create_note",
     {"command": "create_note", "title": "t", "content": "c"},
     {"success": True, "type": "notes", "action": "created"},
     frozenset({"note_id"})),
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
        endpoint_mgr=None,  # command handling never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _result_data(services: dict, agent_id: str, path: str, payload: dict) -> list[dict]:
    """In-turn result payloads surfaced by each path for one command."""
    raw = json.dumps(payload)
    if path == "sim":
        results = dispatch(services, agent_id, raw)
        return [r["data"] for r in results if r.get("type") == "result"]
    agent = services["agent_mgr"].get_agent(agent_id)
    _, _, visible, _ = _runner(services)._handle_commands_in_order(raw, agent, agent_id)
    return [r["data"] for r in visible]


@pytest.mark.parametrize(
    "label, payload, expected, generated",
    CASES,
    ids=[c[0] for c in CASES],
)
def test_in_turn_result_payload_shape_matches_on_both_paths(
    label: str, payload: dict, expected: dict, generated: frozenset
) -> None:
    """A command's result is reported with the same fields on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"result-{label}-{path}").agent_id
                if label == "config":
                    services["agent_mgr"].update_agent(
                        aid, agent_can_change_max_past_actions=True)
                data = _result_data(services, aid, path, payload)
                assert len(data) == 1, data
                result = data[0]
                stable = {k: v for k, v in result.items() if k not in GENERATED_KEYS}
                observed[path] = (stable, frozenset(result) & GENERATED_KEYS)
            assert observed["sim"] == observed["run"] == (expected, generated)
        finally:
            stop_services(services)
