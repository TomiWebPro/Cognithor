"""Parity edges: command shapes the sibling parity smokes do not drive.

agent.md (Testing rules) makes the simulator the contract: the same command
driven through ``_dispatch`` and through ``AgentRunner._handle_commands_in_order``
must leave the same observable state. This file closes four literal gaps in the
named parity areas that existing smokes leave uncovered:

* leading-slash ``/note`` and ``/diary`` (existing slash smokes cover
  ``/wait``, ``/set_alarm``, ``/create_note``, ``/write_diary`` ... but never
  these two bare note/diary names);
* falsy ``create_note`` title/content (only guarded by a stale xfail);
* invalid ``reset_note_lifetime`` bounds (a no-op on both paths);
* an explicit ``message: None`` on ``set_alarm`` (absent from clamp params).

Observations are stored state only (note/diary/alarm rows and parsed outcome
payloads) — never the wording of a rendered interface or error string.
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


def _drive(services: dict, aid: str, path: str, payload: dict) -> None:
    if path == "sim":
        dispatch(services, aid, payload)
    else:
        agent = services["agent_mgr"].get_agent(aid)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _domain_state(services: dict, aid: str) -> tuple:
    """Notes, diary entries and alarms — the state a slash command must not touch."""
    notes = [
        (n["title"], n["content"], n["max_interactions"])
        for n in services["notes_manager"].list_notes(aid)
    ]
    diary = [e.content for e in services["diary_svc"].list_entries(aid)]
    alarms = [
        (a["message"], a["triggered"]) for a in services["alarm_svc"].list_alarms(aid)
    ]
    return notes, diary, alarms


def _outcome_message_lengths(services: dict, aid: str) -> list[int]:
    lengths = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        message = payload.get("message") if isinstance(payload, dict) else None
        if isinstance(message, str):
            lengths.append(len(message))
    return lengths


@pytest.mark.parametrize("command", ["/note", "/diary"])
def test_leading_slash_note_diary_are_inert_on_both_paths(command: str) -> None:
    """``/note``/``/diary`` are not real commands: domain state is untouched."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"slash-{path}")
                # Seed one note, one diary entry and one alarm (high lifetime so
                # per-dispatch note ticks cannot expire it mid-test).
                services["notes_manager"].create_note(aid, "T", "C", 999)
                services["diary_svc"].append_diary(
                    aid, "entry", time_svc=services["time_svc"]
                )
                services["alarm_svc"].set_alarm(aid, FUTURE, message="m")
                before = _domain_state(services, aid)
                _drive(services, aid, path, {"command": command})
                after = _domain_state(services, aid)
                observed[path] = (before, after)
            assert observed["sim"] == observed["run"]
            for before, after in observed.values():
                assert after == before  # slash name changed no domain state
        finally:
            stop_services(services)


@pytest.mark.parametrize("value", [None, 0, False, [], {}])
def test_create_note_falsy_title_content_same_state(value) -> None:
    """Falsy title/content str-coerce to empty strings on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            rows = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"falsy-note-{path}")
                _drive(services, aid, path, {
                    "command": "create_note", "title": value, "content": value,
                })
                rows[path] = [
                    (n["title"], n["content"])
                    for n in services["notes_manager"].list_notes(aid)
                ]
            assert rows["sim"] == rows["run"] == [("", "")]
        finally:
            stop_services(services)


@pytest.mark.parametrize("raw, expected", [("abc", 3), ([], 3), (7.9, 7)])
def test_reset_note_lifetime_invalid_bound_noop_on_both_paths(raw, expected) -> None:
    """A non-int bound is a no-op; a float int-coerces — identically on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            bounds = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"reset-{path}")
                note_id = services["notes_manager"].create_note(aid, "T", "C", 3)
                _drive(services, aid, path, {
                    "command": "reset_note_lifetime",
                    "note_id": note_id,
                    "max_interactions": raw,
                })
                bounds[path] = services["notes_manager"].get_note(note_id, aid)[
                    "max_interactions"
                ]
            assert bounds["sim"] == bounds["run"] == expected
        finally:
            stop_services(services)


def test_set_alarm_message_none_same_stored_and_outcome_state() -> None:
    """An explicit ``message: None`` clamps to the same empty string on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"msg-none-{path}")
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE, "message": None,
                })
                messages = [a["message"] for a in services["alarm_svc"].list_alarms(aid)]
                observed[path] = (messages, _outcome_message_lengths(services, aid))
            assert observed["sim"] == observed["run"] == ([""], [0])
        finally:
            stop_services(services)
