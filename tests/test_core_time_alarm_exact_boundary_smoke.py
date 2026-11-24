"""core/time alarm progression at the inclusive ``alarm_dt <= now`` boundary.

Sibling alarm smokes cover a clearly-past target (rejected on the agent clock,
inserted-already-due on the real clock) and a clearly-future target. The exact
boundary is untested from the human dispatch path: ``AlarmService.set_alarm``
rejects when ``alarm_dt <= now`` (core/time/alarm_service.py:113-115), so a
target equal to the current agent time must create no row on *either* dispatch
path, while a one-second-later target must survive and fire when the agent clock
is advanced past it.

Observations are stored rows, pending/triggered partitions and id presence in
the human-visible context — never banner wording or log text.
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
from core.time.alarm_service import collect_alarm_notification
from log_service import DbLogHandler

UTC = datetime.timezone.utc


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


def _anchor(services: dict) -> datetime.datetime:
    """Fix both epochs so now() starts at a known instant; no scheduler ticks."""
    services["alarm_scheduler"].stop()
    anchor = datetime.datetime.now(UTC).replace(microsecond=0)
    services["time_svc"].set_config(
        real_epoch=anchor.isoformat(), agent_epoch=anchor.isoformat(), ratio=1.0)
    return anchor


def _assistant_errors(services: dict, agent_id: str) -> list[dict]:
    errors = []
    for row in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict) and "error" in payload:
            errors.append(payload)
    return errors


@pytest.mark.parametrize("path", ["sim", "run"])
def test_target_equal_to_now_creates_no_row(path: str) -> None:
    """A target at the current agent instant is rejected on either path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(name=f"eqnow-{path}").agent_id
            _anchor(services)
            target = services["time_svc"].now().isoformat()
            payload = {"command": "set_alarm", "time": target, "message": "edge"}
            if path == "sim":
                dispatch(services, aid, payload)
            else:
                agent = services["agent_mgr"].get_agent(aid)
                _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)
            alarms = services["alarm_svc"]
            assert alarms.list_alarms(aid) == []
            assert alarms.count_pending_alarms(aid) == 0
            assert _assistant_errors(services, aid)
        finally:
            stop_services(services)


def test_one_second_future_target_fires_on_clock_advance() -> None:
    """A target just past the boundary stays pending, then fires and can be acked."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            anchor = _anchor(services)
            alarms = services["alarm_svc"]
            target = (services["time_svc"].now() + datetime.timedelta(seconds=1)).isoformat()

            set_result = next(
                r["data"] for r in dispatch(services, agent_id, {
                    "command": "set_alarm", "time": target, "message": "edge",
                }) if r.get("type") == "result" and r.get("command") == "set_alarm"
            )
            alarm_id = set_result["alarm_id"]
            assert alarms.count_pending_alarms(agent_id) == 1
            assert alarms.get_triggered_alarms(agent_id) == []
            assert not collect_alarm_notification(alarms, agent_id)

            # Advance the agent clock past the target; the next context rebuild a
            # human sees fires the alarm exactly once.
            services["time_svc"].set_config(
                agent_epoch=(anchor + datetime.timedelta(seconds=3)).isoformat())
            ctx = next(
                r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                if r.get("type") == "context"
            )
            assert [a["id"] for a in alarms.get_triggered_alarms(agent_id)] == [alarm_id]
            assert alarms.count_pending_alarms(agent_id) == 0
            assert alarm_id in ctx

            acked = next(
                r["data"] for r in dispatch(services, agent_id, {
                    "command": "acknowledge_alarm", "alarm_id": alarm_id,
                }) if r.get("type") == "result"
            )
            assert acked["success"] is True
            assert alarms.list_alarms(agent_id) == []
            assert not collect_alarm_notification(alarms, agent_id)
        finally:
            stop_services(services)
