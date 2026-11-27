"""A no-context simulator command consumes a ringing alarm that production always shows (#289).

``agent.md`` Testing rule 3 makes the simulator the contract. Both paths
collect ``[Alarm Ringing!]`` once, but production prepends that banner to the
delivered turn context unconditionally (``core/agent/runner.py:119-133``),
whereas the simulator only carries it into contexts emitted through ``_ctx()``
(``sim_agent_service/simulator.py:440-451``). The collection is stateful:
``check_alarms`` marks the row ``triggered = 1``
(``core/time/alarm_service.py:126-147``), so a branch that emits no context
(``help``/``quit``/error forms) throws the one-shot full banner away. The next
context shows only a compact id reminder with no message and no acknowledge
affordance (open issue #289).

These are observation smokes: structural facts only (marker presence and the
triggered-row count), never banner wording, ids or timestamps. The drift is
pinned as a KNOWN BASELINE so making collection lazy in the simulator can flip
the last assertion to parity with production.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.time.alarm_service import collect_alarm_notification
from log_service import DbLogHandler

UTC = datetime.timezone.utc
MARKER = "WAKE-UP-MARKER"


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


def _seed_due_alarm(services: dict, aid: str) -> str:
    """Create an alarm that is due when the next dispatch starts."""
    anchor = datetime.datetime.now(UTC).replace(microsecond=0)
    services["time_svc"].set_config(
        real_epoch=anchor.isoformat(),
        agent_epoch=anchor.isoformat(),
        ratio=1.0,
    )
    alarm_id = services["alarm_svc"].set_alarm(
        aid, (anchor + datetime.timedelta(seconds=2)).isoformat(),
        message=MARKER,
    )
    assert alarm_id
    services["time_svc"].set_config(
        agent_epoch=(anchor + datetime.timedelta(seconds=5)).isoformat())
    return alarm_id


def _context_text(results: list[dict]) -> str:
    return "\n".join(r["content"] for r in results if r.get("type") == "context")


def test_production_single_collection_contains_the_full_banner() -> None:
    """Control: the exact call ``run()`` makes surfaces the full message once."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            _seed_due_alarm(services, aid)
            banner = collect_alarm_notification(services["alarm_svc"], aid)
            assert MARKER in banner
        finally:
            stop_services(services)


def test_simulator_context_command_also_shows_the_full_banner() -> None:
    """Control: a context-emitting command preserves parity on the sim path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            _seed_due_alarm(services, aid)
            results = dispatch(services, aid, {"command": "context"})
            ctx = _context_text(results)
            assert ctx
            assert MARKER in ctx
        finally:
            stop_services(services)


def test_simulator_no_context_command_consumes_the_banner() -> None:
    """KNOWN BASELINE (#289): `help` fires the alarm but emits no context.

    The eager collection at dispatch start flips the row to `triggered=1`
    though the `help` branch emits only a help result. A later context can then
    show only the compact reminder — the message production would have put in
    the delivered prompt is gone. A fix that makes collection lazy must flip
    this assertion to parity with the two controls above.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            _seed_due_alarm(services, aid)

            first = dispatch(services, aid, {"command": "help"})
            assert [r for r in first if r.get("type") == "help"]
            assert not _context_text(first)
            assert services["alarm_svc"].count_triggered_alarms(aid) == 1

            second = dispatch(services, aid, {"command": "context"})
            ctx = _context_text(second)
            assert ctx
            assert MARKER not in ctx
            assert "Alarms awaiting acknowledgement" in ctx
        finally:
            stop_services(services)
