"""Smoke: alarm progression and context-window build at the human-facing loop.

core/time progression is normally observed at the service layer, and the
__context_window__ tab at the store layer. This file observes both through the
simulator/agent loop the human actually drives:

* an alarm set through ``_dispatch`` stays pending, fires once when the agent
  clock crosses its due boundary, is discoverable until acknowledged, and the
  fired state is reflected in the rebuilt context (banner on the fresh turn,
  compact reminder afterwards) — all observed as alarm ids / supplied markers,
  never as banner prose;
* rebuilding the tab-world with a changed context budget updates the single
  __context_window__ tab's stored numbers rather than duplicating it.

No product code is touched; a divergence here would be reported, not patched.
"""

from __future__ import annotations

import datetime
import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, result_of, stop_services
from core.time.alarm_service import collect_alarm_notification
from log_service import DbLogHandler

MARKER = "RING-MARKER"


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


def _contexts(results: list[dict]) -> list[str]:
    return [r["content"] for r in results if r.get("type") == "context"]


def _cw_params(services: dict, agent_id: str, budget: int) -> dict:
    services["app_tab_mgr"].get_agent_context(
        agent_id,
        notes_manager=services.get("notes_manager"),
        show_context_window=True,
        context_window=budget,
    )
    tabs = [
        t for t in services["app_tab_mgr"].list_open_apps(agent_id)
        if t.app_id == "__context_window__"
    ]
    assert len(tabs) == 1, tabs
    return json.loads(tabs[0].params)


def test_alarm_progression_through_dispatch_and_rebuilt_context() -> None:
    """pending -> fired -> acknowledged is observable via _dispatch contexts."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()  # drive the boundary explicitly
            anchor = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
            services["time_svc"].set_config(
                real_epoch=anchor.isoformat(),
                agent_epoch=anchor.isoformat(),
                ratio=1.0,
            )
            due = (services["time_svc"].now() + datetime.timedelta(seconds=10)).isoformat()

            set_result = result_of(dispatch(services, agent_id, {
                "command": "set_alarm", "time": due, "message": MARKER,
            }), "set_alarm")
            assert set_result["success"] is True
            alarm_id = set_result["alarm_id"]
            assert services["alarm_svc"].count_pending_alarms(agent_id) == 1

            # Before the boundary there is no alarm notification to deliver.
            before = collect_alarm_notification(services["alarm_svc"], agent_id)
            assert before == ""

            # Cross the boundary by moving real_epoch backwards.
            services["time_svc"].set_config(
                real_epoch=(anchor - datetime.timedelta(seconds=12)).isoformat()
            )
            fresh = collect_alarm_notification(services["alarm_svc"], agent_id)
            assert MARKER in fresh
            assert alarm_id in fresh
            fired = "\n".join(_contexts(dispatch(services, agent_id, {"command": "context"})))
            # Issue #277: the fired context no longer echoes the submitted
            # command as a YOU row, and the HARNESS outcome row renders
            # truncated before the message — the full message was already
            # observed on the fresh banner above. The fired alarm stays
            # discoverable by id through the compact reminder.
            assert alarm_id in fired
            assert services["alarm_svc"].count_pending_alarms(agent_id) == 0
            assert alarm_id in [a["id"] for a in services["alarm_svc"].get_triggered_alarms(agent_id)]

            # A second unacknowledged turn stays bounded: id discoverable,
            # full message not re-prepended (issues #076/#116).
            again = collect_alarm_notification(services["alarm_svc"], agent_id)
            assert alarm_id in again
            assert MARKER not in again

            ack = result_of(dispatch(services, agent_id, {
                "command": "acknowledge_alarm", "alarm_id": alarm_id,
            }), "acknowledge_alarm")
            assert ack["status"] == "acknowledged"
            assert services["alarm_svc"].list_alarms(agent_id) == []
            assert collect_alarm_notification(services["alarm_svc"], agent_id) == ""
        finally:
            stop_services(services)


def test_context_window_build_tracks_budget_change() -> None:
    """Rebuilding with a new budget updates the one CW tab's stored numbers."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            small = _cw_params(services, agent_id, 512)
            large = _cw_params(services, agent_id, 2048)
            assert small["max_tokens"] == 512
            assert large["max_tokens"] == 2048
            assert small["used_tokens"] > 0
            assert large["used_tokens"] > 0
        finally:
            stop_services(services)
