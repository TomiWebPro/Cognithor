"""Unmarked guard for the assistant trace left by rejected commands.

agent.md (Testing rules) makes the simulator the contract: the same command
rehearsed in ``_dispatch`` and executed by ``AgentRunner.run`` must rebuild the
same world. The four owned inputs' rejection branches (missing time, missing
note fields, slash-inert names, note/diary coercion) used to leave the raw
command block in the production response and add an extra free-form assistant
row; older tests pin that drift with ``xfail(strict=False)``, which now XPASSes
and therefore no longer protects the fix.

This file observes the *stored assistant trace* — the past actions a human sees
rebuilt in ``__past_actions__`` — after a full runner turn, and compares it to
the simulator path. Assertions are on row count and on the submitted JSON block
being absent, never on error wording.

Note: the in-turn ``error`` result channel is a separate, still-open drift
(issues #229/#239) and is deliberately not asserted here.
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

REJECTED = [
    {"command": "set_alarm"},                                  # missing time
    {"command": "wait"},                                       # missing duration
    {"command": "wait_until"},                                 # missing time
    {"command": "edit_note"},                                  # missing note_id/content
    {"command": "delete_note"},                                # missing note_id
    {"command": "reset_note_lifetime"},                        # missing note_id/max
    {"command": "config"},                                     # missing max_past_actions
    {"command": "write_diary"},                                # missing content
]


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


class _ScriptedEndpoint:
    """Return the submitted command as the model response; no real LLM call."""

    tracker = None

    def __init__(self, response: str):
        self.response = response

    def chat(self, *args, **kwargs):
        return self.response, None

    def record_run(self, **kwargs):
        pass


def _runner(services: dict, response: str) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=_ScriptedEndpoint(response),
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _assistant_trace(services: dict, agent_id: str) -> list[str]:
    """Stored assistant past-action contents, oldest first."""
    rows = services["past_actions_svc"].get_recent_actions(agent_id, 50)
    return [r.content for r in reversed(rows) if r.role == "assistant"]


@pytest.mark.parametrize("payload", REJECTED, ids=lambda p: p["command"])
def test_rejected_command_leaves_the_same_assistant_trace(payload: dict) -> None:
    """A rejected command writes no extra free-form row on either path."""
    raw = json.dumps(payload)
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"rejected-trace-{payload['command']}-{path}").agent_id
                if path == "sim":
                    dispatch(services, aid, raw)
                else:
                    _runner(services, raw).run(aid)
                observed[path] = _assistant_trace(services, aid)
            assert observed["sim"] == observed["run"]
            assert len(observed["run"]) <= 1
            assert all(raw not in content for content in observed["run"])
        finally:
            stop_services(services)
