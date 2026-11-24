"""Smoke: leading-slash command names + note/diary param coercion parity.

The frozen core recognizes only unslashed command names on both dispatch paths.
This file observes that a slash-prefixed name leaves the *same domain state* in
``_dispatch`` and ``AgentRunner`` (neither path mutates alarms/notes/diary/tabs),
and that the note/diary parameter coercions that do work agree across paths.

Still-open drifts keep their assertions under xfail so a fix flips them to
XPASS: the simulator's extra "Unknown command" past action for slash names
(#110 revert), raw non-string note/diary params the runner coerces (#118), and
the empty diary entry the simulator appends when content is absent (#118).

Observations are state we set — stored rows and parsed outcomes — never wording.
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
        endpoint_mgr=None,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, aid: str, path: str, payload: dict):
    if path == "sim":
        return dispatch(services, aid, payload)
    agent = services["agent_mgr"].get_agent(aid)
    return _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def _domain_state(services: dict, aid: str) -> dict:
    """Only state a command is supposed to change (no path-specific log rows)."""
    notes = services["notes_manager"].list_notes(aid)
    return {
        "alarms": len(services["alarm_svc"].list_alarms(aid)),
        "notes": [(n["title"], n["content"], int(n["max_interactions"])) for n in notes],
        "diary": len(services["diary_svc"].list_entries(aid)),
        "tabs": [t.app_id for t in services["app_tab_mgr"].list_open_apps(aid)
                 if not t.is_persistent],
    }


def _assistant_outcomes(services: dict, aid: str) -> list[dict]:
    outcomes = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            outcomes.append(json.loads(row.content))
        except (ValueError, TypeError):
            outcomes.append(row.content)
    return outcomes


def _note_id(services: dict, aid: str) -> str:
    rows = services["notes_manager"].list_notes(aid)
    assert rows, "expected a seeded note"
    return str(rows[0]["id"])


@pytest.mark.parametrize("payload", [
    {"command": "/wait", "duration": 0.01},
    {"command": "/set_alarm", "time": FUTURE, "message": "m"},
    {"command": "/create_note", "title": "S", "content": "c"},
])
def test_leading_slash_same_domain_state(payload: dict) -> None:
    """A slash-prefixed name leaves the same domain state on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"slash-{path}").agent_id
                _drive(services, aid, path, payload)
                observed[path] = _domain_state(services, aid)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="known drift #110 revert: simulator records an 'Unknown command' assistant past action for slash-prefixed names; runner records none", strict=False)
def test_leading_slash_same_recorded_outcome() -> None:
    """The observable past-action trace should agree for a slash-prefixed name."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"slashpa-{path}").agent_id
                _drive(services, aid, path, {"command": "/wait", "duration": 0.01})
                observed[path] = _assistant_outcomes(services, aid)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


@pytest.mark.parametrize("max_int", [None, 7, "7"])
def test_create_note_param_coercion_same_state(max_int) -> None:
    """Optional / string max_interactions yields the same stored note on both."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"mknote-{path}").agent_id
                payload = {"command": "create_note", "title": "T", "content": "body"}
                if max_int is not None:
                    payload["max_interactions"] = max_int
                _drive(services, aid, path, payload)
                observed[path] = _domain_state(services, aid)["notes"]
            assert observed["sim"] == observed["run"]
            assert observed["run"] and observed["run"][0][0] == "T"
        finally:
            stop_services(services)


@pytest.mark.parametrize("max_int", [None, "7"])
def test_reset_note_lifetime_param_coercion_same_state(max_int) -> None:
    """Missing / string max_interactions leaves the same lifetime on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"reset-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "create_note", "title": "T", "content": "body",
                    "max_interactions": 5,
                })
                payload = {"command": "reset_note_lifetime", "note_id": _note_id(services, aid)}
                if max_int is not None:
                    payload["max_interactions"] = max_int
                _drive(services, aid, path, payload)
                observed[path] = _domain_state(services, aid)["notes"]
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="known drift #118: simulator forwards raw non-string edit_note content to SQLite where the runner str-coerces it", strict=False)
def test_edit_note_nonstring_content_same_state() -> None:
    """A dict content should coerce to the same stored note on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"edit-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "create_note", "title": "T", "content": "body",
                    "max_interactions": 5,
                })
                _drive(services, aid, path, {
                    "command": "edit_note", "note_id": _note_id(services, aid),
                    "content": {"a": 1},
                })
                observed[path] = _domain_state(services, aid)["notes"]
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="known drift #118: simulator appends an empty diary entry when content is absent; runner skips it", strict=False)
def test_write_diary_missing_content_same_state() -> None:
    """An absent diary content should leave the same diary on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"diary-{path}").agent_id
                _drive(services, aid, path, {"command": "write_diary"})
                observed[path] = _domain_state(services, aid)["diary"]
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
