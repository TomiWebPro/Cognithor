"""A rejected command refreshes saved context only on the runner path (#480).

agent.md Testing rule 3 makes the simulator the contract. Both paths record a
rejected ``config`` / ``set_alarm`` as a bounded assistant past action, but only
production follows it with a context rebuild and ``save_agent_context``
(runner.py:222-228 sets ``_last_commands_mutated`` in ``_drop_command_block``).
The simulator's rejection branches append an error result and past action but
never call ``_ctx()`` (simulator.py:700-729, :944-953), and ``_ctx()`` is the
only place that persists saved state (#081). A human rehearsing the refusal
therefore reads a stale ``last_context`` that production would have refreshed
(open issue #480).

These are observation smokes: structural facts only — result kinds and whether
the bounded error payload we submitted is present in the saved snapshot — never
rendered wording, ids or timestamps. The gap is pinned as a KNOWN BASELINE so a
fix that emits ``_ctx()`` in each rejection branch can flip the simulator
assertion to parity.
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

PAYLOAD = {"command": "config", "max_past_actions": 99999}
RAW = json.dumps(PAYLOAD)
MARK = "99999"  # the out-of-range value carried by the bounded error payload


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


class _CaptureEndpoint:
    """Minimal EndpointManager stand-in: the model 'emits' our command."""

    def chat(self, messages, **kwargs):
        return RAW, None

    def record_run(self, **kwargs):
        pass


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=_CaptureEndpoint(),
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _saved_context(services: dict, aid: str) -> str:
    row = services["svc"].query_one(
        "SELECT last_context FROM agents WHERE agent_id = ?", (aid,)
    )
    return (row["last_context"] if row else None) or ""


def test_simulator_rejected_config_refreshes_context() -> None:
    """Parity (#480): the sim refusal emits a refreshed in-turn context.

    The bounded error row is written to past actions, a ``context`` result is
    emitted, and the persisted ``last_context`` includes the new row — so a
    human reading emitted or saved state sees the post-command world, exactly
    like production's end-of-turn rebuild.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            results = dispatch(services, aid, PAYLOAD)

            errors = [r for r in results if r.get("type") == "error"]
            assert len(errors) == 1
            assert any(r.get("type") == "context" for r in results)
            rows = services["past_actions_svc"].get_recent_actions(aid, 50)
            assert any(MARK in (r.content or "") for r in rows)
            assert MARK in _saved_context(services, aid)
        finally:
            stop_services(services)


def test_runner_rejected_config_persists_refreshed_context() -> None:
    """Control: production saves a context that includes the rejection row."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            _runner(services).run(aid)

            rows = services["past_actions_svc"].get_recent_actions(aid, 50)
            assert any(MARK in (r.content or "") for r in rows)
            assert MARK in _saved_context(services, aid)
        finally:
            stop_services(services)
