"""An acknowledged alarm still rings in later contexts of the same turn (#248).

agent.md Testing rule 3 makes the simulator the contract. Both dispatch paths
collect ``[Alarm Ringing!]`` once, before handling commands, and reuse that
string for every context emitted later in the batch — including the saved
context. After ``acknowledge_alarm`` deletes the row, ``get_triggered_alarms()``
is empty but the banner is still prepended, so a human rehearsing the turn sees
a false world state.

These are observation smokes: structural facts only (marker presence in the
emitted contexts vs. the triggered-alarm rows), never banner wording, ids or
timestamps. The drift is pinned as a KNOWN BASELINE so a core fix that
re-renders the notification after commands can flip the stale assertion.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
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


def test_acknowledged_alarm_still_rings_in_the_post_ack_context() -> None:
    """KNOWN BASELINE (#248): the captured banner outlives the alarm row.

    A fix that renders the notification fresh after commands must keep the
    first (pre-ack) banner but drop the marker from the second context; flip
    the last assertion then.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid = services["agent_mgr"].create_agent(name="stale-banner").agent_id

            anchor = datetime.datetime.now(UTC).replace(microsecond=0)
            services["time_svc"].set_config(
                real_epoch=anchor.isoformat(),
                agent_epoch=anchor.isoformat(),
                ratio=1.0,
            )
            alarms = services["alarm_svc"]
            alarm_id = alarms.set_alarm(
                aid, (anchor + datetime.timedelta(seconds=2)).isoformat(),
                message=MARKER,
            )
            assert alarm_id

            # Advance the clock so the alarm is due when the batch starts;
            # the first context collects and renders the fresh banner.
            services["time_svc"].set_config(
                agent_epoch=(anchor + datetime.timedelta(seconds=5)).isoformat())

            results = dispatch(services, aid, [
                {"command": "context"},
                {"command": "acknowledge_alarm", "alarm_id": alarm_id},
                {"command": "context"},
            ])

            # The alarm was really removed from the agent's world.
            assert alarms.list_alarms(aid) == []
            assert alarms.get_triggered_alarms(aid) == []

            contexts = [r["content"] for r in results if r.get("type") == "context"]
            assert len(contexts) >= 2
            assert MARKER in contexts[0]  # control: the due alarm did ring
            # Every context emitted after the acknowledgement still carries the
            # pre-captured banner (the simulator reuses `_ctx()` for all of them).
            assert all(MARKER in c for c in contexts[1:])
        finally:
            stop_services(services)
