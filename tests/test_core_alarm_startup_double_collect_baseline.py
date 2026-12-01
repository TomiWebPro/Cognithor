"""Simulator startup consumes a due alarm before the first dispatch (#484).

agent.md Testing rule 3 makes the simulator the contract. ``collect_alarm_
notification()`` is stateful: ``check_alarms()`` flips newly-due rows to
``triggered = 1`` (core/time/alarm_service.py:152-173). The simulator collects
once to render its startup session panel (simulator.py:1207) and again inside
the first ``_dispatch`` (simulator.py:440), which has no way to receive the
already-collected banner. Production collects exactly once per turn
(runner.py:135) and reuses that full banner for the prompt and both saved
contexts.

So when an alarm is already due at startup, the first dispatched turn sees the
compact ``[Alarms awaiting acknowledgement: …]`` reminder instead of the full
``[Alarm Ringing!]`` block, and ``agent.last_context`` records that downgraded
world — a state the deployed agent never has. This is the third double-collect
site of the #207 class, not covered by #207 (plain-input pass-through), #289
(no-context branches) or #248 (in-turn acknowledge).

Observations are structural — presence of the ringing marker, the due message
and the compact reminder — never ids, exact wording or timestamps. No product
code is changed; the divergence is pinned as a KNOWN BASELINE so a fix that
passes the startup banner into the first dispatch (or renders the panel
non-consumingly) flips it to parity with the runner control.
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
MESSAGE = "ring-me"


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


class _StubEndpoint:
    """Minimal EndpointManager stand-in so run() needs no real provider."""

    def __init__(self) -> None:
        self.tracker = self

    def chat(self, messages, **kwargs):
        return "ok", None

    def record_run(self, **kwargs):
        pass


def _insert_due_alarm(services: dict, aid: str) -> None:
    """Persist an already-due, unfired alarm (legacy alarm / fired between runs)."""
    services["svc"].execute(
        """INSERT INTO agent_alarms
           (id, agent_id, alarm_time, time_type, message, triggered, created_at)
           VALUES (?, ?, ?, 'agent', ?, 0, ?)""",
        (uuid.uuid4().hex[:8], aid, PAST, MESSAGE, "now"),
    )


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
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


def test_simulator_startup_banner_is_reused_by_the_first_dispatch() -> None:
    """#484 fixed: the startup banner is passed into the first dispatch.

    ``simulation_main`` collects once for the panel and hands that value to the
    first ``_dispatch``, so the same due alarm is not consumed twice.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            _insert_due_alarm(services, aid)

            # The startup session panel consumes the due alarm with a full banner.
            startup_banner = collect_alarm_notification(services["alarm_svc"], aid)
            assert "[Alarm Ringing!]" in startup_banner
            assert MESSAGE in startup_banner

            # The first submitted command reuses that banner (no second collect).
            agent = services["agent_mgr"].get_agent(aid)
            results = _dispatch(
                json.dumps({"command": "context"}), services, aid, agent=agent,
                alarm_notification=startup_banner)
            context = next(r["content"] for r in results if r.get("type") == "context")
            assert "[Alarm Ringing!]" in context
            assert MESSAGE in context
            assert "awaiting acknowledgement" not in context
        finally:
            stop_services(services)


def test_simulator_first_dispatch_saves_full_banner_after_fix() -> None:
    """#484 fixed: the saved context keeps the full ringing banner.

    Production saves the full ``[Alarm Ringing!]`` block from its single
    collect; feeding the startup banner into the first dispatch makes the saved
    context carry the ringing message instead of the compact reminder.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            _insert_due_alarm(services, aid)

            startup_banner = collect_alarm_notification(services["alarm_svc"], aid)
            agent = services["agent_mgr"].get_agent(aid)
            _dispatch(json.dumps({"command": "context"}), services, aid, agent=agent,
                      alarm_notification=startup_banner)

            saved = services["agent_mgr"].get_agent(aid).last_context or ""
            assert "[Alarm Ringing!]" in saved
            assert MESSAGE in saved
            assert "awaiting acknowledgement" not in saved
        finally:
            stop_services(services)


def test_runner_collects_due_alarm_once_and_saves_full_banner() -> None:
    """Control: one collect keeps the full ringing banner in saved context."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            _insert_due_alarm(services, aid)

            _runner(services).run(aid)

            saved = services["agent_mgr"].get_agent(aid).last_context or ""
            assert "[Alarm Ringing!]" in saved
            assert MESSAGE in saved
            assert "awaiting acknowledgement" not in saved
        finally:
            stop_services(services)
