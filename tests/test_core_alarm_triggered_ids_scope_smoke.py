"""core/time progression smoke: triggered-id accessors stay owner-scoped.

The compact reminder reads fired alarms through ``get_triggered_alarm_ids`` and
``count_triggered_alarms``. Sibling smokes drive those accessors on a single
agent with list inputs; none put two agents' fired alarms in the same database
and check that exclusions, ordering and limits for one agent never consume or
leak the other's rows.

Observations are exact id lists and counts plus order — never reminder prose.
No product code is changed.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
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


def _seed(services: dict, count: int, name: str, offset: int) -> str:
    """Create `count` due alarms for one agent and return its agent_id."""
    aid = services["agent_mgr"].create_agent(name=name).agent_id
    alarms = services["alarm_svc"]
    t = services["time_svc"]
    now = datetime.datetime.now(datetime.timezone.utc)
    t.set_config(real_epoch=now.isoformat(), agent_epoch=now.isoformat(), ratio=1.0)
    for i in range(count):
        when = now + datetime.timedelta(seconds=offset + i)
        alarms.set_alarm(aid, when.isoformat(), message=f"m{i}")
    return aid


def _fire_all(services: dict):
    """Seed A(4) and B(3), advance the clock past all of them, fire each owner."""
    services["alarm_scheduler"].stop()  # only explicit checks drive state
    alarms = services["alarm_svc"]
    t = services["time_svc"]
    a = _seed(services, 4, "ids-A", 100)
    b = _seed(services, 3, "ids-B", 200)
    now = datetime.datetime.now(datetime.timezone.utc)
    t.set_config(agent_epoch=(now + datetime.timedelta(seconds=300)).isoformat())
    ids_a = [r["id"] for r in alarms.check_alarms(a)]
    ids_b = [r["id"] for r in alarms.check_alarms(b)]
    assert len(ids_a) == 4 and len(ids_b) == 3
    return a, b, ids_a, ids_b


def test_triggered_ids_ignore_foreign_exclusions_and_duplicates() -> None:
    """A generator with a foreign id and a duplicate excludes only A's own row."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            a, b, ids_a, ids_b = _fire_all(services)
            alarms = services["alarm_svc"]
            exclude = iter([ids_a[0], ids_b[0], ids_a[0]])
            got = alarms.get_triggered_alarm_ids(a, limit=-1, exclude_ids=exclude)
            assert got == ids_a[1:]
            assert not (set(got) & set(ids_b))
        finally:
            stop_services(services)


def test_count_triggered_alarms_is_owner_scoped() -> None:
    """Counts include only the requested agent's rows, minus its own exclusions."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            a, b, ids_a, ids_b = _fire_all(services)
            alarms = services["alarm_svc"]
            assert alarms.count_triggered_alarms(a) == 4
            assert alarms.count_triggered_alarms(b) == 3
            # An exclusion that belongs to B cannot reduce A's count.
            assert alarms.count_triggered_alarms(
                a, exclude_ids=iter([ids_b[0], ids_a[0]])) == 3
            assert alarms.count_triggered_alarms(b, exclude_ids=(ids_b[0],)) == 2
            # A tuple/duplicate shape behaves like the list form.
            assert alarms.count_triggered_alarms(a, exclude_ids=(ids_a[0], ids_a[0])) == 3
        finally:
            stop_services(services)


def test_triggered_ids_limit_stays_within_owner() -> None:
    """A small limit returns the owner's earliest ids; -1 returns all of them."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            a, b, ids_a, ids_b = _fire_all(services)
            alarms = services["alarm_svc"]
            assert alarms.get_triggered_alarm_ids(a, limit=2) == ids_a[:2]
            assert alarms.get_triggered_alarm_ids(a, limit=-1) == ids_a
            assert alarms.get_triggered_alarm_ids(b, limit=-1) == ids_b
            # Excluding A's first row cannot pull a B row into A's two slots.
            assert alarms.get_triggered_alarm_ids(
                a, limit=2, exclude_ids=[ids_a[0], ids_b[0]]) == ids_a[1:3]
        finally:
            stop_services(services)
