"""cron_job: manifest validity + one real create/check through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
create a 1s recurring job, let the agent's simulated clock advance, check that it
fired, cancel it, and confirm results flow back through _dispatch as a human drives
`python -m cli_service.server -s`.
"""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("cron_job") == []


def test_create_check_fires_and_cancel() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "cron_job")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": "cron_job",
                "tab_label": "Jobs", "params": {},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "cron_job"

            created = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "cron_job", "tab_label": "Jobs",
                "action": {"action": "create", "name": "heartbeat",
                           "message": "cron tick fired", "interval": "1s"},
            }), "execute")
            assert created["success"] is True
            job_id = created["job"]["id"]
            assert job_id

            # simulated-time observation: the agent clock advances in real time
            # at ratio 1, so a 1s job is due shortly after creation.
            time.sleep(1.3)
            checked = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "cron_job", "tab_label": "Jobs",
                "action": {"action": "check"},
            }), "execute")
            assert checked["success"] is True
            assert checked["fired_count"] >= 1

            # leave no recurring state behind
            cancelled = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "cron_job",
                "action": {"action": "cancel", "job_id": job_id},
            }), "execute")
            assert cancelled["success"] is True
        finally:
            stop_services(services)


def test_invalid_interval_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "cron_job")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "cron_job",
                "action": {"action": "create", "name": "bad", "interval": "not-a-duration"},
            }), "execute")
            assert executed["success"] is False
            assert "interval" in executed["error"]
        finally:
            stop_services(services)
