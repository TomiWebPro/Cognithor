"""core/time alarm progression: two time types on one agent, fired in steps.

Sibling alarm smokes fire one type at a time or compare a single boundary.
This smoke sets an agent-type and a real-type alarm on the *same* agent under a
non-1 ratio, then advances the agent clock past each target in turn and observes
which rows move to triggered while the other stays pending. It also checks the
count/view APIs and the ringing notification at each step.

Observations are partitions of alarm ids by state, ``time_type`` labels and
whether a notification exists — never banner wording or log text. Cancelling an
unknown id is the clean error path.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, result_of, stop_services
from core.time.alarm_service import collect_alarm_notification
from log_service import DbLogHandler

UTC = datetime.timezone.utc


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


def _set_alarm(services: dict, aid: str, target: str, **extra) -> str:
    result = result_of(dispatch(services, aid, {
        "command": "set_alarm", "time": target, **extra,
    }), "set_alarm")
    assert result["success"] is True
    return result["alarm_id"]


def _advance_to(services: dict, aid: str, alarm_time: str) -> None:
    """Move the agent epoch just past a stored alarm time."""
    due = datetime.datetime.fromisoformat(alarm_time) + datetime.timedelta(seconds=1)
    services["time_svc"].set_config(agent_epoch=due.isoformat())


def _rows(services: dict, aid: str) -> dict[str, dict]:
    return {r["id"]: r for r in services["alarm_svc"].list_alarms(aid)}


def test_mixed_type_alarms_fire_in_steps_and_views_agree() -> None:
    """Agent-time alarm fires first; real-time alarm fires only at its target."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()  # drive boundaries explicitly
            # Do NOT floor the anchor: with ratio=2.0 the agent clock advances
            # 2x real elapsed from the anchor, so a full fractional second
            # (>= 2s of agent time) could otherwise make the first target
            # already due at set_alarm time. Wide, anchor-relative targets
            # keep both alarms pending until _advance_to drives each boundary.
            anchor = datetime.datetime.now(UTC)
            services["time_svc"].set_config(
                real_epoch=anchor.isoformat(),
                agent_epoch=anchor.isoformat(),
                ratio=2.0,
            )
            alarms = services["alarm_svc"]

            agent_target = (anchor + datetime.timedelta(seconds=30)).isoformat()
            real_target = (anchor + datetime.timedelta(seconds=60)).isoformat()
            agent_id = _set_alarm(services, aid, agent_target, message="agent-probe")
            real_id = _set_alarm(services, aid, real_target,
                                 time_type="real", message="real-probe")

            rows = _rows(services, aid)
            assert set(rows) == {agent_id, real_id}
            assert rows[agent_id]["time_type"] == "agent"
            assert rows[real_id]["time_type"] == "real"
            assert datetime.datetime.fromisoformat(rows[agent_id]["alarm_time"]) < \
                   datetime.datetime.fromisoformat(rows[real_id]["alarm_time"])
            assert alarms.count_pending_alarms(aid) == 2
            assert {a["id"] for a in alarms.get_pending_alarms(aid)} == {agent_id, real_id}
            assert not collect_alarm_notification(alarms, aid)

            # First step: only the agent-time alarm becomes due.
            _advance_to(services, aid, rows[agent_id]["alarm_time"])
            assert {a["id"] for a in alarms.check_alarms(aid)} == {agent_id}
            assert {a["id"] for a in alarms.get_triggered_alarms(aid)} == {agent_id}
            assert {a["id"] for a in alarms.get_pending_alarms(aid)} == {real_id}
            assert alarms.count_pending_alarms(aid) == 1
            assert collect_alarm_notification(alarms, aid)  # a banner exists

            # Second step: the converted real-time alarm becomes due as well.
            _advance_to(services, aid, rows[real_id]["alarm_time"])
            assert {a["id"] for a in alarms.check_alarms(aid)} == {real_id}
            assert {a["id"] for a in alarms.get_triggered_alarms(aid)} == {agent_id, real_id}
            assert alarms.get_pending_alarms(aid) == []
            assert alarms.count_pending_alarms(aid) == 0

            # Clean error path: an unknown cancel changes no state.
            before = _rows(services, aid)
            assert alarms.cancel_alarm("no-such-alarm", aid) is False
            assert _rows(services, aid) == before
        finally:
            stop_services(services)
