"""handoff_card: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, capture a named card from explicit values, and confirm results flow back
through _dispatch exactly as a human would drive `python -m cli_service.server -s`.
The open interface only shows the pending request; the card appears after execute.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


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
    assert check_manifest("handoff_card") == []


def test_open_execute_and_capture() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "handoff_card")

            # Open the tab (protocol loop step). Assert only the open contract;
            # the captured card is not on the pre-execute interface.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "handoff_card",
                "params": {"op": "capture", "name": "k1", "value": {"status": "opened", "path": "/tmp/a"}},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "handoff_card"

            # Real execute through the simulator path.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "handoff_card",
                "action": {"op": "capture", "name": "k1", "value": {"status": "opened", "path": "/tmp/a"}},
            }), "execute")
            assert executed["success"] is True
            assert executed["card_count"] == 1
            assert executed["cards"][0]["name"] == "k1"
            assert executed["cards_state"]["k1"]["status"] == "opened"
        finally:
            stop_services(services)


def test_unknown_card_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "handoff_card")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "handoff_card",
                "action": {"op": "get", "name": "missing"},
            }), "execute")
            assert executed["success"] is False
            assert "Unknown card" in executed["error"]
        finally:
            stop_services(services)
