"""Unmarked regression guards for the now-fixed note/diary coercion drifts.

agent.md (Testing rules) makes the simulator the contract: the same command
driven through ``_dispatch`` and through ``AgentRunner._handle_commands_in_order``
must leave the same observable state. The coercion drifts (#118 bool/container
content, missing content, non-string note values, and #137 max_interactions)
were fixed on the sim side, but the only guards for them are still marked
``xfail(strict=True)`` in sibling files. A regression of those fixes turns an
XPASS into an XFAIL, which does NOT fail the suite — so the fixes are not
actually protected. These smokes assert the shared behaviour with no xfail
marker, so a future divergence fails loudly.

Observations are stored state only (note/diary rows and their values), never
the wording of a result or a rendered interface.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.command_input import NOTE_MAX_INTERACTIONS_CAP
from core.agent.runner import AgentRunner
from log_service import DbLogHandler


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


def _drive(services: dict, agent_id: str, path: str, payload: dict) -> None:
    if path == "sim":
        dispatch(services, agent_id, payload)
    else:
        agent = services["agent_mgr"].get_agent(agent_id)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, agent_id)


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _both(services: dict, name: str, payload: dict) -> dict:
    """Drive one payload on both paths against clean agents -> observed state."""
    observed = {}
    for path in ("sim", "run"):
        aid = _fresh_agent(services, f"{name}-{path}")
        _drive(services, aid, path, payload)
        observed[path] = aid
    return observed


def _diary_contents(services: dict, agent_id: str) -> list[str]:
    return [e.content for e in services["diary_svc"].list_entries(agent_id)]


@pytest.mark.parametrize("content, expected", [(True, "True"), (False, "False")])
def test_write_diary_bool_content_coerced_on_both_paths(content, expected) -> None:
    """#118: a bool content is str-coerced identically, not bound as 1/0."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = _both(services, "diary-bool", {"command": "write_diary", "content": content})
            assert _diary_contents(services, seen["sim"]) == [expected]
            assert _diary_contents(services, seen["sim"]) == _diary_contents(services, seen["run"])
        finally:
            stop_services(services)


@pytest.mark.parametrize("content", [{"a": 1}, ["x"], 12345])
def test_write_diary_nonstring_content_same_state(content) -> None:
    """#118: a container/number content stores the same string, no crash."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = _both(services, "diary-raw", {"command": "write_diary", "content": content})
            assert _diary_contents(services, seen["sim"]) == [str(content)]
            assert _diary_contents(services, seen["sim"]) == _diary_contents(services, seen["run"])
        finally:
            stop_services(services)


def test_write_diary_missing_content_records_no_entry_on_both_paths() -> None:
    """#118: an absent content is skipped entirely on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = _both(services, "diary-missing", {"command": "write_diary"})
            assert _diary_contents(services, seen["sim"]) == []
            assert _diary_contents(services, seen["sim"]) == _diary_contents(services, seen["run"])
        finally:
            stop_services(services)


def test_create_note_nonstring_values_coerced_on_both_paths() -> None:
    """#118: non-string title/content are str-coerced into identical rows."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            payload = {
                "command": "create_note", "title": 42, "content": ["a", "b"],
            }
            seen = _both(services, "note-cast", payload)
            rows = {}
            for path, aid in seen.items():
                notes = services["notes_manager"].list_notes(aid)
                rows[path] = [(n["title"], n["content"]) for n in notes]
            assert rows["sim"] == rows["run"] == [("42", "['a', 'b']")]
        finally:
            stop_services(services)


def test_edit_note_nonstring_content_coerced_on_both_paths() -> None:
    """#118: a non-string edit_note body is stored as the same string."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"edit-cast-{path}")
                note_id = services["notes_manager"].create_note(aid, "T", "orig", 3)
                _drive(services, aid, path, {
                    "command": "edit_note", "note_id": note_id, "content": ["a", "b"],
                })
                observed[path] = services["notes_manager"].get_note(note_id, aid)["content"]
            assert observed["sim"] == observed["run"] == "['a', 'b']"
        finally:
            stop_services(services)


@pytest.mark.parametrize("raw, expected", [
    (None, NOTE_MAX_INTERACTIONS_CAP), (7.9, 7), ("abc", NOTE_MAX_INTERACTIONS_CAP),
])
def test_create_note_max_interactions_coerced_on_both_paths(raw, expected) -> None:
    """#137: a malformed max_interactions int-coerces with the same fallback."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            payload = {
                "command": "create_note", "title": "T", "content": "C",
                "max_interactions": raw,
            }
            seen = _both(services, "note-bound", payload)
            bounds = {}
            for path, aid in seen.items():
                notes = services["notes_manager"].list_notes(aid)
                bounds[path] = [n["max_interactions"] for n in notes]
            assert bounds["sim"] == bounds["run"] == [expected]
        finally:
            stop_services(services)
