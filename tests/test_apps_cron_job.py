"""cron_job: manifest validity + one real simulated-time execute.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, create a recurring job on the agent clock, advance simulated time (no
real sleep) through the shared TimeService, observe the fire through
_dispatch, and confirm results flow back through the simulator path.
"""

from __future__ import annotations

import datetime
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _advance_agent_clock(services: dict, seconds: int) -> None:
    """Jump the agent epoch forward via TimeService (simulated time, no sleep)."""
    time_svc = services["time_svc"]
    agent_epoch = datetime.datetime.fromisoformat(time_svc.get_config().agent_epoch)
    shifted = agent_epoch + datetime.timedelta(seconds=seconds)
    time_svc.set_config(agent_epoch=shifted.isoformat())


def test_manifest_valid() -> None:
    assert check_manifest("cron_job") == []


def test_open_create_check_and_fire() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "cron_job")

            # open returns the tab handle; job state appears only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "cron_job",
                "tab_label": "Jobs",
                "params": {"action": "list"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "cron_job"

            # real execute through the simulator path: create a short job
            created = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "tab_label": "Jobs",
                "action": {
                    "action": "create",
                    "name": "heartbeat",
                    "message": "cron tick fired",
                    "interval": "1s",
                },
            }), "execute")
            assert created["success"] is True
            assert created["action"] == "create"
            assert created["job"]["id"]
            assert created["job"]["interval_seconds"] == 1

            # simulated-time observation: push the agent clock past next_run
            _advance_agent_clock(services, 5)
            checked = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "tab_label": "Jobs",
                "action": {"action": "check"},
            }), "execute")
            assert checked["success"] is True
            assert checked["action"] == "check"
            assert checked["fired_count"] >= 1
            assert created["job"]["id"] in {j["id"] for j in checked["fired"]}
        finally:
            stop_services(services)


def test_cancel_without_job_id_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "cron_job")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "action": {"action": "cancel"},
            }), "execute")
            assert executed["success"] is False
            assert "job_id" in executed["error"]
        finally:
            stop_services(services)
