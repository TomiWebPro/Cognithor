"""The truncated ``__note__`` tab advertises a recovery command that never existed (#457).

When a note body exceeds the render cap, ``NoteTabHandler.generate_interface``
prints a truncation marker pointing the agent to ``list_notes``. That command
is not in the runner's recognized set, the simulator's embedded-command set, or
the ``SHORTCUTS`` table — it exists only as a Python method and a REST route.
The ``Commands:`` line rendered immediately below the marker never mentions it
either. A human rehearsing in the simulator follows the pointer and gets an
unknown-command error; production silently skips the block. ``list_diary``, the
sibling pointer on ``__diary__``, *is* handled on both paths — the control here.

Observations are structural — command-token presence, result presence and the
runner's result-only flag — never rendered wording, ids or timestamps. Pinned
as a KNOWN BASELINE so a fix (implement the command or correct the pointer)
flips these assertions.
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

POINTER = "list_notes"
CONTROL = "list_diary"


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


def _truncated_note(services: dict, aid: str) -> str:
    """Open a real ``__note__`` tab whose body exceeds the render cap."""
    note_id = services["notes_manager"].create_note(
        aid, "Big", "\n".join(["body"] * 40), 5)
    tab_id, _ = services["app_tab_mgr"].open_app(
        aid, "__note__", tab_label="Big",
        params={"note_id": note_id, "agent_id": aid}, is_persistent=False)
    return tab_id


def test_truncated_tab_points_to_a_command_its_own_commands_line_omits() -> None:
    """KNOWN BASELINE (#457): the marker advertises what the tab never lists."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            tab_id = _truncated_note(services, aid)

            rendered = services["app_tab_mgr"].refresh_interface(
                tab_id, agent_id=aid) or ""
            lines = rendered.splitlines()
            # The recovery pointer exists outside the advertised command line.
            assert any(POINTER in line and "Commands:" not in line for line in lines)
            commands = next(line for line in lines if "Commands:" in line)
            assert POINTER not in commands
        finally:
            stop_services(services)


def test_simulator_rejects_the_pointer_but_accepts_the_diary_sibling() -> None:
    """Control + baseline on the human's rehearsal path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            tab_id = _truncated_note(services, aid)
            params = services["app_tab_mgr"].get_open_app(tab_id)
            note_id = json.loads(params.params)["note_id"]

            rejected = dispatch(services, aid, {
                "command": POINTER, "note_id": note_id})
            assert any(r.get("type") == "error" for r in rejected)

            accepted = dispatch(services, aid, {"command": CONTROL})
            assert any(r.get("command") == CONTROL for r in accepted)
        finally:
            stop_services(services)


def test_runner_surfaces_the_pointer_as_unknown_command() -> None:
    """Parity (#580): production rejects the dead pointer observably.

    The pointer names no recognized command, so the runner consumes the
    block and emits the shared ``Unknown command`` error in-turn instead of
    skipping it silently. ``result_only`` stays False and the diary sibling
    is still consumed and surfaced on the same path.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            tab_id = _truncated_note(services, aid)
            params = services["app_tab_mgr"].get_open_app(tab_id)
            note_id = json.loads(params.params)["note_id"]
            agent = services["agent_mgr"].get_agent(aid)
            runner = _runner(services)

            resp, _wait, visible, result_only = runner._handle_commands_in_order(
                json.dumps({"command": POINTER, "note_id": note_id}), agent, aid)
            assert any(v.get("command") == "error" and POINTER in str(v.get("data", {}).get("error", ""))
                       for v in visible)
            assert result_only is False
            assert POINTER not in resp

            _resp, _wait, visible, result_only = runner._handle_commands_in_order(
                json.dumps({"command": CONTROL}), agent, aid)
            assert result_only is True
            assert any(r.get("command") == CONTROL for r in visible)
        finally:
            stop_services(services)
