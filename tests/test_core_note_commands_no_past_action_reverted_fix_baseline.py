"""Note commands leave one compact cause row on both dispatch paths (#493).

``create_note``, ``edit_note``, ``reset_note_lifetime`` and ``delete_note``
mutate the agent's persistent notes and tab world. Each now records one compact
``__past_actions__`` row, on the runner via ``_record_note_outcome`` and
likewise on the simulator. The file keeps its original name.

Observation smokes (agent.md rule 1: observe, don't assert wording): the
helper's call sites, then all four commands on the simulator and one on the
runner, READING ``__past_actions__``.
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


def test_note_outcome_helper_is_called_for_all_four_mutations() -> None:
    """#493: create, edit, reset and delete each go through the helper."""
    assert "def _record_note_outcome(" in RUNNER_SRC
    for action in ("created", "updated", "extended", "deleted"):
        assert f'self._record_note_outcome(agent_id, "{action}"' in RUNNER_SRC


def test_simulator_note_mutations_and_diary_each_leave_a_cause_row() -> None:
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


def test_runner_create_note_consumes_the_block_and_records_one_row() -> None:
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
