"""The alarm daemon wakes idle agents outside the observable tab world (#276).

``core/time/scheduler.py:97-98`` flips the persisted ``agent.status`` from
``"idle"`` to ``"active"`` when a due alarm fires. That write goes straight to
``agents_service``: it updates no tab, records no past-action row and emits no
canonical line in any rebuilt context. The simulator has no command that puts
an agent into ``idle`` and no wake line to render, so a human rehearsing the
same alarm can neither drive nor observe the transition — a direct break of
agent.md Testing rule 3 ("the simulator is the contract") and VISION.md:35-36
("anything a human can't observe via the simulator" is a vision break).

These are observation smokes: structural facts only (the persisted status
transition and the absence of any recorded row), never rendered wording, ids
or timestamps. The gap is pinned as a KNOWN BASELINE so a tab-shaped fix that
records the wake through the shared path can flip the zero-row assertion.
"""

from __future__ import annotations

import logging
import tempfile
import uuid
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from log_service import DbLogHandler

PAST = "2000-01-01T00:00:00+00:00"
MESSAGE = "wake-check"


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


def _insert_due_alarm(services: dict, aid: str) -> None:
    """Persist an already-due, unfired alarm for ``aid``."""
    services["svc"].execute(
        """INSERT INTO agent_alarms
           (id, agent_id, alarm_time, time_type, message, triggered, created_at)
           VALUES (?, ?, ?, 'agent', ?, 0, ?)""",
        (uuid.uuid4().hex[:8], aid, PAST, MESSAGE, "now"),
    )


def _idle_agent(services: dict) -> str:
    aid = services["agent_mgr"].create_agent(name="idle-wake").agent_id
    services["agent_mgr"].update_agent(aid, status="idle")
    return aid


def _rows(services: dict, aid: str) -> list:
    return services["past_actions_svc"].get_recent_actions(aid, 50)


def test_daemon_flips_idle_status_on_due_alarm() -> None:
    """Setup half of #276: the daemon wakes the idle agent on a due alarm."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid = _idle_agent(services)
            _insert_due_alarm(services, aid)

            assert services["agent_mgr"].get_agent(aid).status == "idle"
            services["alarm_scheduler"]._tick()
            assert services["agent_mgr"].get_agent(aid).status == "active"
        finally:
            stop_services(services)


def test_wake_records_no_past_action_known_baseline() -> None:
    """KNOWN BASELINE (#276): the idle->active wake leaves no recorded row.

    Production and the simulator share one ``past_actions`` store, so a wake
    that records nothing is invisible to both. A fix that emits the wake through
    the shared tab/past-action path adds a row here; flip this assertion then.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid = _idle_agent(services)
            _insert_due_alarm(services, aid)
            before = [(r.role, r.content, r.app_id) for r in _rows(services, aid)]

            services["alarm_scheduler"]._tick()

            after = [(r.role, r.content, r.app_id) for r in _rows(services, aid)]
            assert services["agent_mgr"].get_agent(aid).status == "active"
            assert after == before  # no wake row, no tab update, no trace
        finally:
            stop_services(services)
