"""cron_job: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, create a recurring job on the agent clock, advance simulated time, check
that it fired, and confirm results flow back through _dispatch. No real sleep:
agent time is advanced through the shared TimeService config.
"""

from __future__ import annotations

import datetime
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _advance_agent_clock(services: dict, seconds: int) -> None:
    """Move the agent epoch forward without waiting in real time."""
    time_svc = services["time_svc"]
    cfg = time_svc.get_config()
    shifted = datetime.datetime.fromisoformat(cfg.agent_epoch) + datetime.timedelta(seconds=seconds)
    time_svc.set_config(agent_epoch=shifted.isoformat())


def test_manifest_valid() -> None:
    assert check_manifest("cron_job") == []


def test_open_create_check_and_fire() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "cron_job")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "cron_job",
                "tab_label": "Jobs",
                "params": {"action": "list"},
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
            assert created["action"] == "create"
            assert created["job"]["id"]
            assert created["job"]["interval_seconds"] == 1

            # Simulated-time observation: push the agent clock past next_run.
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
            assert any(j["name"] == "heartbeat" for j in checked["fired"])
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
