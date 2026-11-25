"""cron_job: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, create a recurring job, advance the agent's simulated clock, check that
it fired, and confirm the result flows back through _dispatch exactly as a
human would drive `python main.py -s`. No real-time sleep: time is the
agent's own clock (VISION.md).
"""

from __future__ import annotations

import datetime
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("cron_job") == []


def test_open_create_check_and_fires() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "cron_job")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request ("Not executed yet"); results appear on execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "cron_job",
                "params": {"action": "list"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "cron_job"

            created = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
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

            # Advance the agent clock on the simulated TimeService (no sleeping).
            time_svc = services["time_svc"]
            ahead = time_svc.now() + datetime.timedelta(seconds=3)
            time_svc.set_config(agent_epoch=ahead.isoformat())

            checked = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "action": {"action": "check"},
            }), "execute")
            assert checked["success"] is True
            assert checked["action"] == "check"
            assert checked["fired_count"] == 1
            assert checked["fired"][0]["id"] == created["job"]["id"]
            assert checked["fired"][0]["run_count"] == 1
            assert checked["next_run_in_seconds"] is not None
            assert checked["_wait_seconds"] > 0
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
