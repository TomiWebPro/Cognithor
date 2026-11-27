"""reminder smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage and drives the loop a human drives in `python -m cli_service.server -s`:
open -> execute -> observe the reminder -> close. A unique message token keeps
the observation deterministic; a ten-minute delay stays offline and
time-independent.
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
    assert check_manifest("reminder") == []


def test_open_execute_observe_close() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "reminder")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "reminder",
                "tab_label": "Zebra reminders",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "reminder"

            # Set a one-shot reminder ten minutes out (never fires during the test).
            set_result = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "tab_label": "Zebra reminders",
                "action": {
                    "action": "set",
                    "in": "10m",
                    "message": "zebra reminder token",
                },
            }), "execute")
            assert set_result["success"] is True
            assert set_result["action"] == "set"
            alarm_id = set_result["alarm_id"]
            assert alarm_id
            assert set_result["message"] == "zebra reminder token"
            assert set_result["seconds_until"] >= 1
            assert set_result["due_at"]
            assert set_result["agent_id"] == agent_id

            # Observe the reminder via list: the created alarm id is present.
            listed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "tab_label": "Zebra reminders",
                "action": {"action": "list"},
            }), "execute")
            assert listed["success"] is True
            assert listed["action"] == "list"
            assert listed["agent_id"] == agent_id
            assert any(r["alarm_id"] == alarm_id for r in listed["reminders"])

            # Cancel by alarm id through the authoritative alarm path.
            cancelled = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "tab_label": "Zebra reminders",
                "action": {"action": "cancel", "alarm_id": alarm_id},
            }), "execute")
            assert cancelled["success"] is True
            assert cancelled["action"] == "cancel"
            assert cancelled["alarm_id"] == alarm_id

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
