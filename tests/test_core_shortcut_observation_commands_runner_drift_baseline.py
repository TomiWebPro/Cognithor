"""Shared shortcut observation commands execute in the simulator but leak into past actions in the runner (#280).

``agent.md`` Testing rule 3 makes the simulator the contract: the same turn
must consume the same command input on both dispatch paths. The shared
normalizer (``core/agent/command_input.py:29-48``) advertises six
observation/REPL shortcut keys and rewrites them to canonical commands on both
paths (``runner.py:339-340``, ``simulator.py:479-480``). The simulator then
executes ``context``/``tabs``/``apps``/``help`` fully
(``simulator.py:526-562``, ``:1049-1085``), but the runner's ``recognized`` set
omits those commands (``runner.py:316-322``) and skips the block at
``runner.py:342-344``. The raw JSON survives in ``response`` and ``run()``
records it verbatim as a free-form assistant past action
(``runner.py:190-195``), so a rehearsing human sees a real observation while
the live agent silently corrupts its rolling history (open issue #280).

These are observation smokes: structural facts only (result/command shape and
whether a raw command block is persisted), never rendered wording, ids or
timestamps. The drift is pinned as a KNOWN BASELINE so either contract choice
in the suggested fix can flip the runner assertion to parity.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

# shortcut key -> (simulator result type, command tag); both are consumed by
# the shared normalizer into canonical commands the runner does not recognize.
SHORTCUTS = {
    "list_tabs": ("result", "tabs"),
    "context": ("context", None),
}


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


@pytest.mark.parametrize("key,expected", SHORTCUTS.items())
def test_simulator_executes_the_shortcut_and_consumes_the_block(key, expected) -> None:
    """Control: the simulator emits a command result and never echoes the raw key."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            turn = '{"' + key + '":1}'
            results = dispatch(services, aid, turn)
            rtype, rcommand = expected

            hits = [r for r in results if r.get("type") == rtype
                    and (rcommand is None or r.get("command") == rcommand)]
            assert len(hits) == 1
            # The user echo may be summarized in history, but the raw shortcut
            # block is never re-recorded verbatim as an assistant action.
            assistant = [r.content for r in
                         services["past_actions_svc"].get_recent_actions(aid, 50)
                         if r.role == "assistant"]
            assert not [c for c in assistant if turn in c]
        finally:
            stop_services(services)


@pytest.mark.parametrize("key,expected", SHORTCUTS.items())
def test_runner_leaks_the_raw_shortcut_block_as_an_assistant_action(key, expected) -> None:
    """KNOWN BASELINE (#280): the runner consumes nothing and records the raw block.

    ``_handle_commands_in_order`` normalizes the shortcut but drops the command
    because it is not in ``recognized``, leaving the block in ``response``.
    Replicating ``run()``'s residual recording (runner.py:190-195) shows the
    verbatim shortcut text in ``__past_actions__``. Entering the command on both
    paths (or making it inert on both) must flip this to parity.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            turn = '{"' + key + '":1}'
            agent = services["agent_mgr"].get_agent(aid)
            response, _wait, visible, result_only = \
                _runner(services)._handle_commands_in_order(turn, agent, aid)

            # The block survives untouched and is not surfaced as a result.
            assert turn in response
            assert result_only is False
            rtype, rcommand = expected
            assert not [r for r in visible if r.get("type") == rtype
                        and (rcommand is None or r.get("command") == rcommand)]

            if response and response.strip() and not result_only:
                services["past_actions_svc"].record_action(
                    aid, "assistant", response, summary="response",
                    time_svc=services.get("time_svc"))
            assistant = [r.content for r in
                         services["past_actions_svc"].get_recent_actions(aid, 50)
                         if r.role == "assistant"]
            assert turn in assistant  # exactly the raw block the sim never keeps
        finally:
            stop_services(services)
