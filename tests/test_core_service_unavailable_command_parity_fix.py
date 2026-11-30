"""Regression (#264): absent optional services behave identically on both paths.

Eight commands are recognized on both dispatch paths. When the backing
notes/diary/alarm service is not wired, the simulator consumes the block and
returns one bounded ``... not available`` error. The runner used to skip the
whole branch (the availability check was folded into the ``elif``), leave the
raw command JSON in ``response`` and let ``run()`` persist it as a free-form
assistant past action.

Observation only: structural facts (error payload, consumed block, assistant
row count), no wording snapshots.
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

CASES = {
    "create_note": ({"command": "create_note", "title": "t", "content": "c"},
                    "notes", "Notes manager not available"),
    "edit_note": ({"command": "edit_note", "note_id": "n", "content": "c"},
                  "notes", "Notes manager not available"),
    "reset_note_lifetime": ({"command": "reset_note_lifetime", "note_id": "n",
                             "max_interactions": 12},
                            "notes", "Notes manager not available"),
    "delete_note": ({"command": "delete_note", "note_id": "n"},
                    "notes", "Notes manager not available"),
    "write_diary": ({"command": "write_diary", "content": "c"},
                    "diary", "Diary service not available"),
    "list_diary": ({"command": "list_diary"},
                   "diary", "Diary service not available"),
    "set_alarm": ({"command": "set_alarm", "time": "2030-01-01T00:00:00+00:00"},
                  "alarm", "Alarm service not available"),
    "acknowledge_alarm": ({"command": "acknowledge_alarm", "alarm_id": "a"},
                          "alarm", "Alarm service not available"),
}

_SERVICE_KEY = {"notes": "notes_manager", "diary": "diary_svc", "alarm": "alarm_svc"}


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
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
        endpoint_mgr=None,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=None,
        diary_svc=None,
        alarm_svc=None,
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _assistant_rows(services: dict, aid: str) -> list[str]:
    return [r.content for r in
            services["past_actions_svc"].get_recent_actions(aid, 50)
            if r.role == "assistant"]


@pytest.mark.parametrize("name,case", CASES.items())
def test_both_paths_emit_the_same_unavailable_error(name: str, case) -> None:
    payload, service, message = case
    raw = json.dumps(payload)
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()

            sim_services = dict(services)
            sim_services[_SERVICE_KEY[service]] = None
            aid_sim = services["agent_mgr"].create_agent(name=f"sim-{name}").agent_id
            sim_results = dispatch(sim_services, aid_sim, raw)
            sim_errors = [r["data"]["error"] for r in sim_results
                          if r.get("type") == "error"]

            aid_run = services["agent_mgr"].create_agent(name=f"run-{name}").agent_id
            agent = services["agent_mgr"].get_agent(aid_run)
            response, _wait, visible, _only = _runner(services)._handle_commands_in_order(
                raw, agent, aid_run)
            run_errors = [r["data"]["error"] for r in visible
                          if r.get("command") == "error"]

            assert run_errors == sim_errors == [message]
            # The raw block is consumed on the runner path too.
            assert response.strip() == ""
            assert name not in response
            # Assistant-row parity: only acknowledge_alarm records one.
            assert len(_assistant_rows(services, aid_run)) == (
                1 if name == "acknowledge_alarm" else 0)
        finally:
            stop_services(services)
