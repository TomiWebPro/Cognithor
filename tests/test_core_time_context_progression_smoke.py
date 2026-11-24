"""Smoke: alarm progression and context-window build state edges.

core/time advances an alarm pending -> fired -> acknowledged across dispatch
turns, and core/app's context build creates/removes system tabs from visibility
flags and ephemerally compacts oversized app tabs under a char budget. Sibling
files cover the direct service methods; this file observes those transitions
through the human-facing dispatch path and the assembled tab state.

Assertions are on state we supplied (alarm rows, open-tab ids, stored interface
text, relative context length) — never on the wording of a rendered message.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from core.app.app_manager import AppHandler
from log_service import DbLogHandler

APP = "list_directory"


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


class _BigInterfaceHandler(AppHandler):
    """Deterministic large app interface for budget-compaction observation."""

    def generate_interface(self, params, tab_label=None):
        return "[big]\n" + "z" * 4000


def test_alarm_pending_fired_acknowledged_through_dispatch() -> None:
    """A future alarm fires once on the next turn and clears on acknowledge."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            now = services["time_svc"].now()
            future = (now + datetime.timedelta(seconds=10)).isoformat()
            set_result = dispatch(services, agent_id, {
                "command": "set_alarm", "time": future, "message": "tick",
            })
            assert any(r.get("command") == "set_alarm"
                       and r.get("data", {}).get("success")
                       for r in set_result)
            alarm_id = services["alarm_svc"].get_pending_alarms(agent_id)[0]["id"]
            assert services["alarm_svc"].get_triggered_alarms(agent_id) == []

            # Advance the agent clock past the alarm, then build a turn: the
            # dispatch path fires due alarms exactly once.
            services["time_svc"].set_config(
                agent_epoch=(now + datetime.timedelta(seconds=60)).isoformat())
            dispatch(services, agent_id, {"command": "context"})
            triggered = services["alarm_svc"].get_triggered_alarms(agent_id)
            assert [a["id"] for a in triggered] == [alarm_id]
            assert [a["message"] for a in triggered] == ["tick"]

            ack = dispatch(services, agent_id, {
                "command": "acknowledge_alarm", "alarm_id": alarm_id,
            })
            assert any(r.get("command") == "acknowledge_alarm"
                       and r.get("data", {}).get("success")
                       for r in ack)
            assert services["alarm_svc"].get_triggered_alarms(agent_id) == []
        finally:
            stop_services(services)


def test_visibility_flag_toggle_adds_removes_time_tab() -> None:
    """Hiding then showing time rebuilds the corresponding system tab."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            mgr.get_agent_context(agent_id, show_time=False)
            assert "__time__" not in [t.app_id for t in mgr.list_open_apps(agent_id)]

            mgr.get_agent_context(agent_id, show_time=True)
            assert "__time__" in [t.app_id for t in mgr.list_open_apps(agent_id)]
        finally:
            stop_services(services)


def test_char_budget_compacts_ephemeral_interface_without_persisting() -> None:
    """A low budget shortens the assembled context but never stores the trim."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            mgr = services["app_tab_mgr"]
            mgr.register_handler(APP, _BigInterfaceHandler())
            mgr.open_app(agent_id, APP, is_persistent=False)

            mgr.context_char_budget = 100000
            roomy = mgr.get_agent_context(agent_id)
            mgr.context_char_budget = 300
            tight = mgr.get_agent_context(agent_id)

            assert len(tight) < len(roomy)
            # Ephemeral tab UI is derived, never written to interface_text.
            tab = next(t for t in mgr.list_open_apps(agent_id) if t.app_id == APP)
            assert not (tab.interface_text or "")
        finally:
            stop_services(services)
