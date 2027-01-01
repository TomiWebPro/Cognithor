"""Regression (#509): embedded-command prose is not persisted as a runner-only row.

For the ordinary model output "prose + embedded command + prose", the simulator
dispatches only the extracted command objects and never writes the prose as an
assistant past action. Production used to keep the head/tail prose in
``response``; ``run()`` then persisted it as an extra ``summary="response"`` row
and returned it to API callers. Both paths now discard the prose once a command
block is consumed and keep only the structured command outcomes.

Observation only: row counts / key sets and absence of the prose tokens, never
rendered wording snapshots.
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

PROSE_HEAD = "Before-the-command"
PROSE_TAIL = "After-the-command"
TURN = f'{PROSE_HEAD} {{"command":"wait","duration":1}} {PROSE_TAIL}'


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


class _StubEndpoint:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.tracker = self

    def chat(self, messages, **kwargs):
        return self.reply, None

    def record_run(self, **kwargs):
        pass


def _runner(services: dict, reply: str) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=_StubEndpoint(reply),
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _assistant_rows(services: dict, aid: str) -> list:
    return [json.loads(r.content) for r in
            services["past_actions_svc"].get_recent_actions(aid, 50)
            if r.role == "assistant"]


def test_full_turn_matches_the_simulator_row_set() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()

            aid_sim = services["agent_mgr"].create_agent(name="sim-prose").agent_id
            dispatch(services, aid_sim, TURN)
            sim_rows = _assistant_rows(services, aid_sim)

            aid_run = services["agent_mgr"].create_agent(name="run-prose").agent_id
            result = _runner(services, TURN).run(aid_run)
            run_rows = _assistant_rows(services, aid_run)

            assert result["response"] == ""
            assert len(sim_rows) == len(run_rows) == 1
            assert sim_rows[0].get("status") == run_rows[0].get("status") == \
                "finished_waiting"
            assert set(sim_rows[0]) == set(run_rows[0])
            rows = [r.content for r in
                    services["past_actions_svc"].get_recent_actions(aid_run, 50)]
            assert not any(PROSE_HEAD in c or PROSE_TAIL in c for c in rows)
        finally:
            stop_services(services)


def test_note_command_records_its_outcome_but_no_prose_row() -> None:
    turn = f'{PROSE_HEAD} {{"command":"create_note","title":"t","content":"c"}} {PROSE_TAIL}'
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid = services["agent_mgr"].create_agent(name="run-prose-note").agent_id
            result = _runner(services, turn).run(aid)
            assert result["response"] == ""
            # One compact note outcome row (#493); the prose is still dropped.
            rows = _assistant_rows(services, aid)
            assert [row.get("type") for row in rows] == ["notes"]
            stored = [r.content for r in
                      services["past_actions_svc"].get_recent_actions(aid, 50)]
            assert not any(PROSE_HEAD in c or PROSE_TAIL in c for c in stored)
        finally:
            stop_services(services)
