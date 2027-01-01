"""Smoke: alarm-progression and context-window build boundaries.

Siblings cover multi-ring, ratio progression and ordinary budget compaction.
This file pins two narrower edges: the bounded reminder at *exactly* three
previously-triggered alarms plus tied due-time firing, and a nonzero but
sub-header ``context_char_budget`` where the compacted assembly must still
produce a smaller, coherent context-window reading.

Observations are alarm ids, triggered-state partitions and token counts —
never the wording of the ringing banner or the window tab.
"""

from __future__ import annotations

import datetime as dt
import json
import tempfile
from pathlib import Path

from app_check import install_app, make_services, stop_services
from core.time.alarm_service import collect_alarm_notification

APP = "read_from_file"


def _seed_due(services: dict, aid: str, count: int, label: str = "m") -> list[str]:
    now = services["time_svc"].now()
    due = (now + dt.timedelta(seconds=5)).isoformat()
    ids = [services["alarm_svc"].set_alarm(aid, due, message=f"{label}{i}")
           for i in range(count)]
    assert all(ids)
    # Jump the agent clock past every due time so all alarms fire together.
    services["time_svc"].set_config(agent_epoch=(now + dt.timedelta(seconds=20)).isoformat())
    return ids


def test_three_previous_alarms_stay_all_visible() -> None:
    """At exactly three unacknowledged alarms the bounded reminder keeps all three."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(name="reminder").agent_id
            ids = _seed_due(services, aid, 3)

            fresh = collect_alarm_notification(services["alarm_svc"], aid)
            assert all(alarm_id in fresh for alarm_id in ids)

            reminder = collect_alarm_notification(services["alarm_svc"], aid)
            assert all(alarm_id in reminder for alarm_id in ids)
            # No fourth id is invented by the bounded reminder. The random ids
            # can contain "m3" themselves, so look at the text around them.
            rest = reminder
            for alarm_id in ids:
                rest = rest.replace(alarm_id, "")
            assert not any(f"m{i}" in rest for i in range(3, 6))
            assert {a["id"] for a in services["alarm_svc"].get_triggered_alarms(aid)} == set(ids)
        finally:
            stop_services(services)


def test_tied_due_time_fires_each_alarm_once() -> None:
    """Alarms sharing one due time are all fired on the first check, none on the second."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(name="tied").agent_id
            ids = _seed_due(services, aid, 3, label="tie")

            first = services["alarm_svc"].check_alarms(aid)
            assert {a["id"] for a in first} == set(ids)
            second = services["alarm_svc"].check_alarms(aid)
            assert second == []
            assert {a["id"] for a in services["alarm_svc"].get_triggered_alarms(aid)} == set(ids)
        finally:
            stop_services(services)


def test_sub_header_budget_compacts_and_shrinks_window() -> None:
    """A 5-char budget still rebuilds a shorter context with a smaller window count."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            for i in range(3):
                mgr.open_app(aid, APP, tab_label=f"t{i}",
                             params={"path": "/tmp", "body": "y" * 500})

            def window_count() -> int:
                recs = [r for r in mgr.list_open_apps(aid) if r.app_id == "__context_window__"]
                assert len(recs) == 1
                return json.loads(recs[0].params or "{}")["used_tokens"]

            original = mgr.context_char_budget
            try:
                mgr.context_char_budget = 1_000_000
                generous = mgr.get_agent_context(aid, show_context_window=True)
                generous_count = window_count()

                mgr.context_char_budget = 5
                compacted = mgr.get_agent_context(aid, show_context_window=True)
                compacted_count = window_count()
            finally:
                mgr.context_char_budget = original

            assert compacted and len(compacted) < len(generous)
            assert 0 < compacted_count < generous_count
        finally:
            stop_services(services)
