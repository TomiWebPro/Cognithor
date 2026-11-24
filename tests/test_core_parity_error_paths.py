"""Simulator <-> runner parity for invalid-identifier error outcomes.

agent.md (Testing rules) makes the simulator the contract: the same command
must leave the same observable state through ``_dispatch`` and through
``AgentRunner._handle_commands_in_order``. This file closes the gap for the
invalid/missing-identifier branches of ``acknowledge_alarm`` and the note
commands — cases the sibling parity smokes do not exercise.

Per the rules we compare *outcomes* (did an error get recorded, is the note set
untouched), never the wording of an error message. Known drifts carry their
issue number and are xfail so a fix flips them to XPASS.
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


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see sibling file)."""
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


def _drive(services: dict, agent_id: str, path: str, payload: dict):
    """Return (crashed, assistant_outcomes). A crash is itself an outcome."""
    try:
        if path == "sim":
            dispatch(services, agent_id, payload)
        else:
            agent = services["agent_mgr"].get_agent(agent_id)
            _runner(services)._handle_commands_in_order(json.dumps(payload), agent, agent_id)
    except Exception:
        return True, _outcomes(services, agent_id)
    return False, _outcomes(services, agent_id)


def _outcomes(services: dict, agent_id: str) -> list[dict]:
    rows = services["past_actions_svc"].get_recent_actions(agent_id, 50)
    parsed = []
    for r in rows:
        if r.role != "assistant":
            continue
        try:
            parsed.append(json.loads(r.content))
        except (ValueError, TypeError):
            parsed.append({"raw": r.content})
    return parsed


def _note_titles(services: dict, agent_id: str) -> list[str]:
    return [n["title"] for n in services["notes_manager"].list_notes(agent_id)]


def _has_error(outcomes: list[dict]) -> bool:
    return any("error" in o for o in outcomes)


@pytest.mark.xfail(reason="known drift #139: non-string alarm_id crashes the simulator but coerces cleanly in the runner", strict=False)
def test_acknowledge_nonstring_id_does_not_crash_simulator() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"ack-type-{path}")
                crashed, outcomes = _drive(services, aid, path, {
                    "command": "acknowledge_alarm", "alarm_id": [1, 2],
                })
                observed[path] = (crashed, _has_error(outcomes))
            assert observed["sim"] == observed["run"] == (False, True)
        finally:
            stop_services(services)


def test_acknowledge_falsy_id_records_error_on_both_paths() -> None:
    """A falsy-but-present id must not crash or silently succeed on either path.

    The recorded *wording* differs (issue #156) but that is intentionally not
    asserted here — agent.md forbids wording snapshots; the shared contract is
    that a clean error outcome is observable on both paths.
    """
    for alarm_id in ("", 0):
        with tempfile.TemporaryDirectory() as tmp:
            services, _ = make_services(Path(tmp))
            try:
                observed = {}
                for path in ("sim", "run"):
                    aid = _fresh_agent(services, f"ack-falsy-{path}")
                    _, outcomes = _drive(services, aid, path, {
                        "command": "acknowledge_alarm", "alarm_id": alarm_id,
                    })
                    observed[path] = [o.get("error") is not None for o in outcomes]
                assert observed["sim"] == observed["run"]
            finally:
                stop_services(services)


def test_acknowledge_unknown_id_same_error_state() -> None:
    """Control: a well-formed but unknown id yields the same error on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"ack-ok-{path}")
                _, outcomes = _drive(services, aid, path, {
                    "command": "acknowledge_alarm", "alarm_id": "no-such-alarm",
                })
                observed[path] = _has_error(outcomes)
            assert observed["sim"] == observed["run"] is True
        finally:
            stop_services(services)


@pytest.mark.parametrize("command, extra", [
    ("edit_note", {"content": "hi"}),
    ("delete_note", {}),
    ("reset_note_lifetime", {"max_interactions": 4}),
])
@pytest.mark.xfail(reason="known drift #147: runner silently no-ops unknown note ids while simulator records an error", strict=False)
def test_unknown_note_id_records_error_on_both_paths(command: str, extra: dict) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"note-unk-{path}")
                _, outcomes = _drive(services, aid, path, {
                    "command": command, "note_id": "nonexistent", **extra,
                })
                observed[path] = (_has_error(outcomes), _note_titles(services, aid))
            assert observed["sim"] == observed["run"]
            assert observed["sim"] == (True, [])
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="known drift #147: runner silently no-ops an empty note id while simulator records an error", strict=False)
def test_empty_note_id_records_error_on_both_paths() -> None:
    """The empty-id variant is the same contract as an unknown id."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"note-empty-{path}")
                _, outcomes = _drive(services, aid, path, {
                    "command": "edit_note", "note_id": "", "content": "hi",
                })
                observed[path] = _has_error(outcomes)
            assert observed["sim"] == observed["run"] is True
        finally:
            stop_services(services)


def test_real_note_roundtrips_on_both_paths() -> None:
    """Control: a valid note id still mutates the same state on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"note-real-{path}")
                note_id = services["notes_manager"].create_note(
                    aid, title="Original", content="before",
                )
                _drive(services, aid, path, {
                    "command": "edit_note", "note_id": note_id, "content": "after",
                })
                note = services["notes_manager"].get_note(note_id, aid)
                observed[path] = (note["content"], _has_error(_outcomes(services, aid)))
            assert observed["sim"] == observed["run"] == ("after", False)
        finally:
            stop_services(services)
