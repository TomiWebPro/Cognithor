"""Smoke: residual note/diary param-coercion parity (simulator vs runner).

agent.md (Testing rules) makes the simulator the contract: a command driven
through ``_dispatch`` and through ``AgentRunner._handle_commands_in_order``
must leave the same observable state. Sibling smokes cover the common numeric
and omitted values; this file drives the *residual* values that fall between
those parametrizations: odd ``list_diary`` date types, explicit ``title=None``
vs ``title=""`` on ``edit_note``, non-string ``note_id`` shapes, and float
note/diary payloads.

Observations are stored state (note title/body, diary rows, bounded payload
counts) and whether a path crashed — never the wording of a result or an
error message. No product code is changed; a divergence is reported, not fixed.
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


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _drive_data(services: dict, aid: str, path: str, payload: dict, command: str):
    """Drive one command on one path; return (crashed, result-data-or-None).

    A rejected command has no ``result`` payload of its own on either path, so
    ``data`` is ``None`` in that case. Crashes (e.g. an odd SQLite bind) are
    captured rather than swallowed so the two paths can be compared directly.
    """
    try:
        if path == "sim":
            results = dispatch(services, aid, payload)
            data = None
            for r in results:
                if r.get("type") == "result" and r.get("command") == command:
                    data = r["data"]
                    break
        else:
            agent = services["agent_mgr"].get_agent(aid)
            _, _, visible, _ = _runner(services)._handle_commands_in_order(
                json.dumps(payload), agent, aid)
            data = next((r["data"] for r in visible if r.get("command") == command), None)
    except Exception:
        return (True, None)
    return (False, data)


@pytest.mark.parametrize("date", [
    False, [], {}, "",          # falsy: no date filter
    True, 1.5,                  # truthy scalars bind to SQLite, match nothing
    ["2020-01-01"], {"d": 1},   # truthy containers: raw bind fails on both paths
])
def test_list_diary_odd_date_same_payload(date) -> None:
    """Both paths agree on the bounded list_diary payload for an odd date."""
    observed = {}
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"ldate-{path}")
                services["diary_svc"].append_diary(aid, "seed")
                crashed, data = _drive_data(
                    services, aid, path,
                    {"command": "list_diary", "date": date}, "list_diary")
                summary = None if data is None else (data["total_count"], len(data["entries"]))
                observed[path] = (crashed, summary)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


@pytest.mark.parametrize("title, expected_title", [(None, "T"), ("", "")])
def test_edit_note_title_none_vs_empty_same_stored_note(title, expected_title) -> None:
    """title=None keeps the stored title; title='' clears it, identically.

    Both dispatch paths pass ``title`` through unmodified to
    ``NotesManager.update_note``, which distinguishes the two values.
    """
    observed = {}
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"etitle-{path}")
                note_id = services["notes_manager"].create_note(aid, "T", "orig", 3)
                _drive_data(services, aid, path, {
                    "command": "edit_note", "note_id": note_id,
                    "content": "changed", "title": title,
                }, "edit_note")
                row = services["notes_manager"].get_note(note_id, aid)
                observed[path] = (row["title"], row["content"])
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (expected_title, "changed")
        finally:
            stop_services(services)


@pytest.mark.parametrize("command", ["edit_note", "delete_note", "reset_note_lifetime"])
@pytest.mark.parametrize("note_id", [1.5, 0, True])
def test_odd_note_id_same_stored_state(command, note_id) -> None:
    """A coerced-but-unknown note id mutates nothing on either path."""
    payload = {"command": command, "note_id": note_id,
               "content": "changed", "max_interactions": 5}
    observed = {}
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"nid-{path}")
                seed_id = services["notes_manager"].create_note(aid, "T", "orig", 3)
                crashed, _ = _drive_data(services, aid, path, payload, command)
                row = services["notes_manager"].get_note(seed_id, aid)
                observed[path] = (crashed, row["title"], row["content"], row["max_interactions"])
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (False, "T", "orig", 3)
        finally:
            stop_services(services)


def test_float_note_and_diary_payloads_same_stored_strings() -> None:
    """Float title/content str-coerce to the same stored strings on both paths."""
    observed = {}
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"float-{path}")
                _drive_data(services, aid, path, {
                    "command": "create_note", "title": 1.5, "content": 2.5,
                }, "create_note")
                _drive_data(services, aid, path, {
                    "command": "write_diary", "content": 3.5,
                }, "write_diary")
                notes = [(n["title"], n["content"])
                         for n in services["notes_manager"].list_notes(aid)]
                entries = [e.content for e in services["diary_svc"].list_entries(aid)]
                observed[path] = (notes, entries)
            assert observed["sim"] == observed["run"]
            assert observed["run"] == ([("1.5", "2.5")], ["3.5"])
        finally:
            stop_services(services)
