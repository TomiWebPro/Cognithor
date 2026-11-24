"""reminder: manifest validity + one real simulated-time execute.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, set a short reminder, advance the agent's simulated clock (no real
sleeping) through TimeService, observe the fire through _dispatch, and confirm
results surface in the rebuilt context exactly as a human would see them.
"""

from __future__ import annotations

import datetime
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _advance_agent_clock(services: dict, seconds: int) -> None:
    """Jump the agent clock forward through TimeService (simulated time).

    Going through the service keeps its in-memory config and the time_config
    table (read by the handler context) in sync; no real sleep is involved.
    """
    time_svc = services["time_svc"]
    agent_epoch = datetime.datetime.fromisoformat(time_svc.get_config().agent_epoch)
    shifted = agent_epoch + datetime.timedelta(seconds=seconds)
    time_svc.set_config(agent_epoch=shifted.isoformat())


def test_manifest_valid() -> None:
    assert check_manifest("reminder") == []


def test_open_set_advance_check_fires() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "reminder")

            # open returns only the tab handle; fired state appears after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "reminder",
                "tab_label": "Standup",
                "params": {"action": "list"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "reminder"

            # real execute through the simulator path: set a short reminder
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

            # simulated-time observation: push the agent clock past the due time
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

            # protocol loop "see": the rebuilt context surfaces the reminder tab
            ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
            assert "reminder" in ctx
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
            assert "message" in executed["error"]
        finally:
            stop_services(services)
