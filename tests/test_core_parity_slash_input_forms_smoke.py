"""Smoke: leading-slash command names in batch-array and embedded-prose forms.

agent.md (Testing rules) makes the simulator the contract: `_dispatch` and
`AgentRunner` must accept exactly the same command input and leave the same
state. Sibling smokes pin slash-prefixed names in the *structured object* form;
none drives the two other human-facing shapes — a JSON-array batch and
free-form prose with embedded JSON blocks. Frozen core's `normalize_command`
does not strip leading slashes, so a slash name must be inert through both
paths; a canonical name in the same batch/portion must still work.

Observations are state we seeded (tab ids, notes, diary rows, alarms), never
the wording of a rendered interface or an "Unknown command" trace.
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

FUTURE = "2099-01-01T00:00:00+00:00"
APP = "list_directory"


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


def _seed(services: dict, aid: str) -> None:
    """Build a small world that every slash command below could disturb."""
    install_app(services, aid, APP)
    services["app_tab_mgr"].open_app(aid, APP, tab_label="seed", params={"path": "/tmp"})
    services["notes_manager"].create_note(
        aid, title="seed", content="body", max_interactions=100,
    )
    services["diary_svc"].append_diary(aid, "seed-entry")
    # Both real entry points call advance_turn once per interaction; do it here
    # for each seeded world so the only difference left is the input form.
    services["app_tab_mgr"].advance_turn(aid, notes_manager=services["notes_manager"])


def _domain_state(services: dict, aid: str) -> dict:
    return {
        "tabs": sorted(
            rec.app_id for rec in services["app_tab_mgr"].list_open_apps(aid)
            if not rec.is_persistent
        ),
        "notes": [
            (n["title"], n["content"])
            for n in services["notes_manager"].list_notes(aid)
        ],
        "diary": [e.content for e in services["diary_svc"].list_entries(aid)],
        "alarms": [a["message"] for a in services["alarm_svc"].list_alarms(aid)],
    }


def test_slash_names_in_batch_array_are_inert_on_both_paths() -> None:
    """A slash-led batch leaves the seeded world unchanged on both paths."""
    batch = [
        {"command": "/set_alarm", "time": FUTURE, "message": "slash-marker"},
        {"command": "/create_note", "title": "slash-marker", "content": "slash-marker"},
        {"command": "/write_diary", "content": "slash-marker"},
        {"command": "/execute", "app_id": APP, "action": {"path": "/tmp"}},
        {"command": "/close", "tab_id": "any"},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"slash-batch-{path}").agent_id
                _seed(services, aid)
                before = _domain_state(services, aid)
                if path == "sim":
                    dispatch(services, aid, batch)
                else:
                    agent = services["agent_mgr"].get_agent(aid)
                    _runner(services)._handle_commands_in_order(
                        "".join(json.dumps(item) for item in batch), agent, aid)
                observed[path] = (before, _domain_state(services, aid))
            assert observed["sim"] == observed["run"]
            for before, after in observed.values():
                assert before == after  # neither path accepted a slash name
        finally:
            stop_services(services)


def test_canonical_name_survives_a_slash_led_batch_on_both_paths() -> None:
    """Slash names are inert but a canonical sibling in the same batch is not."""
    batch = [
        {"command": "/create_note", "title": "ignored", "content": "ignored"},
        {"command": "create_note", "title": "kept", "content": "body"},
        {"command": "/write_diary", "content": "ignored"},
        {"command": "write_diary", "content": "kept-entry"},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"slash-mixed-{path}").agent_id
                _seed(services, aid)
                if path == "sim":
                    dispatch(services, aid, batch)
                else:
                    agent = services["agent_mgr"].get_agent(aid)
                    _runner(services)._handle_commands_in_order(
                        "".join(json.dumps(item) for item in batch), agent, aid)
                state = _domain_state(services, aid)
                observed[path] = (state["notes"], state["diary"])
            assert observed["sim"] == observed["run"]
            notes, diary = observed["run"]
            assert notes == [("seed", "body"), ("kept", "body")]
            # Diary is append-only per date, so both writes land in one row;
            # assert the submitted content is present, never the joining format.
            assert len(diary) == 1
            assert "seed-entry" in diary[0] and "kept-entry" in diary[0]
        finally:
            stop_services(services)


def test_slash_names_in_embedded_prose_are_inert_on_both_paths() -> None:
    """Free-form text with slash-led JSON blocks leaves the world unchanged."""
    raw = (
        "Please consider "
        + json.dumps({"command": "/set_alarm", "time": FUTURE, "message": "slash-marker"})
        + " and "
        + json.dumps({"command": "/create_note", "title": "slash-marker", "content": "x"})
        + " then "
        + json.dumps({"command": "/write_diary", "content": "slash-marker"})
        + "."
    )
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"slash-embedded-{path}").agent_id
                _seed(services, aid)
                before = _domain_state(services, aid)
                if path == "sim":
                    dispatch(services, aid, raw)
                else:
                    agent = services["agent_mgr"].get_agent(aid)
                    _runner(services)._handle_commands_in_order(raw, agent, aid)
                observed[path] = (before, _domain_state(services, aid))
            assert observed["sim"] == observed["run"]
            for before, after in observed.values():
                assert before == after  # neither path accepted a slash name
        finally:
            stop_services(services)
