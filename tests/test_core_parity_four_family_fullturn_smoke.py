"""Full-turn parity smoke for the four core/simulator command families.

agent.md makes the simulator the contract: the same commands driven through
``AgentRunner.run`` (real entry point, LLM captured) and ``_dispatch`` must
leave the same observable state. Sibling smokes drive each family in isolation
through ``_handle_commands_in_order``; this file closes the integration gap by
running all four families together in one interaction:

* set_alarm message clamp (a 700-char message is stored as 500 chars),
* missing-time past-action recording (one clean error outcome, no alarm row),
* canonical vs leading-slash names (a slash name must not mutate domain state),
* note/diary param coercion (string ``max_interactions`` and a list content).

Observations are stored rows (alarm/note/diary/tab state) and parsed assistant
outcome shapes — never the wording of a rendered result. The known #110 trace
divergence (simulator emits an extra "Unknown command" row for slash names) is
deliberately NOT asserted: only the domain state it must leave behind is.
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


class _CaptureEndpoint:
    """Minimal EndpointManager stand-in: returns a scripted model response."""

    tracker = None

    def __init__(self, response: str):
        self.response = response

    def chat(self, messages, **kwargs):
        return self.response, None

    def record_run(self, **kwargs):
        pass


def _runner(services: dict, response: str) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=_CaptureEndpoint(response),
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, agent_id: str, path: str, commands: list[dict]):
    if path == "sim":
        return dispatch(services, agent_id, commands if len(commands) > 1 else commands[0])
    response = "".join(json.dumps(c) for c in commands)
    return _runner(services, response).run(agent_id)


def _domain_state(services: dict, agent_id: str) -> dict:
    """State the commands under test are supposed to change."""
    return {
        "alarms": [
            (a["message"], a["alarm_time"], a["time_type"])
            for a in services["alarm_svc"].list_alarms(agent_id)
        ],
        "notes": [
            (str(n["title"]), str(n["content"]), int(n["max_interactions"]))
            for n in services["notes_manager"].list_notes(agent_id)
        ],
        "diary": [
            (e.date, str(e.content))
            for e in services["diary_svc"].list_entries(agent_id)
        ],
        "tabs": sorted(
            t.app_id for t in services["app_tab_mgr"].list_open_apps(agent_id)
            if not t.is_persistent
        ),
    }


def _error_outcomes(services: dict, agent_id: str) -> list[str]:
    """Parse assistant past actions that carry a structured error outcome."""
    errors = []
    for row in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict) and "error" in payload:
            errors.append(str(payload["error"]))
    return errors


@pytest.fixture
def both_paths():
    """Yield a helper that runs a command batch on both fresh dispatch paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()

            def observe(label: str, commands: list[dict]) -> dict:
                seen = {}
                for path in ("sim", "run"):
                    agent_id = services["agent_mgr"].create_agent(
                        name=f"{label}-{path}").agent_id
                    _drive(services, agent_id, path, commands)
                    seen[path] = (_domain_state(services, agent_id),
                                  _error_outcomes(services, agent_id))
                return seen

            yield observe
        finally:
            stop_services(services)


def test_combined_four_family_turn_same_domain_state(both_paths) -> None:
    """Clamp + note coercion + diary coercion in one turn agree across paths."""
    seen = both_paths("full-combined", [
        {"command": "set_alarm", "time": FUTURE, "message": "x" * 700},
        {"command": "create_note", "title": "T", "content": "body",
         "max_interactions": "7"},
        {"command": "write_diary", "content": ["a", "b"]},
    ])
    assert seen["sim"] == seen["run"]
    sim_state, sim_errors = seen["sim"]
    assert [len(m) for m, _t, _ty in sim_state["alarms"]] == [500]
    assert sim_state["notes"] == [("T", "body", 7)]
    assert len(sim_state["diary"]) == 1
    assert sim_state["tabs"] == ["__note__"]
    assert sim_errors == []


def test_missing_time_records_one_error_and_no_alarm(both_paths) -> None:
    """A missing-time set_alarm records one clean error outcome on both paths."""
    seen = both_paths("full-missing-time", [
        {"command": "set_alarm", "message": "m"},
    ])
    assert seen["sim"] == seen["run"]
    for state, errors in seen.values():
        assert state["alarms"] == []
        assert len(errors) == 1
        # The error is keyed on the missing parameter, not on a fixed message.
        assert "time" in errors[0]


def test_leading_slash_names_leave_domain_state_unchanged(both_paths) -> None:
    """Slash-prefixed names mutate no alarm/note/diary/tab state on either path."""
    seen = both_paths("full-slash", [
        {"command": "/set_alarm", "time": FUTURE, "message": "m"},
        {"command": "/create_note", "title": "T", "content": "c"},
        {"command": "/write_diary", "content": "d"},
        {"command": "/execute", "app_id": "list_directory"},
    ])
    assert seen["sim"][0] == seen["run"][0]
    for state, _errors in seen.values():
        assert state == {"alarms": [], "notes": [], "diary": [], "tabs": []}
