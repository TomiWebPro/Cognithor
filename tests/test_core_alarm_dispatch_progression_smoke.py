"""Smoke: an alarm set through each dispatch path progresses identically.

core/time alarm progression is normally observed by calling ``AlarmService``
directly. This file closes the gap at the human-facing entry points: the same
``set_alarm`` command submitted through ``_dispatch`` and through
``AgentRunner._handle_commands_in_order`` must leave the same pending state,
cross the agent-clock due boundary together, and clear the same way on
``acknowledge_alarm``.

The agent clock is anchored by rewinding ``real_epoch`` so the due boundary is
deterministic. Observations are state only (alarm rows, pending/triggered ids,
agent ids) — never banner wording or log text.
"""

from __future__ import annotations

import datetime
import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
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


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,  # command handling never calls the LLM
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


def _anchor_clock(services: dict) -> datetime.datetime:
    """Pin real/agent epochs together so the clock can be rewound predictably."""
    anchor = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    services["time_svc"].set_config(
        real_epoch=anchor.isoformat(),
        agent_epoch=anchor.isoformat(),
        ratio=1.0,
    )
    return anchor


def _rewind(services: dict, anchor: datetime.datetime, seconds: int) -> None:
    """Move the agent clock ~`seconds` ahead by moving real_epoch backwards."""
    services["time_svc"].set_config(
        real_epoch=(anchor - datetime.timedelta(seconds=seconds)).isoformat()
    )


def _one_alarm(services: dict, aid: str) -> dict:
    rows = services["alarm_svc"].list_alarms(aid)
    assert len(rows) == 1, rows
    return rows[0]


def test_set_alarm_from_both_paths_reaches_same_pending_state() -> None:
    """Both paths store one pending alarm with the supplied message."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()  # drive boundary explicitly
            anchor = _anchor_clock(services)
            due = (services["time_svc"].now() + datetime.timedelta(seconds=10)).isoformat()
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"prog-set-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": due, "message": f"m-{path}",
                })
                row = _one_alarm(services, aid)
                observed[path] = (
                    row["message"],
                    row["time_type"],
                    row["triggered"],
                    services["alarm_svc"].count_pending_alarms(aid),
                )
            assert observed["sim"][1:] == observed["run"][1:] == (
                "agent", False, 1,
            )
            # Messages differ only by the per-path marker we supplied; that is
            # the state we seeded, compared for shape rather than wording.
            assert observed["sim"][0].startswith("m-")
            assert observed["run"][0].startswith("m-")
        finally:
            stop_services(services)


def test_both_paths_cross_the_due_boundary_and_acknowledge() -> None:
    """Pending -> triggered -> acknowledged is identical on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()  # drive boundary explicitly
            observed = {}
            for path in ("sim", "run"):
                # Reset the clock per path: the previous path rewound it to
                # cross its own boundary, which would make a shared due target
                # already-past for this path's set_alarm.
                anchor = _anchor_clock(services)
                due = (services["time_svc"].now() + datetime.timedelta(seconds=10)).isoformat()
                aid = services["agent_mgr"].create_agent(
                    name=f"prog-ack-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": due, "message": "due",
                })
                alarm_id = _one_alarm(services, aid)["id"]

                # Not yet due: no trigger, still pending.
                _rewind(services, anchor, 8)
                before = [a["id"] for a in services["alarm_svc"].check_alarms(aid)]
                before_pending = services["alarm_svc"].count_pending_alarms(aid)

                # Cross the boundary: fires once, then idempotent.
                _rewind(services, anchor, 12)
                fired = [a["id"] for a in services["alarm_svc"].check_alarms(aid)]
                again = [a["id"] for a in services["alarm_svc"].check_alarms(aid)]
                after_pending = services["alarm_svc"].count_pending_alarms(aid)
                triggered = [
                    a["id"] for a in services["alarm_svc"].get_triggered_alarms(aid)
                ]

                # Acknowledge through the same path that created it.
                _drive(services, aid, path, {
                    "command": "acknowledge_alarm", "alarm_id": alarm_id,
                })

                # Ids are per-alarm random, so compare their structure relative
                # to this path's alarm rather than the literal strings.
                def norm(ids: list[str]) -> list[str]:
                    return ["A" if i == alarm_id else "?" for i in ids]

                observed[path] = (
                    norm(before), before_pending,
                    norm(fired), norm(again), after_pending, norm(triggered),
                    len(services["alarm_svc"].list_alarms(aid)),
                )

            assert observed["sim"] == observed["run"]
            for before, before_pending, fired, again, after_pending, triggered, remaining in observed.values():
                assert before == []
                assert before_pending == 1
                assert fired == ["A"]       # crosses the boundary once
                assert again == []          # idempotent second check
                assert triggered == ["A"]   # stays discoverable until ack
                assert after_pending == 0
                assert remaining == 0  # acknowledged alarm removed
        finally:
            stop_services(services)
