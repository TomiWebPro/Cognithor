"""reminder: manifest check + one real set/check through the simulator path.

One smoke per app (agent.md Testing rules): manifest validity, install, open a
tab, set a short one-shot reminder, advance the agent's simulated clock (no real
sleeping), and check that it fires through the authoritative alarm path. Open
only reports status + app_id; firing is asserted on the execute results only.
"""

from __future__ import annotations

import datetime as dt
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _advance_agent_clock(services: dict, seconds: int) -> None:
    """Re-anchor the authoritative clock forward on simulated time."""
    now = services["time_svc"].now()
    services["time_svc"].set_config(
        real_epoch=dt.datetime.now(dt.timezone.utc).isoformat(),
        agent_epoch=(now + dt.timedelta(seconds=seconds)).isoformat(),
        ratio=1.0,
    )


def test_manifest_valid() -> None:
    assert check_manifest("reminder") == []


def test_open_set_check_fires() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "reminder")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "reminder",
                "params": {},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "reminder"

            created = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "action": {"action": "set", "in": "30s", "message": "stand up"},
            }), "execute")
            assert created["success"] is True
            alarm_id = created["alarm_id"]

            _advance_agent_clock(services, 35)
            checked = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "action": {"action": "check"},
            }), "execute")
            assert checked["success"] is True
            assert checked["fired_count"] >= 1
            assert any(f["alarm_id"] == alarm_id for f in checked["fired"])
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
                "action": {"action": "set", "in": "30s"},
            }), "execute")
            assert executed["success"] is False
            assert executed.get("error")
        finally:
            stop_services(services)
