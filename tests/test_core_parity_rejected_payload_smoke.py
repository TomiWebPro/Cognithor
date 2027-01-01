"""Smoke: rejected/slash commands — stored-state parity vs in-turn result drift.

agent.md (Testing rules) makes the simulator the contract: the same command
driven through ``_dispatch`` and through ``AgentRunner._handle_commands_in_order``
must leave the same world and show the same outcome to a human stepping through.
The sibling parity smokes pin the *stored* state for missing-time commands,
slash names, the alarm-message clamp and note/diary coercion; the seam left
unobserved is the in-turn result payload and the assistant past-action trace.

This file compares structured results/past actions and domain state we supplied
(alarm rows, open app tabs, notes, diary rows) — never rendered wording. Two
known drifts are recorded as non-strict xfails and reported, not fixed:
rejected time commands emit an error result only on the simulator path, and
unknown slash-prefixed commands emit an error result plus a past action only
there (the runner leaves the raw block in the response).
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

FUTURE = "2099-01-01T00:00:00+00:00"
APP = "list_directory"

MISSING_TIME = [
    {"command": "set_alarm"},
    {"command": "set_alarm", "time": ""},
    {"command": "wait_until"},
    {"command": "wait_until", "time": ""},
    {"command": "wait_until", "time": 0},
    {"command": "wait_until", "time": False},
    {"command": "wait_until", "time": []},
    {"command": "wait_until", "time": {}},
]

SLASH = [
    {"command": "/set_alarm", "time": FUTURE, "message": "m"},
    {"command": "/open", "app_id": APP},
    {"command": "/wait", "duration": 1},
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


def _drive(services: dict, agent_id: str, path: str, payload: dict):
    """Return (dispatch_results, runner_visible_results, runner_response)."""
    if path == "sim":
        return dispatch(services, agent_id, payload), [], ""
    agent = services["agent_mgr"].get_agent(agent_id)
    response, _wait, visible, _only = _runner(services)._handle_commands_in_order(
        json.dumps(payload), agent, agent_id)
    return [], visible, response


def _result_shape(results: list[dict], visible: list[dict]):
    """Normalize both paths to (kind, sorted payload keys); drop sim-only context."""
    sim = [
        (r.get("type"), tuple(sorted(
            (r.get("data") if isinstance(r.get("data"), dict) else r).keys())))
        for r in results if r.get("type") in ("result", "error")
    ]
    run = [
        (v.get("command"), tuple(sorted(v.get("data", {}).keys())))
        for v in visible
    ]
    return sim, run


def _assistant_payloads(services: dict, agent_id: str) -> list[dict]:
    payloads = []
    for row in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if row.role != "assistant":
            continue
        try:
            value = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        if isinstance(value, dict):
            payloads.append(value)
    return payloads


def _domain_state(services: dict, agent_id: str):
    mgr = services["app_tab_mgr"]
    return {
        "alarm_messages": [a["message"] for a in services["alarm_svc"].list_alarms(agent_id)],
        "pending": services["alarm_svc"].count_pending_alarms(agent_id),
        "app_tabs": [t.app_id for t in mgr.list_open_apps(agent_id)
                     if not t.app_id.startswith("__")],
        "notes": [n["content"] for n in services["notes_manager"].list_notes(agent_id)],
        "diary": [e["content"] for e in services["diary_svc"].list_entries(agent_id)],
    }


@pytest.mark.parametrize("payload", MISSING_TIME, ids=[
    "set-omitted", "set-empty", "until-omitted", "until-empty",
    "until-zero", "until-false", "until-list", "until-dict",
])
def test_missing_time_same_past_action_and_domain_state(payload: dict) -> None:
    """Both paths record the same error past action and mutate nothing else."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"missing-{path}").agent_id
                _drive(services, aid, path, payload)
                observed[path] = (
                    [p for p in _assistant_payloads(services, aid) if "error" in p],
                    _domain_state(services, aid),
                )
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="drift: simulator.py:911/1008 emit an in-turn error result for missing time; runner.py:549/630 only record the outcome", strict=True)
@pytest.mark.parametrize("payload", MISSING_TIME, ids=[
    "set-omitted", "set-empty", "until-omitted", "until-empty",
    "until-zero", "until-false", "until-list", "until-dict",
])
def test_missing_time_same_in_turn_result(payload: dict) -> None:
    """A human should see the same in-turn result on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"missingres-{path}").agent_id
                results, visible, _response = _drive(services, aid, path, payload)
                observed[path] = _result_shape(results, visible)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


@pytest.mark.parametrize("message", [0, False, [], {}], ids=[
    "zero", "false", "list", "dict",
])
def test_falsy_nonstring_alarm_message_clamps_identically(message) -> None:
    """Falsy non-string messages store/echo an empty clamped string on both paths."""
    payload = {"command": "set_alarm", "time": FUTURE, "message": message}
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"falsymsg-{path}").agent_id
                _drive(services, aid, path, payload)
                outcomes = []
                for p in _assistant_payloads(services, aid):
                    if "alarm_id" in p:
                        p = {k: v for k, v in p.items() if k != "alarm_id"}
                    outcomes.append(p)
                observed[path] = (
                    [a["message"] for a in services["alarm_svc"].list_alarms(aid)],
                    outcomes,
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (
                [""], [{"success": True, "time": FUTURE, "message": ""}],
            )
        finally:
            stop_services(services)


@pytest.mark.parametrize("payload", SLASH, ids=["set_alarm", "open", "wait"])
def test_leading_slash_commands_leave_domain_state_unchanged(payload: dict) -> None:
    """A slash-prefixed name is inert on both paths (no alarm/tab/note/diary write)."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"slash-{path}").agent_id
                install_app(services, aid, APP)
                before = _domain_state(services, aid)
                _drive(services, aid, path, payload)
                observed[path] = (before, _domain_state(services, aid))
            assert observed["sim"] == observed["run"]
            for before, after in observed.values():
                assert before == after
        finally:
            stop_services(services)


