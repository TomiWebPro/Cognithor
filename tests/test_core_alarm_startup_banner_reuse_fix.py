"""Regression (#484): startup collects the alarm banner once, not twice.

``collect_alarm_notification`` consumes newly-due alarms (flips them to
``triggered``). ``simulation_main`` used to collect for the startup panel and
``_dispatch`` collected again, so the first rehearsed turn saw only the compact
``[Alarms awaiting acknowledgement: ...]`` reminder and persisted that weaker
world. The startup banner is now handed to the first dispatch (and only the
first); later turns collect normally, matching production's once-per-run
collection.

Observation only: banner markers / message presence and saved context — never
ids or timestamps.
"""

from __future__ import annotations

import json
import logging
import tempfile
import uuid
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.agent.runner import AgentRunner
from core.time.alarm_service import collect_alarm_notification
from log_service import DbLogHandler
from sim_agent_service.simulator import _dispatch

PAST = "2000-01-01T00:00:00+00:00"
MESSAGE = "startup-ring"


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
    def __init__(self) -> None:
        self.tracker = self

    def chat(self, messages, **kwargs):
        return "ok", None

    def record_run(self, **kwargs):
        pass


def _insert_due_alarm(services: dict, aid: str) -> None:
    services["svc"].execute(
        """INSERT INTO agent_alarms
           (id, agent_id, alarm_time, time_type, message, triggered, created_at)
           VALUES (?, ?, ?, 'agent', ?, 0, ?)""",
        (uuid.uuid4().hex[:8], aid, PAST, MESSAGE, "now"),
    )


def _first_context(results: list[dict]) -> str:
    return next(r["content"] for r in results if r.get("type") == "context")


def test_first_dispatch_reuses_the_startup_banner_then_collects_normally() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            _insert_due_alarm(services, aid)

            # Simulator startup panel.
            startup_alarm = collect_alarm_notification(services["alarm_svc"], aid)
            assert "[Alarm Ringing!]" in startup_alarm

            agent = services["agent_mgr"].get_agent(aid)
            first = _dispatch(json.dumps({"command": "context"}), services, aid,
                              agent=agent, alarm_notification=startup_alarm)
            first_ctx = _first_context(first)
            assert "[Alarm Ringing!]" in first_ctx
            assert MESSAGE in first_ctx
            assert "awaiting acknowledgement" not in first_ctx

            saved = services["agent_mgr"].get_agent(aid).last_context or ""
            assert "[Alarm Ringing!]" in saved and MESSAGE in saved

            # A later turn collects on its own and sees the still-unacknowledged
            # alarm as "previous" — the same as production's next run.
            second = _dispatch(json.dumps({"command": "context"}), services, aid,
                               agent=agent)
            second_ctx = _first_context(second)
            assert "[Alarm Ringing!]" not in second_ctx
            assert "awaiting acknowledgement" in second_ctx
        finally:
            stop_services(services)


def test_runner_first_turn_and_reused_banner_agree() -> None:
    """The runner control: one collect produces the full banner in saved state."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            _insert_due_alarm(services, aid)

            runner = AgentRunner(
                app_tab_mgr=services["app_tab_mgr"],
                endpoint_mgr=_StubEndpoint(),
                agent_mgr=services["agent_mgr"],
                past_actions_svc=services.get("past_actions_svc"),
                notes_manager=services.get("notes_manager"),
                diary_svc=services.get("diary_svc"),
                alarm_svc=services.get("alarm_svc"),
                agent_app_mgr=services.get("agent_app_mgr"),
                time_svc=services.get("time_svc"),
            )
            runner.run(aid)
            saved = services["agent_mgr"].get_agent(aid).last_context or ""
            assert "[Alarm Ringing!]" in saved and MESSAGE in saved
            assert "awaiting acknowledgement" not in saved
        finally:
            stop_services(services)


def test_dispatch_without_a_banner_still_collects() -> None:
    """Default callers (no startup panel) keep the one-collect dispatch gate."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            _insert_due_alarm(services, aid)
            agent = services["agent_mgr"].get_agent(aid)
            ctx = _first_context(_dispatch(
                json.dumps({"command": "context"}), services, aid, agent=agent))
            assert "[Alarm Ringing!]" in ctx and MESSAGE in ctx
        finally:
            stop_services(services)
