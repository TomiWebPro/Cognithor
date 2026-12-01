"""The daemon consumes the `triggered` transition before either path can ring (#301).

``core/time/scheduler.py:71-88`` flips ``agent_alarms.triggered = 1`` for every
due alarm and only logs it. The shared ``collect_alarm_notification()`` treats
``check_alarms()`` as authoritative for "fresh" alarms, so in normal live use
the daemon has already flipped the row by the time a turn collects. The full
``[Alarm Ringing!]`` block — with the message and the acknowledge affordance —
is unreachable; both the simulator's ``_dispatch`` and production
``AgentRunner.run()`` see only the compact ``[Alarms awaiting
acknowledgement: ...]`` reminder. Tests see the full banner only because they
stop the daemon (e.g. ``test_core_alarm_window_state_smoke.py:58``).

Observations are structural — presence of the ringing marker, the message and
the compact reminder — never ids, exact wording or timestamps. The gap is
pinned as a KNOWN BASELINE so a fix that keeps ``triggered`` as the "not yet
shown" signal can flip both dispatch assertions to the full banner.
"""

from __future__ import annotations

import json
import logging
import tempfile
import uuid
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from core.time.alarm_service import collect_alarm_notification
from log_service import DbLogHandler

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
    """Persist an already-due, unfired alarm for ``aid``."""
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


def test_without_daemon_tick_the_full_ringing_banner_is_reachable() -> None:
    """Control: with the daemon stopped, collection still yields the full ring."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            _insert_due_alarm(services, aid)

            banner = collect_alarm_notification(services["alarm_svc"], aid)
            assert "[Alarm Ringing!]" in banner
            assert MESSAGE in banner
            assert "awaiting acknowledgement" not in banner
        finally:
            stop_services(services)


def test_daemon_tick_downgrades_banner_known_baseline() -> None:
    """FIXED (#301): after the daemon tick, the full ring still survives.

    The daemon now claims only its wake marker; ``check_alarms()`` still fires
    the row fresh, so the message and the acknowledge affordance reach the
    turn. Exactly one delivery: a second collection degrades to the compact
    reminder.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            _insert_due_alarm(services, aid)

            services["alarm_scheduler"]._tick()
            banner = collect_alarm_notification(services["alarm_svc"], aid)
            assert "[Alarm Ringing!]" in banner
            assert MESSAGE in banner
            assert "awaiting acknowledgement" not in banner
            # Second collection: the ring was consumed by the first turn.
            again = collect_alarm_notification(services["alarm_svc"], aid)
            assert "[Alarm Ringing!]" not in again
            assert "awaiting acknowledgement" in again
        finally:
            stop_services(services)


def test_both_dispatch_paths_only_see_compact_reminder_known_baseline() -> None:
    """FIXED (#301): sim and production agree on the full ring.

    Both paths call the same ``collect_alarm_notification`` once per turn, so
    the human and the deployed agent are shown the same full banner after a
    daemon tick. Structural facts only: ringing marker, message and compact
    reminder.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            _insert_due_alarm(services, aid)
            services["alarm_scheduler"]._tick()

            agent = services["agent_mgr"].get_agent(aid)
            results = dispatch(services, aid, {"command": "context"})
            sim_context = next(
                r["content"] for r in results if r.get("type") == "context")
            assert "[Alarm Ringing!]" in sim_context
            assert MESSAGE in sim_context
            assert "awaiting acknowledgement" not in sim_context

            # One alarm yields one full ring: the sim turn consumed it, so
            # re-arm an identical alarm for the production turn.
            _insert_due_alarm(services, aid)
            services["alarm_scheduler"]._tick()

            _runner(services).run(aid)
            run_context = services["agent_mgr"].get_agent(aid).last_context or ""
            assert "[Alarm Ringing!]" in run_context
            assert MESSAGE in run_context
            assert "awaiting acknowledgement" not in run_context
        finally:
            stop_services(services)
