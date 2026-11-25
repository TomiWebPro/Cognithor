"""core/time alarm progression + core/context window build through the flows.

Siblings cover single alarms, small ringing sets, same-path ack and positive
window budgets. This file closes two flow-level gaps:

* twelve alarms firing together — the fresh banner is capped while every row is
  marked triggered, and a later turn falls back to the bounded reminder after
  some are acknowledged;
* a ``real``-type alarm set at a non-1 ratio and acknowledged on the *other*
  dispatch path, so the pending/triggered views converge;
* a negative ``context_window`` flowing through both the direct
  ``get_agent_context`` build and the simulator ``context`` command — the
  stored ``__context_window__`` params must agree.

Observations are state we seeded or stored — alarm ids/markers, triggered views
and stored params — never the wording of a rendered banner or interface.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from core.time.alarm_service import collect_alarm_notification
from log_service import DbLogHandler

FUTURE = "2099-01-01T00:00:00+00:00"
MARKERS = [f"RING-{i:02d}" for i in range(12)]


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


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, aid: str, path: str, payload: dict) -> None:
    if path == "sim":
        dispatch(services, aid, payload)
    else:
        agent = services["agent_mgr"].get_agent(aid)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def _context_text(services: dict, aid: str) -> str:
    return next(r["content"] for r in dispatch(services, aid, {"command": "context"})
                if r.get("type") == "context")


def _cw_params(services: dict, aid: str) -> dict:
    rec = next(t for t in services["app_tab_mgr"].list_open_apps(aid)
               if t.app_id == "__context_window__")
    return json.loads(rec.params)


def test_banner_caps_fresh_fire_and_reminder_stays_bounded() -> None:
    """Twelve due alarms: ten markers surface, all rows fire, later view is bounded."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            now = time_svc.now()
            ids = []
            for marker in MARKERS:
                alarm_id = alarms.set_alarm(
                    aid, (now + dt.timedelta(seconds=2)).isoformat(), message=marker)
                assert alarm_id
                ids.append(alarm_id)
            time_svc.set_config(
                agent_epoch=(now + dt.timedelta(seconds=5)).isoformat())

            first = _context_text(services, aid)
            shown = [m for m in MARKERS if m in first]
            assert len(shown) == 10
            assert len(alarms.get_triggered_alarms(aid)) == 12
            assert alarms.count_pending_alarms(aid) == 0

            # Acknowledge three of the ids that were just surfaced, then read a
            # later turn: no fresh alarms remain, so the reminder shows at most
            # three of the still-triggered ids and no full message marker.
            for alarm_id in ids[:3]:
                _drive(services, aid, "sim", {
                    "command": "acknowledge_alarm", "alarm_id": alarm_id,
                })
            # Read the notification for the next turn directly: the ack
            # dispatches above each persisted their own reminder in past
            # actions, so counting ids in a full rebuilt context would include
            # those stale copies rather than just the current reminder.
            later = collect_alarm_notification(services["alarm_svc"], aid)
            visible = [a for a in ids if a in later]
            assert len(visible) <= 3
            assert not any(m in later for m in MARKERS)
        finally:
            stop_services(services)


@pytest.mark.parametrize("set_path,ack_path", [("sim", "run"), ("run", "sim")])
def test_real_alarm_at_ratio_cross_path_ack(set_path: str, ack_path: str) -> None:
    """A real-time alarm scaled by ratio fires and acks from the other path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc = services["time_svc"]
            # Pin the real and agent epochs together so ratio scaling is the
            # only clock movement, then jump agent time forward past the alarm.
            real_now = dt.datetime.now(dt.timezone.utc)
            time_svc.set_config(
                real_epoch=real_now.isoformat(),
                agent_epoch=real_now.isoformat(),
                ratio=5.0,
            )

            aid = services["agent_mgr"].create_agent(
                name=f"real-cross-{set_path}-{ack_path}").agent_id
            target = (dt.datetime.now(dt.timezone.utc)
                      + dt.timedelta(seconds=10)).isoformat()
            _drive(services, aid, set_path, {
                "command": "set_alarm", "time": target,
                "time_type": "real", "message": "real-cross",
            })

            rows = services["alarm_svc"].list_alarms(aid)
            assert len(rows) == 1
            assert rows[0]["time_type"] == "real"
            alarm_id = rows[0]["id"]

            time_svc.set_config(agent_epoch=(
                time_svc.now() + dt.timedelta(seconds=60)
            ).isoformat())
            assert len(services["alarm_svc"].check_alarms(aid)) == 1

            _drive(services, aid, ack_path, {
                "command": "acknowledge_alarm", "alarm_id": alarm_id,
            })
            assert services["alarm_svc"].list_alarms(aid) == []
            assert services["alarm_svc"].get_pending_alarms(aid) == []
            assert services["alarm_svc"].get_triggered_alarms(aid) == []
        finally:
            stop_services(services)


def test_negative_context_window_same_stored_params() -> None:
    """A negative budget builds cleanly and stores identical CW params on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("direct", "sim"):
                aid = services["agent_mgr"].create_agent(
                    name=f"neg-cw-{path}").agent_id
                if path == "direct":
                    services["app_tab_mgr"].get_agent_context(
                        aid, show_context_window=True, context_window=-1,
                        notes_manager=services["notes_manager"],
                    )
                else:
                    services["agent_mgr"].update_agent(
                        aid, context_window=-1, show_context_window=True)
                    _context_text(services, aid)
                params = _cw_params(services, aid)
                observed[path] = (
                    params["max_tokens"],
                    isinstance(params["used_tokens"], int) and params["used_tokens"] >= 0,
                )
            assert observed["direct"] == observed["sim"]
            assert observed["sim"] == (-1, True)
        finally:
            stop_services(services)
