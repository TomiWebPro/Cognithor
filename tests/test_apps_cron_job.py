"""cron_job: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): open a tab, create a 1s recurring
job, advance the agent's own clock (no real-time sleep), check that it fired,
and confirm the result flows back through _dispatch. The open interface only
shows the pending request; fired jobs are asserted on the execute result.
"""

from __future__ import annotations

import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("cron_job") == []


def test_open_create_and_fire_on_simulated_time() -> None:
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

            # Simulated time: jump the agent clock past the first run instead
            # of sleeping in real time. _agent_now reads time_config from the
            # same DB, so the check observes the advanced clock immediately.
            cfg = services["time_svc"].get_config()
            advanced = datetime.fromisoformat(cfg.agent_epoch) + timedelta(seconds=120)
            services["time_svc"].set_config(agent_epoch=advanced.isoformat())

            checked = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "tab_label": "Jobs",
                "action": {"action": "check"},
            }), "execute")
            assert checked["success"] is True
            assert checked["fired_count"] >= 1
            assert any(f["id"] == job_id for f in checked["fired"])
        finally:
            stop_services(services)


def test_cancel_unknown_job_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "cron_job")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "action": {"action": "cancel", "job_id": "no-such-job"},
            }), "execute")
            assert executed["success"] is False
            assert "not found" in executed["error"]
        finally:
            stop_services(services)
