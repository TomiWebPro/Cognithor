"""cron_job: manifest validity + one real open/execute on simulated time.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, create a 1s recurring job, advance the agent clock (no real sleep), check
that it fired, and confirm an invalid interval fails cleanly. All through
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
    assert check_manifest("cron_job") == []


def test_open_create_check_fires_on_simulated_time() -> None:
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
                    "interval": "1s",
                },
            }), "execute")
            assert created["success"] is True
            job_id = created["job"]["id"]
            assert job_id

            _advance_agent_clock(services, 10)
            checked = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "tab_label": "Jobs",
                "action": {"action": "check"},
            }), "execute")
            assert checked["success"] is True
            assert checked["fired_count"] >= 1
            assert any(f["id"] == job_id for f in checked["fired"])

            # Leave no recurring state behind.
            dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "action": {"action": "cancel", "job_id": job_id},
            })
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
                "action": {
                    "action": "create",
                    "name": "bad",
                    "message": "should not be created",
                    "interval": "0s",
                },
            }), "execute")
            assert executed["success"] is False
            assert executed["error"]
        finally:
            stop_services(services)
