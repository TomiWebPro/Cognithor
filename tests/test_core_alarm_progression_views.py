"""core/time alarm progression: the view helpers across the trigger/ack loop.

test_core_time_context.py covers the pending -> fired lifecycle and
test_core_alarm_progression.py covers clock mapping, scheduler wake and owner-
scoped cancel. The remaining uncovered surface is the read side of that
progression: how pending/triggered partition an alarm set, how the batched view
groups it, and that a trigger is idempotent and agent-scoped.

State only (alarm ids grouped by view/owner), never log or message wording.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from log_service import DbLogHandler

FUTURE = "2099-01-01T00:00:00+00:00"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see sibling files)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _ids(rows: list[dict]) -> set[str]:
    return {r["id"] for r in rows}


def test_views_partition_alarms_across_trigger_and_acknowledge() -> None:
    """Pending/triggered/batched views follow one alarm from set to ack."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()  # drive progression explicitly
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            now = time_svc.now()
            due = alarms.set_alarm(
                agent_id, (now + datetime.timedelta(seconds=1)).isoformat())
            future = alarms.set_alarm(agent_id, FUTURE)
            assert due and future

            assert _ids(alarms.get_pending_alarms(agent_id)) == {due, future}
            assert alarms.get_triggered_alarms(agent_id) == []

            time_svc.set_config(
                agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat())
            assert _ids(alarms.check_alarms(agent_id)) == {due}
            assert _ids(alarms.get_pending_alarms(agent_id)) == {future}
            assert _ids(alarms.get_triggered_alarms(agent_id)) == {due}

            grouped = alarms.batch_list_alarms([agent_id, "no-such-agent"])
            assert _ids(grouped[agent_id]) == {due, future}
            assert grouped["no-such-agent"] == []
            assert alarms.batch_list_alarms([]) == {}

            assert alarms.acknowledge_alarm(due, agent_id) is True
            assert alarms.get_triggered_alarms(agent_id) == []
            assert _ids(alarms.get_pending_alarms(agent_id)) == {future}
        finally:
            stop_services(services)


def test_check_alarms_is_owner_scoped_and_idempotent() -> None:
    """A trigger touches only its own agent's due alarms, and fires just once."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            other = services["agent_mgr"].create_agent(name="alarm-views-other").agent_id
            now = time_svc.now()
            due_a = alarms.set_alarm(
                agent_id, (now + datetime.timedelta(seconds=1)).isoformat())
            due_b = alarms.set_alarm(
                other, (now + datetime.timedelta(seconds=1)).isoformat())
            assert due_a and due_b

            time_svc.set_config(
                agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat())
            assert _ids(alarms.check_alarms(agent_id)) == {due_a}
            assert alarms.get_triggered_alarms(other) == []
            assert _ids(alarms.get_pending_alarms(other)) == {due_b}

            assert alarms.check_alarms(agent_id) == []  # already triggered
            assert _ids(alarms.check_alarms(other)) == {due_b}
        finally:
            stop_services(services)
