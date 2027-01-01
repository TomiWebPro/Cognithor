"""core/time alarm progression observed through the human dispatch path.

Sibling alarm files either call ``AlarmService`` directly or drive an agent-
clock alarm through both dispatch paths. This file closes two progression edges
a human hits from the simulator that the siblings leave open: a ``real``-type
alarm set via ``set_alarm`` is mapped through the agent-clock ratio and fires
when the real epoch is rewound, and an agent-type alarm with a naive ISO target
fires on an agent-clock advance. Both then clear through ``acknowledge_alarm``.

Observations are alarm ids, pending/triggered partitions, stored ``time_type``
and whether a notification exists — never banner wording or log text. A clean
"unknown alarm id" error is the error path.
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


def _notification(services: dict, agent_id: str) -> str:
    return collect_alarm_notification(services["alarm_svc"], agent_id)


def test_real_alarm_via_dispatch_maps_ratio_fires_and_clears() -> None:
    """A real-type alarm is stored ~ratio*seconds out, fires, then acknowledges."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()  # drive boundaries explicitly
            time_svc, alarm_svc = services["time_svc"], services["alarm_svc"]
            real_now = datetime.datetime.now(UTC)
            time_svc.set_config(
                real_epoch=real_now.isoformat(),
                agent_epoch=real_now.isoformat(), ratio=5.0,
            )
            target = (real_now + datetime.timedelta(seconds=2)).isoformat()

            set_result = result_of(dispatch(services, agent_id, {
                "command": "set_alarm", "time": target,
                "time_type": "real", "message": "ratio-probe",
            }), "set_alarm")
            assert set_result["success"] is True
            alarm_id = set_result["alarm_id"]

            row = next(a for a in alarm_svc.list_alarms(agent_id)
                       if a["id"] == alarm_id)
            assert row["time_type"] == "real"
            offset = (datetime.datetime.fromisoformat(row["alarm_time"])
                      - time_svc.now()).total_seconds()
            assert 7 <= offset <= 12  # ~2 real seconds x ratio 5
            assert _notification(services, agent_id) == ""

            # Rewind the real epoch 3 s -> +15 agent s, past the due boundary.
            time_svc.set_config(
                real_epoch=(real_now - datetime.timedelta(seconds=3)).isoformat())
            assert [a["id"] for a in alarm_svc.check_alarms(agent_id)] == [alarm_id]
            assert [a["id"] for a in alarm_svc.get_triggered_alarms(agent_id)] == [alarm_id]
            assert _notification(services, agent_id)  # a banner/reminder exists

            acked = result_of(dispatch(services, agent_id, {
                "command": "acknowledge_alarm", "alarm_id": alarm_id,
            }), "acknowledge_alarm")
            assert acked["success"] is True
            assert alarm_svc.list_alarms(agent_id) == []
            assert alarm_svc.get_triggered_alarms(agent_id) == []
            assert _notification(services, agent_id) == ""
        finally:
            stop_services(services)


def test_naive_agent_alarm_fires_on_clock_advance_and_unknown_ack_is_clean() -> None:
    """A naive ISO target is treated as UTC and fires on an agent-clock advance."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarm_svc = services["time_svc"], services["alarm_svc"]
            anchor = datetime.datetime.now(UTC).replace(microsecond=0)
            # Anchor both epochs so now() starts at `anchor` (a lone agent_epoch
            # would still add the default 1970 real-epoch elapsed time).
            time_svc.set_config(
                real_epoch=anchor.isoformat(), agent_epoch=anchor.isoformat(),
                ratio=1.0,
            )

            # Far enough ahead that a slow machine cannot overtake it first.
            target = (anchor + datetime.timedelta(seconds=120)).replace(tzinfo=None).isoformat()
            set_result = result_of(dispatch(services, agent_id, {
                "command": "set_alarm", "time": target, "message": "naive-probe",
            }), "set_alarm")
            assert set_result["success"] is True
            alarm_id = set_result["alarm_id"]
            assert [a["id"] for a in alarm_svc.get_triggered_alarms(agent_id)] == []

            # Rebuild the world the way a human sees it, after the clock advances.
            time_svc.set_config(
                agent_epoch=(anchor + datetime.timedelta(seconds=121)).isoformat())
            dispatch(services, agent_id, {"command": "context"})
            assert [a["id"] for a in alarm_svc.get_triggered_alarms(agent_id)] == [alarm_id]
            assert _notification(services, agent_id)

            # Clean error path: acknowledging an unknown id changes no state.
            results = dispatch(services, agent_id, {
                "command": "acknowledge_alarm", "alarm_id": "no-such-alarm",
            })
            errors = [r["data"] for r in results
                      if isinstance(r.get("data"), dict) and "error" in r["data"]]
            assert errors
            assert [a["id"] for a in alarm_svc.get_triggered_alarms(agent_id)] == [alarm_id]
        finally:
            stop_services(services)
