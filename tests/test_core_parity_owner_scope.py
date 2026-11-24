"""Cross-agent owner-scope parity: a foreign id leaves the same state on both paths.

Issues #144/#145 made note and alarm row accessors owner-scoped, and the sibling
parity smokes cover missing/foreign ids at the service and single-path level.
What was still uncovered: driving a FOREIGN alarm/note id through *both*
dispatch paths and comparing the resulting state (agent.md rule 3 — the
simulator accepts exactly what the runner accepts).

Observations are only state we set: which rows survive, whose tab carries which
agent_id, and whether a known secret stayed out of a render. Past-action text is
summarised to an outcome *shape* (error vs success), never asserted on wording.
The runner silently no-ops unknown/foreign note ids (#147), so note tests compare
the owned row state rather than past-action shapes.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, result_of, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

FUTURE = "2099-01-01T00:00:00+00:00"
SECRET = "owner-only-body"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see sibling files)."""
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


def _drive(services: dict, agent_id: str, path: str, payload: dict):
    if path == "sim":
        return dispatch(services, agent_id, payload)
    agent = services["agent_mgr"].get_agent(agent_id)
    return _runner(services)._handle_commands_in_order(
        json.dumps(payload), agent, agent_id)


def _outcome_shapes(services: dict, agent_id: str) -> list[str]:
    """Shape of assistant outcomes only — never the message text or ids."""
    shapes = []
    for row in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            shapes.append("other")
            continue
        if "error" in payload:
            shapes.append("error")
        elif payload.get("success") is True:
            shapes.append("success")
        elif "status" in payload:
            shapes.append("status:" + str(payload["status"]))
        else:
            shapes.append("keys:" + ",".join(sorted(payload)))
    return shapes


def test_foreign_alarm_acknowledge_leaves_same_state_both_paths() -> None:
    """A cannot acknowledge B's alarm by id on either path; B's row survives."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                owner = _fresh_agent(services, f"scope-alarm-owner-{path}")
                actor = _fresh_agent(services, f"scope-alarm-actor-{path}")
                foreign = services["alarm_svc"].set_alarm(owner, FUTURE, message="m")
                assert foreign

                _drive(services, actor, path, {
                    "command": "acknowledge_alarm", "alarm_id": foreign,
                })

                observed[path] = (
                    len(services["alarm_svc"].list_alarms(owner)),
                    len(services["alarm_svc"].list_alarms(actor)),
                    _outcome_shapes(services, actor),
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (1, 0, ["error"])
        finally:
            stop_services(services)


def test_foreign_note_commands_leave_same_note_state_both_paths() -> None:
    """A cannot edit/extend/delete B's note by id on either path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                owner = _fresh_agent(services, f"scope-note-owner-{path}")
                actor = _fresh_agent(services, f"scope-note-actor-{path}")
                notes = services["notes_manager"]
                note_id = notes.create_note(
                    owner, title="Owner", content=SECRET, max_interactions=3)

                for command in (
                    {"command": "edit_note", "note_id": note_id, "content": "FORGED"},
                    {"command": "reset_note_lifetime", "note_id": note_id,
                     "max_interactions": 99},
                    {"command": "delete_note", "note_id": note_id},
                ):
                    _drive(services, actor, path, command)

                note = notes.get_note(note_id, owner)
                observed[path] = (
                    (note["title"], note["content"], note["max_interactions"]),
                    len(notes.list_notes(actor)),
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (("Owner", SECRET, 3), 0)
        finally:
            stop_services(services)


def test_foreign_note_tab_open_renders_no_body_on_both_paths() -> None:
    """A forged owner_id in an __note__ open must not leak B's body on either path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                owner = _fresh_agent(services, f"scope-tab-owner-{path}")
                actor = _fresh_agent(services, f"scope-tab-actor-{path}")
                note_id = services["notes_manager"].create_note(
                    owner, title="Owner", content=SECRET)

                payload = {
                    "command": "open", "app_id": "__note__",
                    "params": {"note_id": note_id, "agent_id": owner},
                }
                if path == "sim":
                    # The sim rebuilds context after open, which syncs a foreign
                    # note tab away; observe the render returned at that moment.
                    rendered = result_of(dispatch(services, actor, payload),
                                         "open").get("interface") or ""
                else:
                    _drive(services, actor, path, payload)
                    mgr = services["app_tab_mgr"]
                    tabs = [t for t in mgr.list_open_apps(actor)
                            if t.app_id == "__note__"]
                    assert len(tabs) == 1
                    rendered = mgr.refresh_interface(tabs[0].id, agent_id=actor) or ""

                observed[path] = (
                    SECRET not in rendered,
                    len(services["notes_manager"].list_notes(actor)),
                    services["notes_manager"].get_note(note_id, owner) is not None,
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (True, 0, True)
        finally:
            stop_services(services)
