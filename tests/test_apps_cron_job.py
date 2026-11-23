"""cron_job: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, create a 1s recurring job, then advance the agent's OWN simulated clock
(no real sleeping) and observe the job fire on a check. Output flows back
through _dispatch exactly as a human would drive `python main.py -s`.

Per the KNOWN BASELINE (test_apps_file_search.py), open is asserted as status
opened + app_id only; fired jobs are asserted only on the execute result.
"""

from __future__ import annotations

import datetime
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _advance_agent_clock(services: dict, seconds: int) -> None:
    """Jump the agent's simulated clock forward without a real-time sleep.

    TimeService.set_config writes the new agent_epoch to the same time_config
    table the handler reads, so the app observes exactly what a human would
    after letting the agent clock run.
    """
    cfg = services["time_svc"].get_config()
    epoch = datetime.datetime.fromisoformat(cfg.agent_epoch)
    services["time_svc"].set_config(
        agent_epoch=(epoch + datetime.timedelta(seconds=seconds)).isoformat()
    )


def test_manifest_valid() -> None:
    assert check_manifest("cron_job") == []


def test_open_create_and_fires_on_agent_time() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "cron_job")

            # open a tab (protocol loop step) — open result is pre-execution
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "cron_job",
                "tab_label": "Jobs",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "cron_job"

            # one real create through the simulator path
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

            # advance the agent clock past the 1s interval, then observe the fire
            _advance_agent_clock(services, seconds=90)
            checked = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "tab_label": "Jobs",
                "action": {"action": "check"},
            }), "execute")
            assert checked["success"] is True
            assert checked["fired_count"] >= 1
            assert any(f["id"] == job_id for f in checked["fired"])

            # cancel the job so the observation leaves no recurring state behind
            result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "action": {"action": "cancel", "job_id": job_id},
            }), "execute")
        finally:
            stop_services(services)


def test_bad_interval_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "cron_job")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "action": {"action": "create", "name": "bad", "interval": "bogus"},
            }), "execute")
            assert executed["success"] is False
            assert executed["error"]
        finally:
            stop_services(services)
