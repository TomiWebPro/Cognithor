"""Runner <-> simulator parity for command forms the sibling parity files miss.

agent.md makes the simulator the contract: ``_dispatch`` and
``AgentRunner._handle_commands_in_order`` must accept the same command forms and
leave the same observable state. The sibling parity files already cover the four
named behaviours (set_alarm message clamp, missing-time set_alarm, leading-slash
note/alarm commands, note/diary param coercion). This file closes the remaining
*form* gaps:

* leading-slash on ``close`` / ``close_tab`` (slash stripping is shared, but only
  note/alarm/open forms had been driven through both paths),
* an invalid ``wait`` duration (the time-command error surface),
* the set_alarm clamp observed in the structured command outcome (the siblings
  assert only the stored alarm row),
* the ``__note__`` tab label created by note creation.

Assertions are on state/outcome shapes we supplied — never on message wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services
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


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _run(services: dict, agent_id: str, command: dict) -> None:
    agent = services["agent_mgr"].get_agent(agent_id)
    _runner(services)._handle_commands_in_order(json.dumps(command), agent, agent_id)


def _app_tabs(services: dict, agent_id: str, app_id: str) -> list[str]:
    return [
        t.id for t in services["app_tab_mgr"].list_open_apps(agent_id)
        if t.app_id == app_id
    ]


def _assistant_payloads(services: dict, agent_id: str) -> list[dict]:
    payloads = []
    for row in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if row.role != "assistant":
            continue
        try:
            payloads.append(json.loads(row.content))
        except (ValueError, TypeError):
            pass
    return payloads


@pytest.mark.parametrize("slash", ["/close", "/close_tab"])
def test_leading_slash_close_same_tab_state_both_paths(slash: str) -> None:
    """A slash-prefixed close closes the same tab on both dispatch paths."""
    assert check_manifest("list_directory") == []
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                agent_id = _fresh_agent(services, f"slash-close-{path}-{slash}")
                install_app(services, agent_id, "list_directory")
                # Same starting state: open through the simulator contract.
                opened = result_of(dispatch(services, agent_id, {
                    "command": "open", "app_id": "list_directory",
                }), "open")
                assert opened["status"] == "opened"
                tab_id = opened["tab_id"]
                assert _app_tabs(services, agent_id, "list_directory") == [tab_id]

                if path == "sim":
                    result = result_of(dispatch(services, agent_id, {
                        "command": slash, "tab_id": tab_id,
                    }), "close")
                    assert result["status"] == "closed"
                else:
                    _run(services, agent_id, {"command": slash, "tab_id": tab_id})

                observed[path] = _app_tabs(services, agent_id, "list_directory")

            assert observed["sim"] == observed["run"] == []
        finally:
            stop_services(services)


def test_wait_invalid_duration_surfaces_clean_error_both_paths() -> None:
    """A non-positive wait is rejected (no wait) with an observable outcome."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            for path in ("sim", "run"):
                agent_id = _fresh_agent(services, f"bad-wait-{path}")
                if path == "sim":
                    results = dispatch(services, agent_id, {
                        "command": "wait", "duration": 0,
                    })
                    errors = [
                        r["data"] for r in results if r.get("type") == "error"
                        and isinstance(r.get("data"), dict) and "error" in r["data"]
                    ]
                else:
                    _run(services, agent_id, {"command": "wait", "duration": 0})
                    errors = [
                        p for p in _assistant_payloads(services, agent_id)
                        if "error" in p
                    ]
                assert len(errors) == 1
                assert "duration" in errors[0]["error"]
        finally:
            stop_services(services)


def test_set_alarm_message_clamp_in_outcome_both_paths() -> None:
    """A long alarm message is clamped to the shared cap in the outcome payload."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                agent_id = _fresh_agent(services, f"clamp-outcome-{path}")
                if path == "sim":
                    outcome = result_of(dispatch(services, agent_id, {
                        "command": "set_alarm", "time": FUTURE,
                        "message": "x" * 1200,
                    }), "set_alarm")
                    observed[path] = len(outcome["message"])
                else:
                    _run(services, agent_id, {
                        "command": "set_alarm", "time": FUTURE,
                        "message": "x" * 1200,
                    })
                    lengths = [
                        len(p["message"]) for p in _assistant_payloads(services, agent_id)
                        if isinstance(p.get("message"), str)
                    ]
                    assert lengths
                    observed[path] = lengths[-1]

                stored = [
                    len(a["message"]) for a in services["alarm_svc"].list_alarms(agent_id)
                ]
                assert stored == [observed[path]]

            assert observed["sim"] == observed["run"] == 500
        finally:
            stop_services(services)


def test_note_creation_tab_label_same_both_paths() -> None:
    """Creating a note opens a __note__ tab labelled with the note title."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                agent_id = _fresh_agent(services, f"note-label-{path}")
                if path == "sim":
                    dispatch(services, agent_id, {
                        "command": "create_note", "title": "Label", "content": "body",
                    })
                else:
                    _run(services, agent_id, {
                        "command": "create_note", "title": "Label", "content": "body",
                    })
                labels = [
                    t.tab_label for t in services["app_tab_mgr"].list_open_apps(agent_id)
                    if t.app_id == "__note__"
                ]
                notes = [
                    (n["title"], n["content"])
                    for n in services["notes_manager"].list_notes(agent_id)
                ]
                observed[path] = (labels, notes)

            assert observed["sim"] == observed["run"]
            assert observed["sim"] == (["Label"], [("Label", "body")])
        finally:
            stop_services(services)
