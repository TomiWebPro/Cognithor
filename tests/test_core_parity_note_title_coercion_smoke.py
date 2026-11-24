"""Parity: note/diary param coercion on input values the sibling smokes miss.

agent.md (Testing rules) makes the simulator the contract: the same command
driven through ``_dispatch`` and through ``AgentRunner._handle_commands_in_order``
must leave the same observable state. The existing coercion smokes cover
integer/boolean/omitted *content* and lifetime bounds; this file closes the
adjacent gaps that are still untested:

* a non-string ``title`` on ``create_note`` / ``edit_note`` (only ``content``
  was previously coerced in tests),
* a container (list/dict) ``title``, which the two paths treat differently,
* a float ``write_diary`` content (only int/bool/none were covered).

Observations are stored note/diary rows and crash-vs-no-crash only — never the
wording of a result. The one real drift is xfail with its issue number so a fix
flips it to XPASS; no product code is changed here.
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


def _drive(services: dict, agent_id: str, path: str, payload: dict) -> bool:
    """Drive the command on one path; return True if the path crashed."""
    try:
        if path == "sim":
            dispatch(services, agent_id, payload)
        else:
            agent = services["agent_mgr"].get_agent(agent_id)
            _runner(services)._handle_commands_in_order(json.dumps(payload), agent, agent_id)
    except Exception:
        return True
    return False


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _notes(services: dict, agent_id: str) -> list[tuple]:
    return [(n["title"], n["content"]) for n in
            services["notes_manager"].list_notes(agent_id)]


def _diary_contents(services: dict, agent_id: str) -> list:
    return [e.content for e in services["diary_svc"].list_entries(agent_id)]


def _both_paths(services: dict, name: str, make_payload, observe):
    """Run the same payload factory on both paths and compare observations."""
    observed = {}
    for path in ("sim", "run"):
        aid = _fresh_agent(services, f"{name}-{path}")
        crashed = _drive(services, aid, path, make_payload(aid))
        observed[path] = (crashed, observe(services, aid))
    return observed


def test_create_note_integer_title_same_state() -> None:
    """An integer title stringifies to the same stored note on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = _both_paths(
                services, "create-int-title",
                lambda aid: {"command": "create_note", "title": 123, "content": "body"},
                _notes,
            )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (False, [("123", "body")])
        finally:
            stop_services(services)


def test_edit_note_integer_title_same_state() -> None:
    """An integer edit title updates the same stored row on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"edit-int-title-{path}")
                note_id = services["notes_manager"].create_note(aid, "orig", "origbody", 3)
                crashed = _drive(services, aid, path, {
                    "command": "edit_note", "note_id": note_id,
                    "content": "newbody", "title": 123,
                })
                note = services["notes_manager"].get_note(note_id, aid)
                observed[path] = (crashed, (note["title"], note["content"]))
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (False, ("123", "newbody"))
        finally:
            stop_services(services)


@pytest.mark.parametrize("content", [1.5, 2.0])
def test_write_diary_float_content_same_state(content) -> None:
    """Float diary content coerces to the same stored entry on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = _both_paths(
                services, f"diary-float-{content}",
                lambda aid: {"command": "write_diary", "content": content},
                _diary_contents,
            )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (False, [str(content)])
        finally:
            stop_services(services)


def test_edit_note_container_title_crashes_both_paths() -> None:
    """A list/dict edit title is rejected identically; the note stays unchanged."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"edit-container-title-{path}")
                note_id = services["notes_manager"].create_note(aid, "orig", "origbody", 3)
                crashed = _drive(services, aid, path, {
                    "command": "edit_note", "note_id": note_id,
                    "content": "newbody", "title": ["x"],
                })
                note = services["notes_manager"].get_note(note_id, aid)
                observed[path] = (crashed, (note["title"], note["content"]))
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (True, ("orig", "origbody"))
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="known drift #118: simulator binds raw list/dict title (SQLite error) while runner str-coerces it", strict=False)
@pytest.mark.parametrize("title", [["x"], {"a": 1}])
def test_create_note_container_title_same_state(title) -> None:
    """A container create_note title should leave the same state on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = _both_paths(
                services, f"create-container-title-{type(title).__name__}",
                lambda aid: {"command": "create_note", "title": title, "content": "body"},
                _notes,
            )
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
