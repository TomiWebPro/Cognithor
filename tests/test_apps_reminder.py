"""reminder: manifest validity + one real set/check through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
set a 1s reminder, let the agent's simulated clock advance, check that it came
due, acknowledge it, and confirm results flow back through _dispatch as a human
drives `python -m cli_service.server -s`.
"""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("reminder") == []


def test_set_check_fires() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "reminder")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": "reminder",
                "tab_label": "Alerts", "params": {},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "reminder"

            setted = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "reminder", "tab_label": "Alerts",
                "action": {"action": "set", "in": "1s", "message": "standup in one second"},
            }), "execute")
            assert setted["success"] is True
            assert setted["alarm_id"]

            # simulated-time observation: agent clock advances in real time at
            # ratio 1, so a 1s reminder is due shortly after it was set.
            time.sleep(1.3)
            checked = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "reminder", "tab_label": "Alerts",
                "action": {"action": "check"},
            }), "execute")
            assert checked["success"] is True
            assert checked["fired_count"] >= 1

            # acknowledge the fired alarm so no ringing state leaks out
            if checked["fired"]:
                dispatch(services, agent_id, {
                    "command": "acknowledge_alarm",
                    "alarm_id": checked["fired"][0]["alarm_id"],
                })
        finally:
            stop_services(services)


def test_set_without_message_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "reminder")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "reminder",
                "action": {"action": "set", "in": "10m"},
            }), "execute")
            assert executed["success"] is False
            assert "message" in executed["error"]
        finally:
            stop_services(services)
