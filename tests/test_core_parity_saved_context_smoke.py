"""Runner <-> simulator parity: the saved context after the same command.

Every rebuilt tab-world is persisted through ``AgentManager.save_agent_context``
— it is the world the agent sees on its *next* turn, so it is state the human
must be able to step into. Sibling parity smokes compare domain rows, past
actions and in-turn results; none compares this persisted snapshot. This smoke
drives ``create_note`` through ``_dispatch`` and a full ``AgentRunner.run()``
and reads back what each path saved.

Observations are structural facts about a world we built — the number of
rendered tab sections and the presence of a label we supplied — never the
wording of any rendered interface.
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

LABEL = "SAVEDCTX-PARITY-LABEL"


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


class _CaptureEndpoint:
    """Minimal endpoint so AgentRunner.run() executes a supplied command."""

    def __init__(self, response: str):
        self.response = response
        self.tracker = self

    def chat(self, messages, **kwargs):
        return self.response, None

    def record_run(self, **kwargs):
        pass


def _drive(services: dict, aid: str, path: str) -> None:
    payload = {"command": "create_note", "title": LABEL, "content": "body"}
    if path == "sim":
        dispatch(services, aid, payload)
    else:
        AgentRunner(
            app_tab_mgr=services["app_tab_mgr"],
            endpoint_mgr=_CaptureEndpoint(json.dumps(payload)),
            agent_mgr=services["agent_mgr"],
            past_actions_svc=services.get("past_actions_svc"),
            notes_manager=services.get("notes_manager"),
            diary_svc=services.get("diary_svc"),
            alarm_svc=services.get("alarm_svc"),
            agent_app_mgr=services.get("agent_app_mgr"),
            time_svc=services.get("time_svc"),
        ).run(aid)


def _saved_shape(services: dict, aid: str) -> tuple:
    """Structural view of the persisted world, independent of rendered wording."""
    agent = services["agent_mgr"].get_agent(aid)
    ctx = agent.last_context or ""
    return (ctx.count("[tab "), LABEL in ctx)


def test_create_note_saved_context_shape_same_on_both_paths() -> None:
    """The next-turn world each path persists has the same tab set and label."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"savedctx-{path}").agent_id
                _drive(services, aid, path)
                seen[path] = _saved_shape(services, aid)
            assert seen["sim"] == seen["run"]
            tab_count, label_visible = seen["run"]
            assert tab_count > 0
            assert label_visible is True
        finally:
            stop_services(services)
