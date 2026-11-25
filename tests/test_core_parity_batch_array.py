"""Batch JSON-array parity for the four owned core commands.

The sibling parity files drive the structured object, full runner turn,
embedded free-form text and bare-concatenated-JSON shapes. None of them drives
the *batch array* shape the human uses when submitting several commands in one
interaction: ``_dispatch`` takes the dedicated ``items = parsed if isinstance(parsed, list)``
branch while ``AgentRunner._handle_commands_in_order`` scans a concatenated
response. agent.md rule 3 requires both to accept the same batch and leave the
same state, so this file closes that gap for the owned cases: set_alarm
message clamp, missing-time past-action handling, canonical command names
(with frozen core, slashes are inert on both paths) and note/diary coercion.

Assertions are on state we supplied (stored alarm/note/diary rows, presence of a
clean error outcome) — never on the wording of a result. The open #155 drift is
observed per path, not papered over.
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


def _drive(services: dict, agent_id: str, path: str, commands: list[dict]):
    """Submit one batch on each path: sim takes the array, runner concatenated JSON."""
    if path == "sim":
        return dispatch(services, agent_id, commands)
    agent = services["agent_mgr"].get_agent(agent_id)
    raw = "".join(json.dumps(c) for c in commands)
    return _runner(services)._handle_commands_in_order(raw, agent, agent_id)


def _alarm_messages(services: dict, agent_id: str) -> list[str]:
    return [a["message"] for a in services["alarm_svc"].list_alarms(agent_id)]


def _note_states(services: dict, agent_id: str) -> list[tuple]:
    return [
        (n["title"], n["content"])
        for n in services["notes_manager"].list_notes(agent_id)
    ]


def _diary_contents(services: dict, agent_id: str) -> list[str]:
    return [e.content for e in services["diary_svc"].list_entries(agent_id)]


def _assistant_errors(services: dict, agent_id: str) -> list[dict]:
    errors = []
    for r in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if r.role != "assistant":
            continue
        try:
            payload = json.loads(r.content)
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict) and "error" in payload:
            errors.append(payload)
    return errors


def test_batch_set_alarm_message_clamp_same_state() -> None:
    """A 700-char message in a batch is stored clamped on both paths."""
    batch = [
        {"command": "set_alarm", "time": FUTURE, "message": "x" * 700},
        {"command": "write_diary", "content": "batch-clamp"},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"batch-clamp-{path}")
                _drive(services, aid, path, batch)
                observed[path] = (
                    [len(m) for m in _alarm_messages(services, aid)],
                    _diary_contents(services, aid),
                )
            assert observed["sim"] == observed["run"] == ([500], ["batch-clamp"])
        finally:
            stop_services(services)


def test_batch_missing_time_keeps_later_commands_on_both_paths() -> None:
    """A missing-time set_alarm is a clean error and does not swallow the rest of the batch.

    No alarm is created either way. #155 is still open: the runner records the
    error as an assistant past action while the simulator surfaces it as a result,
    so only the error's *presence* is asserted — never its wording. The trailing
    create_note proves the error did not short-circuit the batch on either path.
    """
    batch = [
        {"command": "set_alarm"},
        {"command": "create_note", "title": "after-missing", "content": "c"},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"batch-notime-{path}")
                results = _drive(services, aid, path, batch)
                if path == "sim":
                    assert any(
                        r.get("type") == "error"
                        and isinstance(r.get("data"), dict)
                        and "error" in r["data"]
                        for r in results
                    )
                else:
                    assert _assistant_errors(services, aid)
                assert _alarm_messages(services, aid) == []
                assert _note_states(services, aid) == [("after-missing", "c")]
        finally:
            stop_services(services)


def test_batch_note_diary_commands_same_state() -> None:
    """Canonical note/diary commands in a batch reach the same state on both paths.

    Frozen core ignores slash-prefixed names, so the batch uses the recognized
    names; slash inertness is asserted in test_core_parity.py.
    """
    batch = [
        {"command": "create_note", "title": "Batch", "content": "body"},
        {"command": "write_diary", "content": "batch-diary"},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"batch-slash-{path}")
                _drive(services, aid, path, batch)
                observed[path] = (_note_states(services, aid), _diary_contents(services, aid))
            assert observed["sim"] == observed["run"] == (
                [("Batch", "body")], ["batch-diary"],
            )
        finally:
            stop_services(services)


def test_batch_note_diary_param_coercion_same_state() -> None:
    """Omitted note content and numeric diary content in a batch coerce identically."""
    batch = [
        {"command": "create_note", "title": "Coerce"},
        {"command": "write_diary", "content": 12345},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"batch-coerce-{path}")
                _drive(services, aid, path, batch)
                observed[path] = (_note_states(services, aid), _diary_contents(services, aid))
            assert observed["sim"] == observed["run"] == (
                [("Coerce", "")], ["12345"],
            )
        finally:
            stop_services(services)


@pytest.mark.xfail(
    strict=False,
    reason=("#243: the runner splices each consumed block out of a real JSON "
            "array but reattaches the [,] punctuation, leaving a literal '[,]' "
            "free-form assistant past action and response; _dispatch consumes "
            "the whole array as one submission"),
)
def test_real_array_literal_leaves_no_delimiter_residue() -> None:
    """A real JSON-array literal must leave no array punctuation on either path.

    Observation only: count assistant past-action rows containing the [,]
    residue and check the runner's returned response. Every existing case in
    this file drives the runner with concatenated objects, so the advertised
    batch wire form was never exercised. No rendered wording is asserted.
    """
    batch = [
        {"command": "wait", "duration": 1},
        {"command": "wait", "duration": 2},
    ]
    raw = json.dumps(batch)
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"array-residue-{path}")
                response = ""
                if path == "sim":
                    dispatch(services, aid, batch)
                else:
                    agent = services["agent_mgr"].get_agent(aid)
                    response, _, _, _ = _runner(services)._handle_commands_in_order(
                        raw, agent, aid)
                rows = [
                    r.content
                    for r in services["past_actions_svc"].get_recent_actions(aid, 50)
                    if r.role == "assistant"
                ]
                observed[path] = (
                    [c for c in rows if "[,]" in c],
                    "[,]" in response,
                )
            assert observed["sim"] == ([], False)
            assert observed["run"] == ([], False)
        finally:
            stop_services(services)
