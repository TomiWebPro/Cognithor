"""cron_job: manifest check + one real create/check through the simulator path.

One smoke per app (agent.md Testing rules): manifest validity, install, open a
tab, create a recurring job on the agent's own simulated clock, advance that
clock (no real sleeping) and check that the job fires. Open only reports status
+ app_id; firing is asserted on the execute results only. The created job is
cancelled afterwards so the observation leaves no recurring state behind.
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
    assert check_manifest("cron_job") == []


def test_open_create_check_and_cancel() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "cron_job")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "cron_job",
                "params": {},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "cron_job"

            created = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "action": {
                    "action": "create",
                    "name": "heartbeat",
                    "message": "tick",
                    "interval": "1s",
                },
            }), "execute")
            assert created["success"] is True
            job_id = created["job"]["id"]

            _advance_agent_clock(services, 5)
            checked = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "action": {"action": "check"},
            }), "execute")
            assert checked["success"] is True
            assert checked["fired_count"] >= 1
            assert any(f["id"] == job_id for f in checked["fired"])

            cancelled = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "action": {"action": "cancel", "job_id": job_id},
            }), "execute")
            assert cancelled["success"] is True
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
            assert executed.get("error")
        finally:
            stop_services(services)
