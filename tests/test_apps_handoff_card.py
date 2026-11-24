"""handoff_card: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, capture one named card from an explicit value, and confirm the card state
flows back through _dispatch exactly as a human would drive `python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
captured card appears on the execute result. Tests observe structure, not
wording.
"""

from __future__ import annotations

import logging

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


def test_open_execute_and_observe(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "handoff_card")

        # open a tab (protocol loop step). The open interface only shows the
        # pending request; the captured card appears only after execute.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "handoff_card",
            "params": {"op": "list"},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "handoff_card"

        # real execute through the simulator path (offline capture path)
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "handoff_card",
            "action": {
                "op": "capture",
                "name": "s1",
                "value": {"match_count": 3, "path": "/tmp/a"},
            },
        }), "execute")
        assert executed["success"] is True
        assert executed["op"] == "capture"
        assert executed["card_count"] == 1
        assert executed["cards"][0]["name"] == "s1"
        assert executed["cards"][0]["fields"]["match_count"] == 3
        assert executed["cards_state"]["s1"]["path"] == "/tmp/a"
    finally:
        stop_services(services)


def test_get_unknown_card_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "handoff_card")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "handoff_card",
            "action": {"op": "get", "name": "missing"},
        }), "execute")
        assert executed["success"] is False
        assert "card" in executed["error"]
    finally:
        stop_services(services)
