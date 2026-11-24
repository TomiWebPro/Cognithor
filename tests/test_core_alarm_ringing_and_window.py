"""core/time alarm delivery and core context-window rendering smokes.

The sibling files check alarm progression at the service layer and the context
window tab's *stored* params. This file closes two uncovered observable ends of
the same contract:

* the production ``AgentRunner.run`` turn delivers a freshly fired alarm's data
  (its message and id) into the prompt it actually sends and the context it
  saves, and does not repeat the full alarm block on the next unacknowledged
  turn (issues #076/#082),
* ``ContextWindowHandler.generate_interface`` renders the budget data it is
  given — token counts, computed usage percentage, optional tab label and the
  non-positive-budget branch.

Only data we supplied or derived is asserted; no fixed prose or wording.
"""

from __future__ import annotations

import datetime as dt
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.agent.runner import AgentRunner
from core.context_window.handler import ContextWindowHandler
from log_service import DbLogHandler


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
    """EndpointManager stand-in: returns a fixed reply, records the prompt."""

    tracker = None

    def __init__(self) -> None:
        self.last_content = ""

    def chat(self, messages, **kwargs):
        self.last_content = messages[0].content
        return "ok", None

    def record_run(self, **kwargs) -> None:
        pass


def _runner(services: dict, endpoint: _CaptureEndpoint) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=endpoint,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def test_runner_delivers_fresh_alarm_data_into_prompt_and_saved_context() -> None:
    """The first turn after an alarm fires shows its message and id to the agent."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            now = time_svc.now()
            alarm_id = alarms.set_alarm(
                agent_id, (now + dt.timedelta(seconds=2)).isoformat(),
                message="RING-MARKER",
            )
            assert alarm_id
            # Advance the agent clock; let run() itself detect the fresh alarm.
            time_svc.set_config(
                agent_epoch=(now + dt.timedelta(seconds=5)).isoformat())

            endpoint = _CaptureEndpoint()
            _runner(services, endpoint).run(agent_id)

            delivered = endpoint.last_content
            assert delivered
            assert "RING-MARKER" in delivered
            assert alarm_id in delivered

            saved_row = services["svc"].query_one(
                "SELECT last_context FROM agents WHERE agent_id = ?", (agent_id,)
            )
            saved = saved_row["last_context"] or ""
            assert "RING-MARKER" in saved
            assert alarm_id in saved

            # A second, still-unacknowledged turn stays bounded: the alarm's id
            # remains discoverable, but its full message is not re-prepended.
            second = _CaptureEndpoint()
            _runner(services, second).run(agent_id)
            assert alarm_id in second.last_content
            assert "RING-MARKER" not in second.last_content
        finally:
            stop_services(services)


def test_context_window_interface_renders_budget_data() -> None:
    """Rendered CW text carries the supplied counts, derived usage and label."""
    handler = ContextWindowHandler()

    full = handler.generate_interface(
        {"used_tokens": 1024, "max_tokens": 4096}, tab_label="Budget")
    assert "1,024" in full
    assert "4,096" in full
    assert "25.0%" in full
    assert "Budget" in full

    # A non-positive budget reports zero usage instead of dividing by zero.
    unbounded = handler.generate_interface(
        {"used_tokens": 50, "max_tokens": 0})
    assert "0.0%" in unbounded
    assert "50" in unbounded

    defaults = handler.generate_interface({})
    assert "4,096" in defaults
    assert "0.0%" in defaults
