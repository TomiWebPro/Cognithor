"""reminder: manifest validity + one real simulated-time execute.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, set a short reminder, advance the agent's simulated clock through
TimeService (no real sleep), and observe the fire through _dispatch. The open
result carries only status/app_id; fired state appears on execute. No wording
is asserted.
"""

from __future__ import annotations

import datetime
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _advance_agent_clock(services: dict, seconds: int) -> None:
    """Jump the agent clock forward through TimeService (simulated time)."""
    time_svc = services["time_svc"]
    agent_epoch = datetime.datetime.fromisoformat(time_svc.get_config().agent_epoch)
    time_svc.set_config(agent_epoch=(agent_epoch + datetime.timedelta(seconds=seconds)).isoformat())


def test_manifest_valid() -> None:
    assert check_manifest("reminder") == []


def test_open_set_advance_check_fires() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "reminder")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "reminder",
                "tab_label": "Standup",
                "params": {"action": "list"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "reminder"

            created = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "tab_label": "Standup",
                "action": {"action": "set", "in": "1s", "message": "standup"},
            }), "execute")
            assert created["success"] is True
            assert created["action"] == "set"
            assert created["alarm_id"]
            assert created["due_at"]

            # Simulated-time observation: push the agent clock past the due time.
            _advance_agent_clock(services, 30)
            checked = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "tab_label": "Standup",
                "action": {"action": "check"},
            }), "execute")
            assert checked["success"] is True
            assert checked["fired_count"] >= 1
            assert created["alarm_id"] in {f["alarm_id"] for f in checked["fired"]}
        finally:
            stop_services(services)


def test_set_without_message_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "reminder")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "action": {"action": "set", "in": "10m", "message": ""},
            }), "execute")
            assert executed["success"] is False
            assert isinstance(executed["error"], str) and executed["error"]
        finally:
            stop_services(services)
