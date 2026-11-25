"""core/time + core/context residue: triggered-id accessors and CW rebuilds.

The reminder half of alarm progression (``get_triggered_alarm_ids`` /
``count_triggered_alarms``) is reached on every rebuilt context, but sibling
smokes only exercise it with real string ids and default limits. This file
drives the residual shapes a caller can pass: non-string ``exclude_ids`` and
the ``limit`` boundaries. It also checks that a context-window rebuild adopts a
*changed* budget argument rather than keeping stale persisted params.

Observations are exact ids/counts and stored numeric params — never the prose
of the ringing reminder or the rendered context-window interface.
"""

from __future__ import annotations

import datetime
import json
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


def _fire_four(services: dict, aid: str) -> list[str]:
    """Put four alarms into the triggered state via explicit clock advance."""
    services["alarm_scheduler"].stop()  # only explicit checks drive state
    t, alarms = services["time_svc"], services["alarm_svc"]
    now = datetime.datetime.now(datetime.timezone.utc)
    t.set_config(real_epoch=now.isoformat(), agent_epoch=now.isoformat(), ratio=1.0)
    for i in range(4):
        alarms.set_alarm(aid, (now + datetime.timedelta(seconds=100 + i)).isoformat(),
                         message=f"m{i}")
    t.set_config(agent_epoch=(now + datetime.timedelta(seconds=110)).isoformat())
    fresh = alarms.check_alarms(aid)
    assert len(fresh) == 4
    return [a["id"] for a in fresh]


def test_triggered_ids_exclude_ids_are_str_coerced() -> None:
    """Exclusions passed as non-strings behave exactly like their str forms."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            fresh = _fire_four(services, aid)
            alarms = services["alarm_svc"]
            excluded = fresh[0]

            str_ids = alarms.get_triggered_alarm_ids(aid, limit=10, exclude_ids=[excluded])
            int_like = alarms.get_triggered_alarm_ids(aid, limit=10, exclude_ids=[1.0])
            nested = alarms.get_triggered_alarm_ids(aid, limit=10, exclude_ids=[[excluded]])

            assert str_ids == fresh[1:]
            assert int_like == fresh  # "1.0" matches no row, so nothing excluded
            assert nested == fresh    # "['...']" matches no row, so nothing excluded
            assert alarms.count_triggered_alarms(aid, exclude_ids=[excluded]) == 3
            assert alarms.count_triggered_alarms(aid, exclude_ids=[[excluded]]) == 4
        finally:
            stop_services(services)


def test_triggered_ids_limit_boundaries() -> None:
    """limit=0 yields no ids, a positive cap truncates, -1 means unbounded."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            fresh = _fire_four(services, aid)
            alarms = services["alarm_svc"]
            assert alarms.get_triggered_alarm_ids(aid, limit=0) == []
            assert len(alarms.get_triggered_alarm_ids(aid, limit=2)) == 2
            assert set(alarms.get_triggered_alarm_ids(aid, limit=2)) <= set(fresh)
            assert alarms.get_triggered_alarm_ids(aid, limit=-1) == fresh
            assert alarms.count_triggered_alarms(aid) == 4
        finally:
            stop_services(services)


def test_context_window_rebuild_adopts_changed_budget() -> None:
    """Each build persists its own budget argument; a stale value does not survive."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]

            def build(budget: int) -> dict:
                mgr.get_agent_context(
                    aid, notes_manager=services.get("notes_manager"),
                    show_context_window=True, context_window=budget,
                )
                tabs = [t for t in mgr.list_open_apps(aid)
                        if t.app_id == "__context_window__"]
                assert len(tabs) == 1
                return json.loads(tabs[0].params)

            first = build(512)
            assert first["max_tokens"] == 512
            assert isinstance(first["used_tokens"], int)

            second = build(8192)
            assert second["max_tokens"] == 8192  # not the stale 512
            assert isinstance(second["used_tokens"], int)
        finally:
            stop_services(services)
