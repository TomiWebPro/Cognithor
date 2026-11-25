"""Alarm progression: a due alarm must reach the rebuilt world on both paths.

Service-level smokes pin pending → triggered with a moving agent clock, and a
runner-only smoke pins the ringing banner in the delivered prompt. This file
closes the seam between them: set a clamped alarm through ``_dispatch`` and
through ``AgentRunner.run``, advance the simulated clock past its due time, and
check that each path's *saved context* carries the fired alarm the same way —
then that the next unacknowledged turn downgrades to the compact reminder on
both paths.

Observations are ids/counts and a marker we supplied — never banner wording.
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
from log_service import DbLogHandler

MARKER = "RING-Z"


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


class _Tracker:
    def record_run(self, **kwargs):
        pass


class _QuietEndpoint:
    """A turn with no commands: the alarm must come from the rebuilt context."""

    def __init__(self):
        self.tracker = _Tracker()

    def chat(self, *args, **kwargs):
        return "ok", None


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=_QuietEndpoint(),
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _command(services: dict, aid: str, path: str, payload: dict):
    if path == "sim":
        return dispatch(services, aid, payload)
    agent = services["agent_mgr"].get_agent(aid)
    return _runner(services)._handle_commands_in_order(
        json.dumps(payload), agent, aid)


def _turn(services: dict, aid: str, path: str) -> None:
    """Drive one no-command turn through the full path."""
    if path == "sim":
        dispatch(services, aid, {"command": "context"})
    else:
        _runner(services).run(aid)


def _saved_context(services: dict, aid: str) -> str:
    row = services["svc"].query_one(
        "SELECT last_context FROM agents WHERE agent_id = ?", (aid,)
    )
    return row["last_context"] or "" if row else ""


def _notification(saved: str) -> str:
    """Only the alarm-notification prefix, before the first rendered tab.

    The simulator also records a `user` past action for the set_alarm command;
    the runner does not. That known history difference would put the message
    marker in the simulator's `[Past Actions]` tab on every later turn, so the
    notification is read from the prefix the two paths share structurally.
    """
    return saved.split("[tab ", 1)[0]


def _has_error(observation) -> bool:
    if isinstance(observation, tuple):
        # _handle_commands_in_order returns (response, wait, results, result_only)
        observation = observation[2]
    elif isinstance(observation, dict):
        observation = observation.get("command_results", [])
    for result in observation:
        data = result.get("data") if isinstance(result, dict) else None
        if isinstance(data, dict) and "error" in data:
            return True
    return False


def test_fired_alarm_reaches_saved_context_on_both_paths() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            anchor = dt.datetime.now(dt.timezone.utc)
            time_svc.set_config(real_epoch=anchor.isoformat(),
                                agent_epoch=anchor.isoformat(), ratio=1.0)
            due = (anchor + dt.timedelta(seconds=2)).isoformat()

            ids, alarm_ids = {}, {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"ring-{path}").agent_id
                ids[path] = aid
                _command(services, aid, path, {
                    "command": "set_alarm", "time": due,
                    "message": MARKER + "x" * 700,
                })
                rows = alarms.list_alarms(aid)
                assert len(rows) == 1
                assert len(rows[0]["message"]) == 500  # clamp on both paths
                alarm_ids[path] = rows[0]["id"]
                assert alarms.count_pending_alarms(aid) == 1

            # Move the agent clock past the due time for both agents at once.
            time_svc.set_config(
                agent_epoch=(anchor + dt.timedelta(seconds=5)).isoformat())

            first, second = {}, {}
            for path in ("sim", "run"):
                aid, alarm_id = ids[path], alarm_ids[path]
                _turn(services, aid, path)
                notice = _notification(_saved_context(services, aid))
                first[path] = (
                    alarms.count_pending_alarms(aid),
                    alarm_id in alarms.get_triggered_alarm_ids(aid, limit=5),
                    alarm_id in notice,
                    MARKER in notice,
                )

                # A second unacknowledged turn keeps the id discoverable but
                # drops the full alarm message from the rebuilt context.
                _turn(services, aid, path)
                notice_again = _notification(_saved_context(services, aid))
                second[path] = (alarm_id in notice_again, MARKER in notice_again)

            assert first["sim"] == first["run"]
            assert second["sim"] == second["run"]
            assert first["run"] == (0, True, True, True)
            assert second["run"] == (True, False)
        finally:
            stop_services(services)


def test_acknowledge_without_id_is_a_clean_error_on_both_paths() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"ack-missing-{path}").agent_id
                observation = _command(
                    services, aid, path, {"command": "acknowledge_alarm"})
                observed[path] = (
                    _has_error(observation),
                    services["alarm_svc"].list_alarms(aid),
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (True, [])
        finally:
            stop_services(services)
