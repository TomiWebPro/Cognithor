"""A JSON-array batch persists the agent context exactly once (#525).

The simulator intentionally emits a refreshed context panel after every
command so a human can observe the world step by step — but that emission
also persisted ``agents.last_context`` on every call, multiplying full-blob
DB writes by batch length while all but the last snapshot were immediately
overwritten. Production saves only at turn boundaries (pre-LLM, end of
turn). The observation panels are unchanged; only persistence moved to a
single dispatch-tail save of the final world.

Observation smokes: structural facts only (panel count, save count, saved
content), never rendered wording, ids or timestamps. The save is counted by
wrapping ``agent_mgr.save_agent_context``.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from log_service import DbLogHandler

BATCH = json.dumps([
    {"command": "wait", "duration": 0.01},
    {"command": "wait", "duration": 0.02},
    {"command": "config", "max_past_actions": 42},
])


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


def test_batch_emits_per_command_panels_but_saves_once() -> None:
    """Parity (#525): three commands, three panels, one persisted save."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            saves: list[str] = []
            mgr = services["agent_mgr"]
            # `config` is refused unless the agent may change this setting.
            mgr.update_agent(aid, agent_can_change_max_past_actions=True)
            real_save = mgr.save_agent_context

            def _counting_save(agent_id: str, ctx: str) -> None:
                saves.append(ctx)
                return real_save(agent_id, ctx)

            mgr.save_agent_context = _counting_save  # type: ignore[method-assign]
            try:
                results = dispatch(services, aid, BATCH)
            finally:
                mgr.save_agent_context = real_save  # type: ignore[method-assign]

            # Observation semantics unchanged: one context panel per command.
            assert sum(1 for r in results if r.get("type") == "context") == 3
            # ... but the world is persisted exactly once.
            assert len(saves) == 1
            # The saved snapshot is the final world (config outcome present).
            assert "last 42 actions" in (saves[0] or "")
        finally:
            stop_services(services)


def test_single_command_still_persists_its_world() -> None:
    """Parity (#525): the persist-once tail covers the single-command turn too."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            saves: list[str] = []
            mgr = services["agent_mgr"]
            real_save = mgr.save_agent_context

            def _counting_save(agent_id: str, ctx: str) -> None:
                saves.append(ctx)
                return real_save(agent_id, ctx)

            mgr.save_agent_context = _counting_save  # type: ignore[method-assign]
            try:
                results = dispatch(services, aid, {"command": "wait", "duration": 0.01})
            finally:
                mgr.save_agent_context = real_save  # type: ignore[method-assign]

            assert sum(1 for r in results if r.get("type") == "context") == 1
            assert len(saves) == 1
            assert "finished_waiting" in (saves[0] or "")
        finally:
            stop_services(services)
