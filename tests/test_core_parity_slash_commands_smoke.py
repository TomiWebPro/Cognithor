"""Smoke: leading-slash names on the remaining dispatch commands.

The frozen core recognizes only unslashed command names on both paths. Sibling
smokes already cover /wait, /set_alarm, /create_note, /config and a few aliases;
this file observes the rest of the command set (/execute, /open, /close,
/wait_until and the note/diary/acknowledge family). A slash-prefixed name must
leave the *same domain state* through ``_dispatch`` and ``AgentRunner`` and must
not mutate the seeded world on either path.

Observations are state we set — tab ids, notes, alarms, diary rows — never the
wording of a rendered interface or an "Unknown command" past action (that trace
drift is tracked as #110 in a sibling file).
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

APP = "list_directory"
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


def _seed(services: dict, aid: str) -> None:
    """Build a small observable world each slash command could disturb."""
    install_app(services, aid, APP)
    services["app_tab_mgr"].open_app(aid, APP, tab_label="seed", params={"path": "/tmp"})
    services["notes_manager"].create_note(aid, title="seed", content="body")
    services["diary_svc"].append_diary(aid, "seed")
    services["alarm_svc"].set_alarm(aid, FUTURE, message="seed")
    # Both production run() and _dispatch call advance_turn each turn; the bare
    # _handle_commands_in_order helper does not. Apply it to both seeded worlds
    # so the only difference left is the slash command under observation.
    services["app_tab_mgr"].advance_turn(
        aid, notes_manager=services["notes_manager"])


def _domain_state(services: dict, aid: str) -> dict:
    notes = services["notes_manager"].list_notes(aid)
    return {
        "tabs": sorted(t.app_id for t in services["app_tab_mgr"].list_open_apps(aid)
                       if not t.is_persistent),
        "notes": [(n["title"], n["content"]) for n in notes],
        "diary": len(services["diary_svc"].list_entries(aid)),
        "alarms": len(services["alarm_svc"].list_alarms(aid)),
    }


@pytest.mark.parametrize("command", [
    "/execute", "/run", "/open", "/open_app", "/close", "/close_tab",
    "/wait_until", "/edit_note", "/delete_note", "/reset_note_lifetime",
    "/list_diary", "/acknowledge_alarm",
])
def test_slash_command_leaves_same_domain_state(command: str) -> None:
    """A slash-prefixed name is inert and agrees across both dispatch paths."""
    payloads = {
        "command": command,
        "app_id": APP,
        "action": {"path": "/tmp"},
        "params": {"path": "/tmp"},
        "tab_id": "seed-tab",
        "time": FUTURE,
        "content": "changed",
        "title": "changed",
        "note_id": "seed-note",
        "alarm_id": "seed-alarm",
        "max_interactions": 3,
    }
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"slash-{command}-{path}").agent_id
                _seed(services, aid)
                before = _domain_state(services, aid)
                _drive(services, aid, path, payloads)
                observed[path] = (before, _domain_state(services, aid))
            assert observed["sim"] == observed["run"]
            for before, after in observed.values():
                assert before == after  # neither path accepted the slash name
        finally:
            stop_services(services)


def test_slash_command_malformed_payload_stays_clean() -> None:
    """A slash name with a malformed payload leaves identical state on both paths."""
    payload = {"command": "/execute", "app_id": APP, "action": "not-a-dict"}
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"slash-bad-{path}").agent_id
                _seed(services, aid)
                _drive(services, aid, path, payload)
                observed[path] = _domain_state(services, aid)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
