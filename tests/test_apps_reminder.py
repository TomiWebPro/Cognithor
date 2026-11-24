"""reminder: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): open a tab, set a reminder, advance
the agent's own clock (no real-time sleep), check that it came due, and confirm
the result flows back through _dispatch. The open interface only shows the
pending request; fired reminders are asserted on the execute result.
"""

from __future__ import annotations

import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("reminder") == []


def test_open_set_and_fire_on_simulated_time() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "reminder")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "reminder",
                "tab_label": "Standup",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "reminder"

            created = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "tab_label": "Standup",
                "action": {"action": "set", "in": "60s", "message": "standup"},
            }), "execute")
            assert created["success"] is True
            alarm_id = created["alarm_id"]

            # Simulated time: jump the agent clock past the due time instead
            # of sleeping in real time. _agent_now reads time_config from the
            # same DB, so the check observes the advanced clock immediately.
            cfg = services["time_svc"].get_config()
            advanced = datetime.fromisoformat(cfg.agent_epoch) + timedelta(seconds=120)
            services["time_svc"].set_config(agent_epoch=advanced.isoformat())

            checked = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "tab_label": "Standup",
                "action": {"action": "check"},
            }), "execute")
            assert checked["success"] is True
            assert checked["fired_count"] >= 1
            assert any(f["alarm_id"] == alarm_id for f in checked["fired"])
        finally:
            stop_services(services)


def test_cancel_without_alarm_id_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "reminder")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "action": {"action": "cancel"},
            }), "execute")
            assert executed["success"] is False
            assert "alarm_id" in executed["error"]
        finally:
            stop_services(services)