@pytest.mark.parametrize("payload", SLASH, ids=["set_alarm", "open", "wait"])
def test_leading_slash_commands_same_in_turn_and_past_action_trace(payload: dict) -> None:
    """Parity (#580): an unrecognized (incl. slash-prefixed) command rejects identically.

    Both paths consume the block, emit the shared ``Unknown command`` error
    in-turn and record the same assistant past-action row — no raw-block
    ``summary="response"`` row survives on either path. The shapes are
    compared path-agnostically: the simulator wraps the shared data as
    ``{"type": "error", "data": ...}`` while the runner wraps the identical
    dict as ``{"command": "error", "data": ...}``.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"slashres-{path}").agent_id
                install_app(services, aid, APP)
                results, visible, _response = _drive(services, aid, path, payload)
                shape_sim, shape_run = _result_shape(results, visible)
                observed[path] = (
                    # Exactly one side carries the in-turn entry per path.
                    shape_sim or shape_run,
                    _assistant_payloads(services, aid),
                )
            assert observed["sim"] == observed["run"]
            kinds, _payloads = observed["sim"]
            assert len(kinds) == 1
            assert kinds[0][0] in ("error",)  # error kind on both paths
            assert set(kinds[0][1]) == {"error", "type", "hint"}  # shared builder keys
        finally:
            stop_services(services)


def test_note_and_diary_param_coercion_same_stored_state() -> None:
    """Numeric note content and a falsy diary date leave identical note/diary state."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"coerce-{path}").agent_id
                note_id = services["notes_manager"].create_note(
                    aid, "original", "original", 100)
                services["diary_svc"].append_diary(
                    aid, "diary-marker", time_svc=services["time_svc"])

                _drive(services, aid, path, {
                    "command": "edit_note", "note_id": note_id,
                    "content": 123, "title": True,
                })
                results, visible, _response = _drive(services, aid, path, {
                    "command": "list_diary", "date": 0,
                })
                data = [r.get("data") for r in results
                        if r.get("command") == "list_diary" and r.get("type") == "result"]
                data += [v.get("data") for v in visible if v.get("command") == "list_diary"]
                assert len(data) == 1
                note = services["notes_manager"].get_note(note_id, aid)
                observed[path] = (
                    (note["title"], note["content"]),
                    [(e["date"], e["content"]) for e in data[0]["entries"]],
                )
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
