"""Unmarked guards for note/diary coercion edges still pinned by stale xfails.

agent.md (Testing rules) makes ``sim_agent_service._dispatch`` the contract: a
command driven through it and through ``AgentRunner`` must leave the same
observable state. The sim-side coercion fixes for #118/#137 now XPASS in older
files, but xfail(strict=False) XPASSes do not fail a suite — so those fixes are
not actually protected. Sibling ``test_core_parity_coercion_regression_guard.py``
guards part of them; this file closes the remaining gaps: bool edit content,
non-numeric ``reset_note_lifetime`` bounds, container titles and falsy note
values.

Observations are stored note rows (title/content/interaction bound) only —
never result wording or rendered interface text.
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
    raw = json.dumps(payload)
    if path == "sim":
        dispatch(services, agent_id, raw)
    else:
        agent = services["agent_mgr"].get_agent(agent_id)
        _runner(services)._handle_commands_in_order(raw, agent, agent_id)


def _both(services: dict, name: str, payload: dict) -> dict:
    """Drive one payload on both paths against clean agents -> observed agents."""
    seen = {}
    for path in ("sim", "run"):
        aid = services["agent_mgr"].create_agent(name=f"{name}-{path}").agent_id
        _drive(services, aid, path, payload)
        seen[path] = aid
    return seen


def _note_row(services: dict, note_id: str, agent_id: str) -> tuple:
    note = services["notes_manager"].get_note(note_id, agent_id)
    return (note["title"], note["content"], note["max_interactions"])


@pytest.mark.parametrize("content, expected", [(True, "True"), (False, "False")])
def test_edit_note_bool_content_same_stored_value(content, expected) -> None:
    """#118: a bool body is str-coerced identically, not bound as 1/0."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"edit-bool-{content}-{path}").agent_id
                note_id = services["notes_manager"].create_note(
                    aid, "T", "orig", 3)
                _drive(services, aid, path, {
                    "command": "edit_note", "note_id": note_id, "content": content,
                })
                observed[path] = _note_row(services, note_id, aid)
            assert observed["sim"] == observed["run"] == ("T", expected, 3)
        finally:
            stop_services(services)


@pytest.mark.parametrize("raw", ["abc", None, {"a": 1}])
def test_reset_note_lifetime_nonnumeric_bound_is_a_noop_on_both_paths(raw) -> None:
    """#137: a non-int bound is consumed without changing the stored bound."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"reset-bound-{path}").agent_id
                note_id = services["notes_manager"].create_note(
                    aid, "T", "orig", 4)
                _drive(services, aid, path, {
                    "command": "reset_note_lifetime", "note_id": note_id,
                    "max_interactions": raw,
                })
                observed[path] = _note_row(services, note_id, aid)
            assert observed["sim"] == observed["run"] == ("T", "orig", 4)
        finally:
            stop_services(services)


@pytest.mark.parametrize("title", [["x"], {"a": 1}])
def test_create_note_container_title_same_stored_value(title) -> None:
    """#118: a list/dict title is str-coerced into the same stored row."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = _both(services, "container-title", {
                "command": "create_note", "title": title, "content": "body",
            })
            rows = {}
            for path, aid in seen.items():
                rows[path] = [n["title"] for n in services["notes_manager"].list_notes(aid)]
            assert rows["sim"] == rows["run"] == [str(title)]
        finally:
            stop_services(services)


@pytest.mark.parametrize("title, content", [(0, False), ([], {})])
def test_create_note_falsy_values_store_empty_strings_on_both_paths(title, content) -> None:
    """#118: falsy non-string values coerce to the same empty stored strings."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = _both(services, "falsy-note", {
                "command": "create_note", "title": title, "content": content,
            })
            rows = {}
            for path, aid in seen.items():
                rows[path] = [(n["title"], n["content"])
                              for n in services["notes_manager"].list_notes(aid)]
            assert rows["sim"] == rows["run"] == [("", "")]
        finally:
            stop_services(services)
