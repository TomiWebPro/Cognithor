"""core/time: a non-positive ratio cannot silently change alarm progression.

``TimeService.set_config`` is the only place the agent-clock ratio changes, and
it rejects ``ratio <= 0``. Sibling time smokes set positive ratios and observe
firing, but none drives the rejection branch: a bad ratio left in config would
make every later alarm conversion and ``wait_until`` calculation meaningless.
This file observes that the rejected write leaves the whole config unchanged
and that a real-clock alarm still converts and fires at the original ratio.

Observations are config values, alarm ids/partitions and the converted offset —
never banner wording or log text. The rejected ratio is the clean error path.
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


def _config(time_svc) -> tuple:
    cfg = time_svc.get_config()
    return (cfg.real_epoch, cfg.agent_epoch, cfg.ratio)


def test_nonpositive_ratio_is_rejected_without_touching_config() -> None:
    """Zero and negative ratios raise and leave every config field intact."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            time_svc = services["time_svc"]
            now = datetime.datetime.now(UTC)
            time_svc.set_config(
                real_epoch=now.isoformat(), agent_epoch=now.isoformat(),
                ratio=2.0,
            )
            before = _config(time_svc)

            for bad in (0, -1):
                with pytest.raises(ValueError):
                    time_svc.set_config(ratio=bad)
                assert _config(time_svc) == before
        finally:
            stop_services(services)


def test_rejected_ratio_keeps_real_alarm_conversion_and_firing() -> None:
    """After a rejected ratio, a real alarm still maps at the original ratio."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()  # drive boundaries explicitly
            time_svc, alarm_svc = services["time_svc"], services["alarm_svc"]
            real_now = datetime.datetime.now(UTC)
            time_svc.set_config(
                real_epoch=real_now.isoformat(),
                agent_epoch=real_now.isoformat(), ratio=4.0,
            )
            before = _config(time_svc)
            with pytest.raises(ValueError):
                time_svc.set_config(ratio=0)
            assert _config(time_svc) == before

            target = (real_now + datetime.timedelta(seconds=2)).isoformat()
            set_result = result_of(dispatch(services, agent_id, {
                "command": "set_alarm", "time": target,
                "time_type": "real", "message": "ratio-guard",
            }), "set_alarm")
            assert set_result["success"] is True
            alarm_id = set_result["alarm_id"]

            row = next(a for a in alarm_svc.list_alarms(agent_id)
                       if a["id"] == alarm_id)
            offset = (datetime.datetime.fromisoformat(row["alarm_time"])
                      - time_svc.now()).total_seconds()
            assert 6 <= offset <= 10  # ~2 real seconds x original ratio 4
            assert collect_alarm_notification(alarm_svc, agent_id) == ""

            # Rewind the real epoch past the target: the fired partition is exact.
            time_svc.set_config(
                real_epoch=(real_now - datetime.timedelta(seconds=3)).isoformat())
            assert [a["id"] for a in alarm_svc.check_alarms(agent_id)] == [alarm_id]
            assert [a["id"] for a in alarm_svc.get_triggered_alarms(agent_id)] == [alarm_id]
            assert collect_alarm_notification(alarm_svc, agent_id)
        finally:
            stop_services(services)


def test_valid_positive_ratio_still_updates_config() -> None:
    """Control: the guard rejects only non-positive values, not every write."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            time_svc = services["time_svc"]
            time_svc.set_config(ratio=0.5)
            assert time_svc.get_ratio() == 0.5
            assert _config(time_svc)[2] == 0.5
        finally:
            stop_services(services)
