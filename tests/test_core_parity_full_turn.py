"""Runner-vs-simulator parity driven through the FULL production turn.

The sibling parity files call ``AgentRunner._handle_commands_in_order`` directly.
This file closes the gap at the real entry point: a command the model emits is
handled by ``AgentRunner.run`` (capture endpoint, no live LLM) on one side and by
``_dispatch`` on the other. The same command must leave the same stored state,
and a bad command must surface a clean error on both sides.

The four cases are the ones the department owns: set_alarm message clamp,
missing-time past-action recording, canonical command names (frozen core ignores
slashes on both paths), and note/diary param coercion. Per agent.md we compare state we supplied (alarm/note/diary rows,
presence of an error outcome) — never the wording of a result. The known #155
drift (simulator omits the assistant past action for missing-time set_alarm) is
observed, not papered over: the runner's recorded error is asserted, the
simulator's surfaced error is asserted, and the divergence is documented.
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

    def __init__(self, response: str):
        self.response = response
        self.last_content = None
        self.tracker = self

    def chat(self, messages, **kwargs):
        self.last_content = messages[0].content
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


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _drive(services: dict, agent_id: str, path: str, commands: list[dict]):
    """Run one interaction on each path and return its raw observation."""
    if path == "sim":
        return dispatch(services, agent_id, commands if len(commands) > 1 else commands[0])
    payload = "".join(json.dumps(c) for c in commands)
    return _runner(services, payload).run(agent_id)


def _assistant_payloads(services: dict, agent_id: str) -> list[dict]:
    payloads = []
    for r in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if r.role != "assistant":
            continue
        try:
            payloads.append(json.loads(r.content))
        except (ValueError, TypeError):
            pass
    return payloads


def test_set_alarm_message_clamp_same_state_full_turn() -> None:
    """A 700-char message is stored clamped to 500 on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"full-clamp-{path}")
                _drive(services, aid, path, [{
                    "command": "set_alarm", "time": FUTURE,
                    "message": "x" * 700,
                }])
                observed[path] = [
                    len(a["message"]) for a in services["alarm_svc"].list_alarms(aid)
                ]
            assert observed["sim"] == observed["run"] == [500]
        finally:
            stop_services(services)


def test_note_state_same_full_turn() -> None:
    """A canonical command reaches the same stored note on both paths.

    Frozen core ignores slash prefixes; slash inertness is asserted elsewhere.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"full-note-{path}")
                _drive(services, aid, path, [{
                    "command": "create_note", "title": "Full", "content": "body",
                }])
                observed[path] = [
                    (n["title"], n["content"])
                    for n in services["notes_manager"].list_notes(aid)
                ]
            assert observed["sim"] == observed["run"] == [("Full", "body")]
        finally:
            stop_services(services)


def test_note_diary_param_coercion_same_full_turn() -> None:
    """Omitted note content and numeric diary content coerce identically."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"full-coerce-{path}")
                _drive(services, aid, path, [
                    {"command": "create_note", "title": "Coerce"},
                    {"command": "write_diary", "content": 12345},
                ])
                notes = [
                    (n["title"], n["content"])
                    for n in services["notes_manager"].list_notes(aid)
                ]
                diary = [e.content for e in services["diary_svc"].list_entries(aid)]
                observed[path] = (notes, diary)
            assert observed["sim"] == observed["run"] == (
                [("Coerce", "")], ["12345"],
            )
        finally:
            stop_services(services)


def test_set_alarm_missing_time_surfaces_clean_error_both_paths() -> None:
    """Missing time records a runner error past action and a sim error result.

    No alarm is created on either path. #155 is the open drift: the simulator
    does not (yet) record the assistant past action the runner does, so this
    smoke asserts the error is *observable* on each path without pretending the
    past-action rows already match.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"full-notime-{path}")
                observation = _drive(services, aid, path, [{"command": "set_alarm"}])

                if path == "sim":
                    errors = [
                        r["data"] for r in observation
                        if r.get("type") == "error"
                        and isinstance(r.get("data"), dict)
                        and "error" in r["data"]
                    ]
                    assert errors
                else:
                    errors = [
                        p for p in _assistant_payloads(services, aid)
                        if "error" in p
                    ]
                    assert len(errors) == 1

                assert services["alarm_svc"].list_alarms(aid) == []
        finally:
            stop_services(services)
