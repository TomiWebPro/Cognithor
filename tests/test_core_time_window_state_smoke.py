"""core/time + context_window state smokes the sibling progression tests miss.

Sibling alarm smokes fire a single owner's alarms or inspect a short list; this
file observes two owners with both pending and triggered rows through
``batch_list_alarms``, the bounded ``get_pending_alarms(limit=...)`` edges, and
the context-window handler's over-budget rendering (direct handler and the
assembled ``get_agent_context`` path).

Observations are stored grouping/counts and formatted numeric fields — never
log text or free-form wording.
"""

from __future__ import annotations

import datetime
import json
import logging
import re
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.context_window import ContextWindowHandler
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


def _anchor(services: dict) -> datetime.datetime:
    anchor = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    services["time_svc"].set_config(
        real_epoch=anchor.isoformat(),
        agent_epoch=anchor.isoformat(),
        ratio=1.0,
    )
    return anchor


def _rewind(services: dict, anchor: datetime.datetime, seconds: float) -> None:
    services["time_svc"].set_config(
        real_epoch=(anchor - datetime.timedelta(seconds=seconds)).isoformat()
    )


def test_batch_list_alarms_groups_two_owners_pending_and_triggered() -> None:
    """Each owner keeps its own pending and triggered rows with matching flags."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            anchor = _anchor(services)
            alarms = services["alarm_svc"]
            now = services["time_svc"].now()
            owners = [
                services["agent_mgr"].create_agent(name=f"batch-{i}").agent_id
                for i in range(2)
            ]
            pending_ids = []
            fired_ids = []
            for aid in owners:
                pending_ids.append(alarms.set_alarm(
                    aid, (now + datetime.timedelta(seconds=100)).isoformat(),
                    message="pending",
                ))
                fired_ids.append(alarms.set_alarm(
                    aid, (now + datetime.timedelta(seconds=2)).isoformat(),
                    message="fired",
                ))

            _rewind(services, anchor, 5)
            for aid in owners:
                assert [a["id"] for a in alarms.check_alarms(aid)] == [fired_ids[owners.index(aid)]]

            grouped = alarms.batch_list_alarms(owners + ["unknown-owner"])
            assert set(grouped) == set(owners) | {"unknown-owner"}
            assert grouped["unknown-owner"] == []
            for aid in owners:
                rows = {r["id"]: r for r in grouped[aid]}
                assert set(rows) == {pending_ids[owners.index(aid)], fired_ids[owners.index(aid)]}
                assert rows[pending_ids[owners.index(aid)]]["triggered"] is False
                assert rows[fired_ids[owners.index(aid)]]["triggered"] is True
                assert rows[fired_ids[owners.index(aid)]]["message"] == "fired"
                assert all(r["agent_id"] == aid for r in grouped[aid])
        finally:
            stop_services(services)


def test_get_pending_alarms_limit_edges() -> None:
    """Zero returns nothing; negative falls back to SQLite's unbounded LIMIT."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            anchor = _anchor(services)
            alarms = services["alarm_svc"]
            now = services["time_svc"].now()
            for i in range(3):
                alarms.set_alarm(
                    aid, (now + datetime.timedelta(seconds=10 + i)).isoformat(),
                    message=f"p{i}",
                )
            assert alarms.count_pending_alarms(aid) == 3
            assert alarms.get_pending_alarms(aid) == alarms.get_pending_alarms(aid, limit=None)
            assert len(alarms.get_pending_alarms(aid)) == 3

            assert alarms.get_pending_alarms(aid, limit=0) == []
            assert len(alarms.get_pending_alarms(aid, limit=1)) == 1
            # SQLite LIMIT -1 means "no cap"; document the observed semantics
            # instead of asserting a wording-level expectation.
            assert len(alarms.get_pending_alarms(aid, limit=-1)) == 3
            _rewind(services, anchor, 30)
            assert len(alarms.check_alarms(aid)) == 3
            assert alarms.get_pending_alarms(aid) == []
        finally:
            stop_services(services)


def test_context_window_over_budget_renders_counts_and_label() -> None:
    """A used>max budget yields a >100% figure in both render paths."""
    handler = ContextWindowHandler()
    rendered = handler.generate_interface(
        {"used_tokens": 5000, "max_tokens": 1000}, tab_label="Over",
    )
    assert "5,000" in rendered
    assert "1,000" in rendered
    assert "500.0%" in rendered
    assert "Over" in rendered

    # Assembled context with a deliberately tiny budget reports the overflow
    # percentage too (the CW tab reports its own rendered cost).
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            context = services["app_tab_mgr"].get_agent_context(
                aid, notes_manager=services.get("notes_manager"),
                show_context_window=True, context_window=16,
            )
            cw_tab = next(t for t in services["app_tab_mgr"].list_open_apps(aid)
                          if t.app_id == "__context_window__")
            params = json.loads(cw_tab.params)
            assert params["max_tokens"] == 16
            assert params["used_tokens"] > 16
            percents = [float(p.rstrip("%")) for p in re.findall(r"\d+(?:\.\d+)?%", context)]
            assert percents and max(percents) > 100
        finally:
            stop_services(services)
