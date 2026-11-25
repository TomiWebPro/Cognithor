"""cron_job: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, create a recurring job, advance the agent's simulated clock (no real
sleep), check that the job fired, then cancel it so no state leaks. The open
result only carries status + app_id; fired jobs appear only on execute.
"""

from __future__ import annotations

import datetime
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _jump_agent_clock(services: dict, seconds: int) -> None:
    """Advance the authoritative agent clock deterministically via TimeService.

    The handler context builds a fresh TimeService from the shared DB on each
    call, so a config write here is visible to the next execute without any
    wall-clock sleep (and without the 1s AlarmScheduler racing the check).
    """
    now = services["time_svc"].now()
    services["time_svc"].set_config(
        agent_epoch=(now + datetime.timedelta(seconds=seconds)).isoformat()
    )


def test_manifest_valid() -> None:
    assert check_manifest("cron_job") == []


def test_create_check_fire_and_cancel() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "cron_job")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "cron_job",
                "tab_label": "Jobs",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "cron_job"

            created = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "tab_label": "Jobs",
                "action": {
                    "action": "create",
                    "name": "heartbeat",
                    "message": "cron tick fired",
                    "interval": "30s",
                },
            }), "execute")
            assert created["success"] is True
            job_id = created["job"]["id"]
            assert job_id

            _jump_agent_clock(services, 60)

            checked = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "tab_label": "Jobs",
                "action": {"action": "check"},
            }), "execute")
            assert checked["success"] is True
            assert checked["fired_count"] >= 1
            assert any(f["id"] == job_id for f in checked["fired"])
            assert checked["next_run_in_seconds"] is not None
            assert checked["_wait_seconds"] == checked["next_run_in_seconds"]

            cancelled = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "action": {"action": "cancel", "job_id": job_id},
            }), "execute")
            assert cancelled["success"] is True
            assert cancelled["job_id"] == job_id
        finally:
            stop_services(services)


def test_invalid_interval_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "cron_job")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "action": {"action": "create", "name": "bad", "interval": "nonsense"},
            }), "execute")
            assert executed["success"] is False
            assert "interval" in executed["error"]
        finally:
            stop_services(services)
