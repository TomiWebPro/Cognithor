"""cron_job smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage and drives the loop a human drives in `python -m cli_service.server -s`:
open -> execute -> observe the job state -> close. A unique job name keeps the
observation deterministic; a one-day interval guarantees the check does not
fire so the loop stays offline and time-independent.
"""

from __future__ import annotations

import logging
import sys
import tempfile
from pathlib import Path

# Tests in this sub-directory need the shared helpers on sys.path explicitly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app_check import (  # noqa: E402
    check_manifest,
    dispatch,
    install_app,
    make_services,
    result_of,
    stop_services,
)


@pytest.fixture(autouse=True)
def _isolate_root_logging():
    """make_services attaches a DbLogHandler per call; drop handlers added by
    this test so a later test cannot log into a deleted temp DB and recurse."""
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)


def test_manifest_valid() -> None:
    assert check_manifest("cron_job") == []


def test_open_execute_observe_close() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "cron_job")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "cron_job",
                "tab_label": "Zebra jobs",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "cron_job"

            # Create a long-interval job so a check will not fire it.
            created = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "tab_label": "Zebra jobs",
                "action": {
                    "action": "create",
                    "name": "zebra-cron-probe",
                    "message": "zebra milestone",
                    "interval": "1d",
                },
            }), "execute")
            assert created["success"] is True
            assert created["action"] == "create"
            job = created["job"]
            job_id = job["id"]
            assert job["name"] == "zebra-cron-probe"
            assert job["interval_seconds"] == 86400
            assert job["enabled"] is True
            assert created["agent_id"] == agent_id

            # Observe the job via list: the created id is present and scoped.
            listed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "tab_label": "Zebra jobs",
                "action": {"action": "list"},
            }), "execute")
            assert listed["success"] is True
            assert listed["action"] == "list"
            assert listed["agent_id"] == agent_id
            assert any(j["id"] == job_id for j in listed["jobs"])

            # A check finds no due job (1d interval) and reports a bounded wait.
            checked = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "tab_label": "Zebra jobs",
                "action": {"action": "check"},
            }), "execute")
            assert checked["success"] is True
            assert checked["action"] == "check"
            assert checked["fired_count"] == 0
            assert checked["agent_id"] == agent_id
            assert checked["next_run_in_seconds"] >= 1

            # Cancel the created job by id.
            cancelled = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "cron_job",
                "tab_label": "Zebra jobs",
                "action": {"action": "cancel", "job_id": job_id},
            }), "execute")
            assert cancelled["success"] is True
            assert cancelled["action"] == "cancel"
            assert cancelled["job_id"] == job_id

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
