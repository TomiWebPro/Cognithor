"""core/time alarm progression must stay observable in the simulator contract.

agent.md makes the simulator the contract: a human stepping into the agent's
shoes must see the same time-cognition events production shows. A *pending*
alarm is rendered by the ``__time__`` tab; once it fires, production prepends an
``[Alarm Ringing!]`` block but the simulator currently drops it (issue #116).
These smokes observe the alarm as data (message + id), never wording.
"""

from __future__ import annotations

import datetime as dt
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from log_service import DbLogHandler

FUTURE = "2099-01-01T00:00:00+00:00"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see sibling file)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _context(services: dict, agent_id: str) -> str:
    return next(
        r["content"] for r in dispatch(services, agent_id, {"command": "context"})
        if r.get("type") == "context"
    )


def test_pending_alarm_is_visible_in_simulator_context() -> None:
    """A pending alarm's message and id reach the rebuilt context via __time__."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            alarm_id = services["alarm_svc"].set_alarm(
                agent_id, FUTURE, message="PENDING-MARKER",
            )
            assert [a["id"] for a in services["alarm_svc"].get_pending_alarms(agent_id)] == [alarm_id]

            context = _context(services, agent_id)
            # Observe the alarm as data: message text + id, both of which we set.
            assert "PENDING-MARKER" in context
            assert alarm_id in context
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="known drift #116: simulator never surfaces a fired alarm in its rebuilt context", strict=False)
def test_fired_alarm_stays_visible_in_simulator_context() -> None:
    """Once fired, the alarm must not vanish from the human-visible contract.

    Production prepends a ringing banner; the simulator's _ctx() calls neither
    check_alarms nor get_triggered_alarms, so the message disappears exactly
    when it matters. The assertion is on the alarm's own data (message + id),
    not on any fixed banner wording.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            now = time_svc.now()
            alarm_id = alarms.set_alarm(
                agent_id, (now + dt.timedelta(seconds=5)).isoformat(),
                message="FIRED-MARKER",
            )
            # Fire it by advancing the agent clock past the alarm (no real wait).
            time_svc.set_config(agent_epoch=(now + dt.timedelta(seconds=10)).isoformat())
            assert [a["id"] for a in alarms.check_alarms(agent_id)] == [alarm_id]

            context = _context(services, agent_id)
            assert "FIRED-MARKER" in context
            assert alarm_id in context
        finally:
            stop_services(services)
