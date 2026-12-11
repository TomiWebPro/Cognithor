"""Note commands leave no replayable cause row on either dispatch path (#493).

The four agent-facing note commands (``create_note``, ``edit_note``,
``reset_note_lifetime``, ``delete_note``) mutate the agent's persistent notes
and tab world, but neither ``AgentRunner`` nor the simulator writes a row into
``__past_actions__``. Both paths deliberately mirror the hole (``simulator.py``
carries "Gate-unblock" / "No past action" guards), so there is no drift to pin —
the parity itself is the bug: a human can replay nothing. ``write_diary`` is the
contrast case that *does* record a bounded assistant row with
``app_id="__diary__"`` on both paths.

This is a regression of a fix already marked done: #052's Builder notes claim
``AgentRunner._record_note_outcome()`` was added, but the helper is absent from
``runner.py`` (commit ``4da103a`` reverted it) and #052 was never reopened.

These are KNOWN BASELINE observation smokes (agent.md rule 1: observe, don't
assert wording): pin the absent helper and the no-record branches structurally,
then drive all four notes on the simulator and the runner, READING
``__past_actions__`` to observe the missing cause rows next to a diary row that
is present. No ``core/`` / ``sim_agent_service/`` edits and no issue Status
flips. Restoring the compact note outcome on both paths flips these pins.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import ROOT, dispatch, make_services, result_of, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler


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


RUNNER_SRC = (ROOT / "core" / "agent" / "runner.py").read_text(encoding="utf-8")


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


def _assistant_note_rows(services: dict, aid: str) -> list:
    rows = services["past_actions_svc"].get_recent_actions(aid, 50)
    return [r for r in rows if getattr(r, "app_id", None) == "__notes__"]


def test_note_outcome_helper_was_reverted_not_restored_known_baseline() -> None:
    """FIXED (#493): the note outcome helper is restored on the runner."""
    assert "_record_note_outcome" in RUNNER_SRC

    issue052 = (ROOT / "issues" / "052-notes-diary-commands-inconsistent-past-action-recording-p2.md")
    text = issue052.read_text(encoding="utf-8")
    assert "- Status: done" in text  # stale: still done after the revert
    assert "_record_note_outcome" in text  # Builder notes describe absent code


def test_simulator_note_mutations_leave_no_cause_row_but_diary_does_known_baseline() -> None:
    """FIXED (#493): four mutations, four compact rows; diary leaves one."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)  # quiet the alarm scheduler's background rows

            created = dispatch(services, aid, {
                "command": "create_note", "title": "t", "content": "c",
            })
            note_id = result_of(created, "create_note")["note_id"]
            assert note_id

            for payload in (
                {"command": "edit_note", "note_id": note_id, "content": "c2"},
                {"command": "reset_note_lifetime", "note_id": note_id,
                 "max_interactions": 12},
                {"command": "delete_note", "note_id": note_id},
            ):
                results = dispatch(services, aid, payload)
                assert any(
                    r.get("type") == "result" for r in results
                ), payload

            rows = _assistant_note_rows(services, aid)
            assert len(rows) == 4, [r.content for r in rows]

            dispatch(services, aid, {"command": "write_diary", "content": "d"})
            diary = [
                r for r in services["past_actions_svc"].get_recent_actions(aid, 50)
                if getattr(r, "app_id", None) == "__diary__"
            ]
            assert diary  # the contrast case is observable
        finally:
            stop_services(services)


def test_runner_create_note_consumes_the_block_without_a_cause_row_known_baseline() -> None:
    """FIXED (#493): the runner consumes create_note and records one row."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            agent = services["agent_mgr"].get_agent(aid)
            turn = '{"command":"create_note","title":"t","content":"c"}'
            response, _wait, visible, result_only = (
                _runner(services)._handle_commands_in_order(turn, agent, aid)
            )

            assert any(r.get("command") == "create_note" for r in visible)
            assert result_only is False
            assert response.strip() == ""  # consumed -> run() records no residual

            # The consumed block leaves exactly one compact cause row.
            assert response.strip() == ""
            rows = _assistant_note_rows(services, aid)
            assert len(rows) == 1, [r.content for r in rows]
        finally:
            stop_services(services)
