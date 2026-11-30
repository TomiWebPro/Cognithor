"""Regression (#250): no diary marker reaches the returned response or history.

Both dispatch paths accept the same mixed prose + embedded diary command, so
neither may persist the runner's internal ``[write_diary result]`` /
``[list_diary result]`` plumbing token. The simulator only ever recorded the
clean structured diary row; the runner used to keep the marker in its returned
``response`` (stripping it only from a local copy) and ``run()`` then persisted
that text as a free-form assistant past action.

Observation only: structural facts (marker absence, one clean diary row), no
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

MIXED_WRITE = ('Here is what I did. '
               '{"command":"write_diary","content":"MARKER-SEED"} done.')
MIXED_LIST = 'Let me check the diary. {"command":"list_diary"} done.'
MARKERS = ("[write_diary result]", "[list_diary result]")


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
    """Returns a fixed assistant text; no provider or network involved."""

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


def _diary_rows(services: dict, aid: str) -> list:
    return [r for r in services["past_actions_svc"].get_recent_actions(aid, 50)
            if getattr(r, "app_id", None) == "__diary__"]


@pytest.mark.parametrize("turn", [MIXED_WRITE, MIXED_LIST])
def test_full_runner_turn_persists_no_marker_row(turn: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid = services["agent_mgr"].create_agent(
                name="diary-marker-fix").agent_id

            result = _runner(services, turn).run(aid)

            assert not any(m in result["response"] for m in MARKERS)
            rows = [r.content for r in
                    services["past_actions_svc"].get_recent_actions(aid, 50)]
            assert not any(m in c for c in rows for m in MARKERS)
            # One clean structured diary outcome, exactly like the simulator.
            assert len(_diary_rows(services, aid)) == 1
        finally:
            stop_services(services)


def test_simulator_and_runner_agree_on_the_diary_row_set() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid = services["agent_mgr"].create_agent(name="diary-marker-sim").agent_id
            dispatch(services, aid, MIXED_WRITE)
            sim_rows = [json.loads(r.content) for r in _diary_rows(services, aid)]

            aid2 = services["agent_mgr"].create_agent(name="diary-marker-run").agent_id
            _runner(services, MIXED_WRITE).run(aid2)
            run_rows = [json.loads(r.content) for r in _diary_rows(services, aid2)]

            assert len(sim_rows) == len(run_rows) == 1
            assert set(sim_rows[0]) == set(run_rows[0])
            assert sim_rows[0].get("type") == run_rows[0].get("type") == "diary"
        finally:
            stop_services(services)
