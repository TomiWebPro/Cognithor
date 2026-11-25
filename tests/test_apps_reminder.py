"""reminder: manifest validity + one real open/execute on simulated time.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, set a 1s reminder, advance the agent clock (no real sleep), check that it
came due, and confirm a set without a message fails cleanly. All through
tests/app_check.py's _dispatch path.
"""

from __future__ import annotations

import datetime as dt
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _advance_agent_clock(services: dict, seconds: int) -> None:
    """Jump the agent's own simulated clock forward by re-basing its epochs.

    TimeService maps agent_time = agent_epoch + (real_now - real_epoch) * ratio.
    Re-basing agent_epoch to the current agent time and real_epoch to `seconds`
    ago advances the agent clock without sleeping in real time.
    """
    time_svc = services["time_svc"]
    agent_now = time_svc.now()
    real_now = dt.datetime.now(dt.timezone.utc)
    time_svc.set_config(
        real_epoch=(real_now - dt.timedelta(seconds=seconds)).isoformat(),
        agent_epoch=agent_now.isoformat(),
        ratio=1.0,
    )


def test_manifest_valid() -> None:
    assert check_manifest("reminder") == []


def test_open_set_check_fires_on_simulated_time() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "reminder")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "reminder",
                "tab_label": "Reminders",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "reminder"

            created = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "tab_label": "Reminders",
                "action": {"action": "set", "in": "1s", "message": "smoke reminder"},
            }), "execute")
            assert created["success"] is True
            alarm_id = created["alarm_id"]
            assert alarm_id

            _advance_agent_clock(services, 10)
            checked = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "tab_label": "Reminders",
                "action": {"action": "check"},
            }), "execute")
            assert checked["success"] is True
            assert checked["fired_count"] >= 1
            assert any(f["alarm_id"] == alarm_id for f in checked["fired"])

            # Leave no pending state behind.
            dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "action": {"action": "cancel", "alarm_id": alarm_id},
            })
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
                "action": {"action": "set", "in": "10m"},
            }), "execute")
            assert executed["success"] is False
            assert executed["error"]
        finally:
            stop_services(services)
