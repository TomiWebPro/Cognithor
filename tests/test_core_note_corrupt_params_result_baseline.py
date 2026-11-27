"""Corrupt ``__note__`` tab params split the note commands (#426).

agent.md Testing rule 3 makes the simulator the contract. With one open
``__note__`` tab whose params blob is malformed JSON, ``delete_note`` diverges
in opposite directions between the two command handlers:

* the runner snapshots the tab list and guards the params load
  (``runner.py:551-556``), so it deletes the note and emits a clean
  ``delete_note`` result;
* the simulator loads the same blob unguarded in its tab-close loop
  (``simulator.py:877``), so ``json.JSONDecodeError`` escapes ``_dispatch``
  after the note was already deleted — no result, no context refresh.

The mirror-half of #426 (``edit_note`` / ``reset_note_lifetime``) is currently
masked by open #294: both paths render context after the command, and that
render parses the same corrupt blob unguarded, so the simulator also dies
there. This file pins the one half that is observable in isolation; when #294
lands, the masked half becomes live and its symptom can be recorded beside
this one.

Observations are structural — result presence, note existence and the raised
exception type — never rendered wording, ids or timestamps. No product code is
changed here; these are KNOWN BASELINE smokes.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

import core.app.app_manager as app_manager
from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

BAD_PARAMS = "{not-json"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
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


def _note_with_corrupt_tab(services: dict, aid: str) -> str:
    """Open a real note tab, then corrupt its persisted params blob."""
    note_id = services["notes_manager"].create_note(aid, "T", "body", 3)
    tab_id, _ = services["app_tab_mgr"].open_app(
        aid, "__note__", params={"note_id": note_id}, is_persistent=False)
    services["svc"].execute(
        "UPDATE agent_open_apps SET params = ? WHERE id = ?", (BAD_PARAMS, tab_id))
    return note_id


def test_runner_delete_note_survives_corrupt_tab_params() -> None:
    """Control: production guards the load, deletes the note, emits a result."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            note_id = _note_with_corrupt_tab(services, aid)
            agent = services["agent_mgr"].get_agent(aid)
            payload = json.dumps({"command": "delete_note", "note_id": note_id})

            _resp, _wait, visible, _only = _runner(services)._handle_commands_in_order(
                payload, agent, aid)

            assert any(r.get("command") == "delete_note" for r in visible)
            assert services["notes_manager"].get_note(note_id, aid) is None
        finally:
            stop_services(services)


def test_simulator_delete_note_dies_on_corrupt_tab_params_known_baseline(
        monkeypatch) -> None:
    """KNOWN BASELINE (#426): the simulator's unguarded tab-close loop raises.

    ``advance_turn`` is stubbed out only to isolate the command handler from the
    separate, already-masked #294 turn-boundary crash; the divergence recorded
    here is the command handler's own unguarded params load. A fix that adopts
    the runner's guarded accessor should flip this to a clean ``delete_note``
    result with no raised exception.
    """
    monkeypatch.setattr(
        app_manager.AppTabManager, "advance_turn",
        lambda self, agent_id, **kwargs: None)
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            note_id = _note_with_corrupt_tab(services, aid)

            with pytest.raises(json.JSONDecodeError):
                dispatch(services, aid, {"command": "delete_note", "note_id": note_id})

            # The note was already deleted before the unguarded load killed the
            # dispatch — so the human sees a dead session where production saw
            # a clean success.
            assert services["notes_manager"].get_note(note_id, aid) is None
        finally:
            stop_services(services)
