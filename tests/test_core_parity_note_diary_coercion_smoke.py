"""Adjacent note/diary param-coercion inputs the sibling parity smokes miss.

agent.md (Testing rules) makes the simulator the contract: the same command
driven through ``_dispatch`` and through ``AgentRunner._handle_commands_in_order``
must leave the same observable state. The existing coercion smokes cover numeric
and omitted values; this file drives the *adjacent* input values that fall
through those parametrizations: boolean content and non-numeric lifetime bounds.

We compare stored entries / stored bounds and whether a path crashed — never the
wording of a result. Every assertion here exposes an open drift (#118 / #137) and
is xfail with its issue number so a fix flips it to XPASS. The divergences are
also recorded in the testing job's final report; no product code is changed.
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


def _drive(services: dict, agent_id: str, path: str, payload: dict) -> bool:
    """Drive the command on one path; return True if the dispatch crashed."""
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


def _diary_contents(services: dict, agent_id: str) -> list:
    return [e.content for e in services["diary_svc"].list_entries(agent_id)]


def _note_bound(services: dict, note_id: str, agent_id: str):
    row = services["notes_manager"].get_note(note_id, agent_id)
    return row["max_interactions"] if row is not None else None


@pytest.mark.xfail(reason="known drift #118: simulator binds raw bool content (SQLite TEXT -> '1'/'0'); runner str-coerces to 'True'/'False'", strict=False)
@pytest.mark.parametrize("content", [True, False])
def test_write_diary_bool_content_same_stored_entry(content) -> None:
    """Boolean diary content must store the same value on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"diary-bool-{content}-{path}")
                crashed = _drive(services, aid, path, {"command": "write_diary", "content": content})
                observed[path] = (crashed, _diary_contents(services, aid))
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="known drift #118: simulator binds raw bool edit content ('0'); runner str-coerces to 'False'", strict=False)
def test_edit_note_bool_content_same_stored_value() -> None:
    """Boolean edit_note content must store the same note body on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"edit-bool-{path}")
                note_id = services["notes_manager"].create_note(aid, "T", "orig", 3)
                crashed = _drive(services, aid, path, {
                    "command": "edit_note", "note_id": note_id, "content": False,
                })
                observed[path] = (crashed, _note_bound(services, note_id, aid),
                                  services["notes_manager"].get_note(note_id, aid)["content"])
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="known drift #118: raw dict/list/null content crashes the simulator's SQLite bind while the runner coerces / no-ops", strict=False)
@pytest.mark.parametrize("content", [{"a": 1}, ["x"], None])
def test_write_diary_nonstring_content_same_outcome(content) -> None:
    """A non-string content must produce the same crash/no-crash + entry state."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"diary-raw-{path}")
                crashed = _drive(services, aid, path, {"command": "write_diary", "content": content})
                observed[path] = (crashed, len(_diary_contents(services, aid)))
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="known drift #137: simulator stores raw non-numeric max_interactions; runner int-coerces with a fallback", strict=False)
@pytest.mark.parametrize("bound", ["abc", []])
def test_reset_note_lifetime_nonnumeric_same_stored_bound(bound) -> None:
    """A non-numeric lifetime bound must leave the same stored bound on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"reset-bound-{path}")
                note_id = services["notes_manager"].create_note(aid, "T", "orig", 3)
                crashed = _drive(services, aid, path, {
                    "command": "reset_note_lifetime", "note_id": note_id,
                    "max_interactions": bound,
                })
                observed[path] = (crashed, _note_bound(services, note_id, aid))
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
