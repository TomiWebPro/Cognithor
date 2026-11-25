"""Smoke: a clamped ``set_alarm`` message survives progression on both paths.

The command clamp (500 chars), the ringing-banner clamp (80 chars) and the
pending→triggered transition live in different layers. Existing smokes pin each
layer alone; a human rehearsing a long alarm, however, crosses all three in one
session. This file drives the same clamped ``set_alarm`` through ``_dispatch``
and ``AgentRunner._handle_commands_in_order``, advances the agent clock past
the due time and compares what each path stored and fired.

Observations are structure we set — stored message length, pending/triggered
counts, banner line length and id presence — never the wording of a message.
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
from core.time.alarm_service import ALARM_MSG_CAP, collect_alarm_notification
from log_service import DbLogHandler

LONG_MESSAGE = "m" * 600
STORED_MESSAGE_CAP = 500
DUE_AHEAD_SECONDS = 60
CLOCK_ADVANCE_SECONDS = 120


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
        endpoint_mgr=None,  # _handle_commands_in_order never calls the LLM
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
    """Pin real/agent epochs together so the due boundary is deterministic."""
    anchor = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    services["time_svc"].set_config(
        real_epoch=anchor.isoformat(), agent_epoch=anchor.isoformat(), ratio=1.0,
    )
    return anchor


def _banner_body(notice: str) -> tuple[str, bool]:
    """Structural view of the fresh banner: message body and whether an id shows."""
    lines = [line for line in notice.splitlines() if "(id=" in line]
    assert len(lines) == 1
    line = lines[0].strip()
    return line.split(" (id=")[0], "(id=" in line


def test_clamped_alarm_fires_identically_on_both_paths() -> None:
    """The stored clamp and the fired banner agree across dispatch paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                anchor = _anchor_clock(services)  # reset for each path: shared time svc
                aid = services["agent_mgr"].create_agent(name=f"clamp-fire-{path}").agent_id
                due = (services["time_svc"].now()
                       + datetime.timedelta(seconds=DUE_AHEAD_SECONDS)).isoformat()
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": due, "message": LONG_MESSAGE,
                })
                rows = services["alarm_svc"].list_alarms(aid)
                assert len(rows) == 1
                stored_before = len(rows[0]["message"])
                pending_before = services["alarm_svc"].count_pending_alarms(aid)

                # Both entry points collect this once per turn; advance the agent
                # clock and call the shared collector the same way they do.
                services["time_svc"].set_config(real_epoch=(
                    anchor - datetime.timedelta(seconds=CLOCK_ADVANCE_SECONDS)).isoformat())
                notice = collect_alarm_notification(services["alarm_svc"], aid)
                body, id_visible = _banner_body(notice)

                observed[path] = (
                    stored_before,
                    pending_before,
                    len(rows[0]["id"]),
                    services["alarm_svc"].count_pending_alarms(aid),
                    len(services["alarm_svc"].get_triggered_alarms(aid)),
                    len(body),
                    body.endswith("…"),
                    id_visible,
                )
            assert observed["sim"] == observed["run"]
            stored_before, pending_before, id_len, pending_after, triggered, \
                body_len, ellipsis, id_visible = observed["run"]
            assert stored_before == STORED_MESSAGE_CAP
            assert pending_before == 1 and pending_after == 0 and triggered == 1
            assert id_len == 8 and id_visible
            assert body_len == ALARM_MSG_CAP + 1 and ellipsis
        finally:
            stop_services(services)


def test_leading_slash_set_alarm_with_long_message_creates_no_alarm() -> None:
    """A slash-prefixed name is inert on both paths, even with a long message."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"slash-clamp-{path}").agent_id
                due = (services["time_svc"].now()
                       + datetime.timedelta(seconds=DUE_AHEAD_SECONDS)).isoformat()
                _drive(services, aid, path, {
                    "command": "/set_alarm", "time": due, "message": LONG_MESSAGE,
                })
                observed[path] = (
                    len(services["alarm_svc"].list_alarms(aid)),
                    services["alarm_svc"].count_pending_alarms(aid),
                )
            assert observed["sim"] == observed["run"] == (0, 0)
        finally:
            stop_services(services)
