"""Two consecutive full turns: production ``AgentRunner.run`` vs ``_dispatch``.

Sibling parity smokes drive one turn (often only ``_handle_commands_in_order``)
and compare the state that turn creates. This one protects the cross-turn carry:
the world built by the first turn is the starting world of the second, so a
divergence that only appears once state survives a rebuild — a clamped alarm
message, a coerced note/diary row, a past-action cap change — must still be
invisible to a human stepping through either path.

Turn one covers the owned parity cases (set_alarm clamp, missing-time past-action
recording, a leading-slash command name, note/diary param coercion); turn two
re-enters that world with an app open/execute loop and a clean close error.
Observations are stored state we supplied (alarm/note/diary rows, tab app ids,
outcome shapes) — never rendered wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

APP = "list_directory"
FUTURE = "2099-01-01T00:00:00+00:00"

TURN_ONE = [
    {"command": "set_alarm", "time": FUTURE, "message": "x" * 700},  # clamp
    {"command": "set_alarm"},                                        # missing time
    {"command": "create_note", "title": 42, "content": ["a", "b"]},  # coercion
    {"command": "write_diary", "content": 12345},                    # coercion
    {"command": "/set_alarm", "time": FUTURE, "message": "ignored"},  # inert slash
]

TURN_TWO_TEMPLATE = [
    {"command": "open", "app_id": APP, "params": {"path": "{work}"}},
    {"command": "execute", "app_id": APP, "action": {"path": "{work}"}},
    {"command": "set_alarm", "time": FUTURE, "message": "y" * 501},  # second clamp
    {"command": "write_diary", "content": False},                     # coercion
    {"command": "close", "tab_id": "no-such-tab"},                    # clean error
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


class _Tracker:
    def record_run(self, **kwargs):
        pass


class _ScriptedEndpoint:
    """No live LLM: the model reply is the submitted command batch itself."""

    def __init__(self, response: str):
        self.response = response
        self.tracker = _Tracker()

    def chat(self, *args, **kwargs):
        return self.response, None


def _runner(services: dict, response: str) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=_ScriptedEndpoint(response),
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _raw(commands: list[dict]) -> str:
    return "".join(json.dumps(c) for c in commands)


def _observed(services: dict, aid: str) -> dict:
    mgr = services["app_tab_mgr"]
    return {
        # Store clamped lengths + normalized type, never the message text.
        "alarms": sorted(
            (len(a["message"]), a["time_type"])
            for a in services["alarm_svc"].list_alarms(aid)
        ),
        "notes": sorted(
            (str(n["title"]), str(n["content"]), int(n["max_interactions"]))
            for n in services["notes_manager"].list_notes(aid)
        ),
        "diary": [str(e.content) for e in services["diary_svc"].list_entries(aid)],
        "tabs": sorted(
            t.app_id for t in mgr.list_open_apps(aid) if not t.is_persistent
        ),
    }


def _has_error(observation) -> bool:
    """True when a path surfaced a rejected command, regardless of its channel.

    The simulator wraps open/close failures as ``type=result`` with an
    error-shaped ``data`` while the runner labels the same payload
    ``command="error"`` in ``command_results``; both are observable rejections,
    so this check deliberately ignores the wrapper label and only looks at the
    bounded data we supplied.
    """
    if isinstance(observation, dict):
        observation = observation.get("command_results", [])
    for result in observation:
        data = result.get("data") if isinstance(result, dict) else None
        if isinstance(data, dict) and "error" in data:
            return True
    return False


def test_two_full_turns_leave_same_world_on_both_paths() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        (work / "a.txt").write_text("alpha")
        turn_two = [
            {k: v.replace("{work}", str(work)) if isinstance(v, str) else v
             for k, v in cmd.items()}
            for cmd in TURN_TWO_TEMPLATE
        ]

        services, _ = make_services(tmp)
        try:
            observed = {}
            errors = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"two-turn-{path}").agent_id
                install_app(services, aid, APP)

                if path == "sim":
                    first = dispatch(services, aid, TURN_ONE)
                    second = dispatch(services, aid, turn_two)
                else:
                    first = _runner(services, _raw(TURN_ONE)).run(aid)
                    second = _runner(services, _raw(turn_two)).run(aid)
                errors[path] = (_has_error(first), _has_error(second))

                observed[path] = _observed(services, aid)

            # The simulator is the contract: two rehearsed turns leave exactly
            # the world the production runner leaves after the same two turns.
            assert observed["sim"] == observed["run"]
            assert errors["sim"] == errors["run"]

            world = observed["run"]
            assert world["alarms"] == [(500, "agent"), (500, "agent")]
            assert world["notes"] == [("42", "['a', 'b']", 1000)]
            # Diary appends to today's entry; the two coerced values share it.
            assert len(world["diary"]) == 1
            assert "12345" in world["diary"][0]
            assert "False" in world["diary"][0]
            assert world["tabs"] == ["__note__", APP]
            # Turn one's missing time and turn two's bad tab id are both clean.
            assert errors["run"] == (True, True)
        finally:
            stop_services(services)
