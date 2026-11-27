"""notify smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage for the mem-owned notify app and drives the loop a human drives in
`python -m cli_service.server -s`: open -> send -> observe via list -> close.
Only the offline outbox actions are exercised; `flush` (webhook POST) is
deliberately not driven so the smoke stays deterministic and offline.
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
    assert check_manifest("notify") == []


def test_open_execute_observe_close() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "notify")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "notify",
                "tab_label": "Zebra outbox",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "notify"

            # Queue one message; no webhook is configured, so nothing leaves
            # the box and the observation stays offline.
            sent = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "notify",
                "tab_label": "Zebra outbox",
                "action": {"action": "send", "title": "smoke", "message": "zebra notify token"},
            }), "execute")
            assert sent["success"] is True
            assert sent["action"] == "send"
            assert sent["queued"] is True
            entry_id = sent["id"]
            assert entry_id
            assert sent["agent_id"] == agent_id
            assert sent["outbox_count"] >= 1

            # Observe the queued entry through the authoritative list path.
            listed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "notify",
                "tab_label": "Zebra outbox",
                "action": {"action": "list"},
            }), "execute")
            assert listed["success"] is True
            assert listed["action"] == "list"
            assert listed["agent_id"] == agent_id
            assert any(
                e["id"] == entry_id and e["message"] == "zebra notify token"
                for e in listed["outbox"]
            )

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
