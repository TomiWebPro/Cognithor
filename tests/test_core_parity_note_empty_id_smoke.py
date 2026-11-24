"""Smoke: empty-string note_id coercion parity (an open drift).

agent.md (Testing rules) makes the simulator the contract: the same command
driven through ``_dispatch`` and through ``AgentRunner._handle_commands_in_order``
must give the human the same observable outcome. The sibling coercion smokes
cover non-string (dict/list/int) ids and non-numeric lifetimes; the remaining
value class is an explicitly empty id, which the two paths treat differently:

* ``_dispatch`` rejects ``note_id == ""`` with an in-turn error result
  (sim_agent_service/simulator.py:746-818).
* ``AgentRunner`` str-coerces the empty id, finds no note and consumes the block
  silently, surfacing no result (core/agent/runner.py:409-483).

Stored note state is identical (nothing is mutated either way). The divergence
is only in the in-turn outcome the human sees, so the parity assertion is xfail
(strict=False) and the divergence is reported without touching product code.

Observations are parsed result payloads and stored note rows — never wording.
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


def _drive(services: dict, agent_id: str, path: str, payload: dict) -> list[dict]:
    """Drive the command and normalize both paths to a list of result payloads."""
    if path == "sim":
        results = dispatch(services, agent_id, payload)
        return [r.get("data") for r in results
                if r.get("type") in ("result", "error") and isinstance(r.get("data"), dict)]
    agent = services["agent_mgr"].get_agent(agent_id)
    _response, _wait, visible, _only = _runner(services)._handle_commands_in_order(
        json.dumps(payload), agent, agent_id)
    return [v.get("data") for v in visible if isinstance(v.get("data"), dict)]


def _note_state(services: dict, agent_id: str) -> list[tuple]:
    return [(n["title"], n["content"], n["max_interactions"])
            for n in services["notes_manager"].list_notes(agent_id)]


@pytest.mark.parametrize("command", [
    "edit_note", "reset_note_lifetime", "delete_note",
])
def test_empty_note_id_leaves_note_state_unchanged(command: str) -> None:
    """Both paths are inert on stored notes when the id is an empty string."""
    payload = {"command": command, "note_id": "", "content": "changed",
               "max_interactions": 3}
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"emptyid-{command}-{path}").agent_id
                services["notes_manager"].create_note(aid, "T", "orig", 100)
                before = _note_state(services, aid)
                _drive(services, aid, path, payload)
                observed[path] = (before, _note_state(services, aid))
            assert observed["sim"] == observed["run"]
            for before, after in observed.values():
                assert before == after
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="open drift: simulator surfaces an error result for an empty note_id, runner consumes it silently", strict=False)
@pytest.mark.parametrize("command", [
    "edit_note", "reset_note_lifetime", "delete_note",
])
def test_empty_note_id_same_in_turn_outcome(command: str) -> None:
    """The human should see the same in-turn outcome on both paths."""
    payload = {"command": command, "note_id": "", "content": "changed",
               "max_interactions": 3}
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"emptyout-{command}-{path}").agent_id
                services["notes_manager"].create_note(aid, "T", "orig", 100)
                observed[path] = _drive(services, aid, path, payload)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
