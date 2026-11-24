"""core/context window build observed through the simulator protocol.

The sibling context files call ``AppTabManager.get_agent_context`` directly.
This one builds the same world the way a human does — the ``context`` command
through ``_dispatch`` — and observes the ``__context_window__`` tab's stored
budget/token params as the world grows. It also checks the anti-bloat contract:
observing the context records a compact acknowledgement, not the full world.

All assertions are on state we control (budget, token counts, stored payload
shape), never on rendered wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from log_service import DbLogHandler

APP = "list_directory"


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


def _context(services: dict, agent_id: str) -> str:
    results = dispatch(services, agent_id, {"command": "context"})
    contexts = [r["content"] for r in results if r.get("type") == "context"]
    assert contexts
    return contexts[0]


def _cw_params(services: dict, agent_id: str) -> dict:
    tabs = [
        t for t in services["app_tab_mgr"].list_open_apps(agent_id)
        if t.app_id == "__context_window__"
    ]
    assert len(tabs) == 1
    return json.loads(tabs[0].params)


def test_context_command_reports_budget_and_growing_world() -> None:
    """The CW tab tracks the configured budget and a fatter world costs more."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        for i in range(40):
            (work / f"file_{i:03d}.txt").write_text("x")

        services, agent_id = make_services(tmp)
        try:
            services["agent_mgr"].update_agent(
                agent_id, show_context_window=True, context_window=300)

            first = _context(services, agent_id)
            baseline = _cw_params(services, agent_id)
            assert first
            assert baseline["max_tokens"] == 300
            assert baseline["used_tokens"] > 0

            install_app(services, agent_id, APP)
            dispatch(services, agent_id, {
                "command": "open", "app_id": APP,
                "params": {"path": str(work)},
            })
            dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"path": str(work)},
            })
            second = _context(services, agent_id)
            grown = _cw_params(services, agent_id)

            assert grown["max_tokens"] == 300
            assert grown["used_tokens"] > baseline["used_tokens"]
            assert len(second) > len(first)
        finally:
            stop_services(services)


def test_context_observation_is_compact_in_past_actions() -> None:
    """Observing the world records a small acknowledgement, not the full text."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            content = _context(services, agent_id)

            records = services["past_actions_svc"].get_recent_actions(agent_id, 50)
            observations = []
            for r in records:
                if r.role != "assistant":
                    continue
                try:
                    payload = json.loads(r.content)
                except (ValueError, TypeError):
                    continue
                if payload.get("command") == "context":
                    observations.append((payload, r.content))

            assert len(observations) == 1
            ack, stored = observations[0]
            assert ack["compact"] is True
            assert ack["chars"] == len(content)
            assert ack["lines"] == content.count("\n") + 1
            assert "content" not in ack          # full world is not echoed back
            assert len(stored) < len(content)    # compact acknowledgement only
        finally:
            stop_services(services)
