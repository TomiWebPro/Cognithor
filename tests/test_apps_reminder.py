"""reminder: manifest validity + one real simulated-time observation.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, set a short reminder, advance the agent's simulated clock, then observe
it fire through _dispatch exactly as a human drives the simulator.
"""

from __future__ import annotations

import datetime
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _advance_agent_clock(services: dict, seconds: int) -> None:
    """Jump the agent clock forward in its own time_config (simulated time)."""
    svc = services["svc"]
    real = datetime.datetime.now(datetime.timezone.utc)
    agent = real + datetime.timedelta(seconds=seconds)
    for key, value in (
        ("real_epoch", real.isoformat()),
        ("agent_epoch", agent.isoformat()),
        ("ratio", "1.0"),
    ):
        svc.execute(
            "INSERT OR REPLACE INTO time_config (key, value) VALUES (?, ?)",
            (key, value),
        )


def test_manifest_valid() -> None:
    assert check_manifest("reminder") == []


def test_set_advance_check_fires() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "reminder")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "reminder",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "reminder"

            created = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "action": {"action": "set", "in": "1s", "message": "standup"},
            }), "execute")
            assert created["success"] is True
            assert created["alarm_id"]
            assert created["message"] == "standup"
            assert created["due_at"]

            # simulated-time observation: push the agent clock past the due time
            _advance_agent_clock(services, 30)
            checked = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "action": {"action": "check"},
            }), "execute")
            assert checked["success"] is True
            assert checked["fired_count"] >= 1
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
