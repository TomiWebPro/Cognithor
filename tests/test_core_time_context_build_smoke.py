"""Smoke: core/time alarm progression + core/context window build.

Siblings cover the individual pending->fired lifecycle and CW compaction
branches. This file pins their integration: a dispatcher-driven alarm crosses
its due boundary when the simulated clock advances, fires exactly once, is
idempotent on re-check, is owner-scoped on acknowledge, and the persistent
``__context_window__`` tab reports a numeric budget in the rebuilt context.

Observations are alarm ids, pending/triggered partitions and stored tab params
— never banner or interface wording.
"""

from __future__ import annotations

import datetime
import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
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


def test_dispatch_alarm_fires_once_and_is_idempotent() -> None:
    """A dispatcher-set alarm crosses due after the clock advances, then stays fired."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            anchor = _anchor(services)
            alarms = services["alarm_svc"]
            due = (services["time_svc"].now()
                   + datetime.timedelta(seconds=5)).isoformat()

            set_results = dispatch(services, agent_id, {
                "command": "set_alarm", "time": due, "message": "m",
            })
            assert any(r.get("type") == "result" and r.get("command") == "set_alarm"
                       for r in set_results)
            assert alarms.count_pending_alarms(agent_id) == 1
            alarm_id = alarms.list_alarms(agent_id)[0]["id"]

            # not yet due at the anchor
            assert alarms.check_alarms(agent_id) == []

            # move real_epoch back 6s at ratio 1: ~6 agent seconds elapse
            services["time_svc"].set_config(
                real_epoch=(anchor - datetime.timedelta(seconds=6)).isoformat()
            )
            context = next(
                r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                if r.get("type") == "context"
            )
            assert context
            assert alarm_id in [a["id"] for a in alarms.check_alarms(agent_id)] or \
                alarm_id in [a["id"] for a in alarms.get_triggered_alarms(agent_id)]
            assert alarms.count_pending_alarms(agent_id) == 0
            assert alarms.check_alarms(agent_id) == []  # idempotent re-check
            assert [a["id"] for a in alarms.get_triggered_alarms(agent_id)] == [alarm_id]
        finally:
            stop_services(services)


def test_acknowledge_is_owner_scoped() -> None:
    """A foreign agent cannot acknowledge another agent's fired alarm."""
    with tempfile.TemporaryDirectory() as tmp:
        services, owner = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            _anchor(services)
            foreign = services["agent_mgr"].create_agent(name="foreign").agent_id
            alarms = services["alarm_svc"]
            alarm_id = alarms.set_alarm(
                owner,
                (services["time_svc"].now() + datetime.timedelta(seconds=5)).isoformat(),
                message="m",
            )

            results = dispatch(services, foreign, {
                "command": "acknowledge_alarm", "alarm_id": alarm_id,
            })
            assert any(r.get("type") == "error" for r in results)
            assert alarms.list_alarms(owner), "foreign ack must leave the alarm"

            results = dispatch(services, owner, {
                "command": "acknowledge_alarm", "alarm_id": alarm_id,
            })
            assert any(r.get("type") == "result" for r in results)
            assert alarms.list_alarms(owner) == []
        finally:
            stop_services(services)


def test_context_window_tab_reports_numeric_budget() -> None:
    """The persistent CW tab is rebuilt with a numeric used/max token budget."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            mgr = services["app_tab_mgr"]
            context = mgr.get_agent_context(
                agent_id, show_context_window=True, context_window=1234,
            )
            assert context

            cw = next(t for t in mgr.list_open_apps(agent_id)
                      if t.app_id == "__context_window__")
            assert cw.is_persistent
            params = json.loads(cw.params) if isinstance(cw.params, str) else cw.params
            assert params["max_tokens"] == 1234
            assert isinstance(params["used_tokens"], int)

            # a fresh build keeps the budget and leaves a numeric used count
            mgr.get_agent_context(
                agent_id, show_context_window=True, context_window=1234,
            )
            cw = next(t for t in mgr.list_open_apps(agent_id)
                      if t.app_id == "__context_window__")
            params = json.loads(cw.params) if isinstance(cw.params, str) else cw.params
            assert params["max_tokens"] == 1234
            assert isinstance(params["used_tokens"], int)
        finally:
            stop_services(services)
