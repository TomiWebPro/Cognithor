"""cron_job: manifest validity + one real simulated-time observation.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, create a 1s recurring job, advance the agent's simulated clock (no real
sleeping), observe the fire through _dispatch, then cancel it so no recurring
state is left behind — exactly as a human drives the simulator.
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
    assert check_manifest("cron_job") == []


def test_create_advance_check_fires() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "cron_job")

            # A label exercises the same labeled-tab path a human drives in the
            # simulator (results must flow back into the tab via _update_tabs).
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "cron_job",
                "tab_label": "Jobs",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "cron_job"
            # KNOWN BASELINE: open hands back only the tab handle. Job/fired
            # state is produced by execute, never by the open interface.
            assert "job" not in opened
            assert "fired_count" not in opened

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
            assert created["job"]["interval_seconds"] == 1

            # simulated-time observation: push the agent clock past next_run
            _advance_agent_clock(services, 30)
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

            # leave no recurring state behind
            cancelled = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "action": {"action": "cancel", "job_id": job_id},
            }), "execute")
            assert cancelled["success"] is True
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
                "action": {"action": "cancel", "job_id": ""},
            }), "execute")
            assert executed["success"] is False
            assert "job_id" in executed["error"]
        finally:
            stop_services(services)
