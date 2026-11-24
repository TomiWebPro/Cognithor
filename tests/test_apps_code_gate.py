"""code_gate: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, run the ingest lens over benign inline text (real execute), then observe a
clean unknown-mode error path. Results flow back through _dispatch exactly as
a human would drive `python main.py -s`.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


@pytest.fixture(autouse=True)
def _isolate_root_logging():
    """make_services attaches a DbLogHandler; do not leak it into a later test."""
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)


def test_manifest_valid() -> None:
    assert check_manifest("code_gate") == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "code_gate")

            # open a tab (protocol loop step): status + app_id only. The open
            # interface shows "Not executed yet"; results appear after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "code_gate",
                "tab_label": "gate smoke",
                "params": {"mode": "ingest"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "code_gate"

            # real execute: ingest benign text; no injection rule should fire.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "code_gate",
                "tab_label": "gate smoke",
                "action": {"mode": "ingest", "text": "all systems nominal"},
            }), "execute")
            assert executed["success"] is True
            assert executed["mode"] == "ingest"
            assert executed["clean"] is True
            assert executed["finding_count"] == 0
        finally:
            stop_services(services)


def test_unknown_mode_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "code_gate")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "code_gate",
                "action": {"mode": "bogus", "text": "all systems nominal"},
            }), "execute")
            assert executed["success"] is False
            assert "mode" in executed["error"]
        finally:
            stop_services(services)
