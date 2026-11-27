"""Runner silently drops recognized commands when an optional service is absent (#264).

``agent.md`` Testing rule 3 makes the simulator the contract: the same turn
must leave the same observable world on both dispatch paths. Eight commands
(``create_note``, ``edit_note``, ``reset_note_lifetime``, ``delete_note``,
``write_diary``, ``list_diary``, ``set_alarm``, ``acknowledge_alarm``) are
recognized on both paths, but ``AgentRunner`` folds the service-availability
check into the ``elif`` condition. With the backing service absent, the branch
is skipped, ``consumed`` stays False, and the generic gate at
``runner.py:785-795`` leaves the raw command JSON verbatim in ``response`` —
which ``run()`` persists as a free-form assistant past action. The simulator
instead consumes the block and returns one bounded ``error`` result (open
issue #264).

These are observation smokes: structural facts only (result/row shapes and
whether the command block survives in the response), never rendered wording.
The drift is pinned as a KNOWN BASELINE so entering the branches independent
of availability and emitting the shared error can flip the runner assertions
to parity.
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

COMMAND = "create_note"
TURN = json.dumps({"command": COMMAND, "title": "t", "content": "c"})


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


def _runner_without_optional_services(services: dict) -> AgentRunner:
    """Production runner with notes/diary/alarm deliberately unwired."""
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,  # command handling never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=None,
        diary_svc=None,
        alarm_svc=None,
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def test_simulator_consumes_the_command_and_emits_an_error() -> None:
    """Control: the simulator returns one bounded error, no success result."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            no_notes = dict(services)
            no_notes["notes_manager"] = None

            results = dispatch(no_notes, aid, TURN)
            assert len([r for r in results if r.get("type") == "error"]) == 1
            assert not [r for r in results
                        if r.get("type") == "result" and r.get("command") == COMMAND]
        finally:
            stop_services(services)


def test_runner_leaves_the_raw_command_when_the_service_is_absent() -> None:
    """KNOWN BASELINE (#264): the folded guard drops the command silently.

    ``create_note`` is recognized, but ``and self.notes_manager is not None``
    makes the whole branch skip. No error reaches ``visible_results`` and the
    raw JSON block survives in the returned response, which ``run()`` records
    as an assistant past action the simulator never writes. A fix that enters
    the branch independently and emits the shared error must flip both asserts
    to parity.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            agent = services["agent_mgr"].get_agent(aid)
            runner = _runner_without_optional_services(services)

            response, _wait, visible, result_only = \
                runner._handle_commands_in_order(TURN, agent, aid)

            # No bounded error is surfaced on the production path ...
            assert not [r for r in visible if r.get("command") == "error"]
            # ... and the raw command block is left behind as a free-form
            # residual that ``run()`` persists into __past_actions__.
            assert COMMAND in response
            assert '"command"' in response
            assert result_only is False
        finally:
            stop_services(services)
