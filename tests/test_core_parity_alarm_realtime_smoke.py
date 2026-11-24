"""Smoke: real-type alarm progression is identical through both dispatch paths.

``test_core_alarm_progression.py`` pins the AlarmService's real-clock -> agent-
clock mapping directly, and ``test_core_parity_time_commands.py`` pins that both
paths persist the same ``time_type``. This file closes the seam between them: a
``set_alarm`` with ``time_type: "real"`` driven through ``_dispatch`` and through
``AgentRunner`` must store the same converted agent-time and fire at the same
clock advance.

Observations are stored state only (time_type, converted offsets, triggered
ids), never log or banner wording.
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
        return
    agent = services["agent_mgr"].get_agent(aid)
    _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def test_real_type_alarm_converts_and_fires_on_both_paths() -> None:
    """A real-clock alarm set via either path fires at the same agent clock."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()  # drive checks explicitly
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            real_now = datetime.datetime.now(datetime.timezone.utc)
            time_svc.set_config(
                real_epoch=real_now.isoformat(),
                agent_epoch=real_now.isoformat(), ratio=5.0,
            )
            target = (real_now + datetime.timedelta(seconds=2)).isoformat()

            ids: dict[str, str] = {}
            aids: dict[str, str] = {}
            stored: dict[str, str] = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"realtime-alarm-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": target,
                    "time_type": "real", "message": "m",
                })
                rows = alarms.list_alarms(aid)
                assert len(rows) == 1
                assert rows[0]["time_type"] == "real"
                assert rows[0]["message"] == "m"
                assert alarms.check_alarms(aid) == []  # not due yet
                ids[path] = rows[0]["id"]
                aids[path] = aid
                stored[path] = rows[0]["alarm_time"]

            # The two paths must have stored equivalent converted agent-times.
            offsets = {
                path: (datetime.datetime.fromisoformat(t) - time_svc.now()).total_seconds()
                for path, t in stored.items()
            }
            assert abs(offsets["sim"] - offsets["run"]) < 1.0
            assert 7 <= offsets["run"] <= 11  # ~2 real s x ratio 5

            # Move the real epoch back 3 s -> ~15 agent s: both alarms fire.
            time_svc.set_config(
                real_epoch=(real_now - datetime.timedelta(seconds=3)).isoformat())
            for path in ("sim", "run"):
                agent_id = aids[path]
                assert [a["id"] for a in alarms.check_alarms(agent_id)] == [ids[path]]
                assert [a["id"] for a in alarms.get_triggered_alarms(agent_id)] == [ids[path]]
        finally:
            stop_services(services)
