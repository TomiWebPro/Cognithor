"""note/diary coercion parity: falsy-but-present ``write_diary`` content.

Siblings pin truthy non-string content (int/list/dict) and an absent ``content``
(no-op). This smoke closes the remaining branch: ``content is not None`` still
appends a coerced string for falsy values (0, False, [], {}), and both the
simulator ``_dispatch`` and production ``AgentRunner`` must leave the same
diary rows and outcome shapes.

Observations are stored diary bodies and parseable outcome payload kinds —
never rendered wording or log text. A missing note id is the clean error path:
it changes no note state on either path.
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

FALSY = [
    (0, "0"),
    (False, "False"),
    ([], "[]"),
    ({}, "{}"),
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


def _drive(services: dict, aid: str, path: str, payload) -> None:
    if path == "sim":
        dispatch(services, aid, payload)
    else:
        agent = services["agent_mgr"].get_agent(aid)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def _diary_bodies(services: dict, aid: str) -> list[str]:
    return [e.content for e in services["diary_svc"].list_entries(aid)]


def _assistant_kinds(services: dict, aid: str) -> list[str]:
    """Kinds of parseable assistant outcomes, never their wording or ids."""
    kinds = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            kinds.append("other")
            continue
        kinds.append("error" if "error" in payload else str(payload.get("type", "keys")))
    return kinds


@pytest.mark.parametrize("value, expected", FALSY, ids=["zero", "false", "empty-list", "empty-dict"])
def test_falsy_diary_content_coerces_identically(value, expected) -> None:
    """A falsy-but-present body is stored as the same string on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"diary-falsy-{path}-{expected}").agent_id
                _drive(services, aid, path, {
                    "command": "write_diary", "content": value,
                })
                bodies = _diary_bodies(services, aid)
                assert bodies == [expected]
                assert "diary" in _assistant_kinds(services, aid)
                seen[path] = bodies
            assert seen["sim"] == seen["run"]
        finally:
            stop_services(services)


def test_missing_content_and_unknown_note_id_are_clean_noops() -> None:
    """Absent diary content appends nothing; an unknown note id changes nothing."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"diary-noop-{path}").agent_id
                _drive(services, aid, path, {"command": "write_diary"})
                _drive(services, aid, path, {
                    "command": "edit_note", "note_id": "no-such-note",
                    "content": "forged",
                })
                seen[path] = (
                    _diary_bodies(services, aid),
                    [(n["title"], n["content"])
                     for n in services["notes_manager"].list_notes(aid)],
                )
                assert seen[path] == ([], [])
            assert seen["sim"] == seen["run"]
        finally:
            stop_services(services)
