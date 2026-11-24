"""core/time clock-mapping and handler edges beyond the alarm lifecycle smokes.

Siblings cover pending->fired->ack, owner-scoped cancel, ratio views and config
persistence. These smokes close three untested state contracts of the same
service: the real-elapsed -> agent-epoch mapping and its ratio scaling, the
``now_timestamp`` view, partial config updates, and which alarms the time
system tab renders. Observations are on returned config/values and presence of
ids in a rendered interface — never the wording of that interface.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.time.time_handler import TimeHandler
from log_service import DbLogHandler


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


def test_now_maps_real_elapsed_onto_agent_epoch_by_ratio() -> None:
    """now() = agent_epoch + (real_now - real_epoch) * ratio, observably."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            t = services["time_svc"]
            real_now = datetime.datetime.now(datetime.timezone.utc)
            base = datetime.datetime.fromisoformat("2020-01-01T00:00:00+00:00")
            t.set_config(
                real_epoch=(real_now - datetime.timedelta(seconds=10)).isoformat(),
                agent_epoch=base.isoformat(), ratio=5.0,
            )
            scaled = (t.now() - base).total_seconds()
            # ~10 real seconds at 5x; generous bounds absorb test jitter.
            assert 45 <= scaled <= 70

            # Changing ratio alone re-scales the same real offset.
            t.set_config(ratio=1.0)
            unscaled = (t.now() - base).total_seconds()
            assert 8 <= unscaled <= 25
            assert unscaled < scaled / 2
        finally:
            stop_services(services)


def test_now_timestamp_agrees_with_now() -> None:
    """The epoch-seconds view is the same instant as ``now()``."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            t = services["time_svc"]
            assert abs(t.now_timestamp() - t.now().timestamp()) < 2
        finally:
            stop_services(services)


def test_partial_config_update_preserves_untouched_fields() -> None:
    """Setting only the ratio leaves the configured epochs in place."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            t = services["time_svc"]
            real = "2001-02-03T04:05:06+00:00"
            agent = "2021-02-03T04:05:06+00:00"
            t.set_config(real_epoch=real, agent_epoch=agent, ratio=7.0)
            t.set_config(ratio=2.0)

            cfg = t.get_config()
            assert cfg.ratio == 2.0
            assert cfg.real_epoch == real
            assert cfg.agent_epoch == agent
        finally:
            stop_services(services)


def test_time_tab_renders_pending_but_not_triggered_alarms() -> None:
    """The time system tab exposes only still-pending alarm ids."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            t, alarms = services["time_svc"], services["alarm_svc"]
            # Pin both epochs so advancing agent_epoch moves the clock by seconds.
            real_now = datetime.datetime.now(datetime.timezone.utc)
            t.set_config(real_epoch=real_now.isoformat(),
                         agent_epoch=real_now.isoformat(), ratio=1.0)
            now = t.now()
            fired = alarms.set_alarm(
                aid, (now + datetime.timedelta(seconds=1)).isoformat(), message="fired")
            pending = alarms.set_alarm(
                aid, (now + datetime.timedelta(seconds=100)).isoformat(), message="pending")
            t.set_config(agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat())
            assert [a["id"] for a in alarms.check_alarms(aid)] == [fired]

            interface = TimeHandler(t, alarms).generate_interface({"agent_id": aid})
            assert pending in interface
            assert fired not in interface
        finally:
            stop_services(services)
