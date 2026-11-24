"""Parity: non-string ``note_id`` on the three note commands (issue #192).

agent.md (Testing rules) makes the simulator the contract: the same command
driven through ``_dispatch`` and through ``AgentRunner._handle_commands_in_order``
must leave the same observable state. The three note-id commands used to be
the last note/diary coercion hole: the runner str-coerces ``note_id`` before its
lookup while the simulator bound the raw value, so a container value aborted a
human rehearsal that the production agent walked through cleanly. That drift
(#192) is now fixed on the simulator side; these are unmarked regression guards
so a future regression fails the suite instead of silently XPASSing.

Observations are state we set — note rows (title/content/max_interactions) and
whether a path raised — never the wording of an error or a rendered tab.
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

# (command, extra params that make the command act on a note)
NOTE_COMMANDS = [
    ("edit_note", {"content": "changed"}),
    ("reset_note_lifetime", {"max_interactions": 3}),
    ("delete_note", {}),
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


def _note_state(services: dict, aid: str) -> list[tuple]:
    rows = services["notes_manager"].list_notes(aid)
    return [(n["title"], n["content"], n["max_interactions"]) for n in rows]


def _drive(services: dict, aid: str, path: str, payload: dict) -> dict:
    """Return (crashed?, note-state) after one command on one path."""
    crashed = False
    try:
        if path == "sim":
            dispatch(services, aid, payload)
        else:
            agent = services["agent_mgr"].get_agent(aid)
            _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)
    except Exception:
        crashed = True
    return {"crashed": crashed, "notes": _note_state(services, aid)}


def test_valid_string_note_id_same_state_on_both_paths() -> None:
    """Control: a real string id mutates the same note rows on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            for command, extra in NOTE_COMMANDS:
                observed = {}
                for path in ("sim", "run"):
                    aid = services["agent_mgr"].create_agent(
                        name=f"noteid-ok-{command}-{path}").agent_id
                    nid = services["notes_manager"].create_note(
                        aid, title="t", content="c", max_interactions=4)
                    before = _note_state(services, aid)
                    after = _drive(services, aid, path, {
                        "command": command, "note_id": nid, **extra,
                    })
                    observed[path] = (before, after)

                assert observed["sim"] == observed["run"], command
                before, after = observed["run"]
                assert after["crashed"] is False
                assert before == [("t", "c", 4)]
                if command == "edit_note":
                    assert after["notes"] == [("t", "changed", 4)]
                elif command == "reset_note_lifetime":
                    assert after["notes"] == [("t", "c", 3)]
                else:
                    assert after["notes"] == []
        finally:
            stop_services(services)


@pytest.mark.parametrize("command,extra", NOTE_COMMANDS, ids=[c for c, _ in NOTE_COMMANDS])
@pytest.mark.parametrize("bad_id", [{"a": 1}, [1, 2], 5, False, None],
                         ids=["dict", "list", "int", "false", "null"])
def test_nonstr_note_id_same_state_on_both_paths(command: str, extra: dict, bad_id) -> None:
    """Regression guard: a malformed id changes no state and crashes neither path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"noteid-bad-{command}-{path}").agent_id
                services["notes_manager"].create_note(
                    aid, title="keep", content="body", max_interactions=4)
                before = _note_state(services, aid)
                observed[path] = (before, _drive(services, aid, path, {
                    "command": command, "note_id": bad_id, **extra,
                }))
            assert observed["sim"] == observed["run"]
            for _before, after in observed.values():
                assert after["crashed"] is False
                assert after["notes"] == [("keep", "body", 4)]
        finally:
            stop_services(services)
