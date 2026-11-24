"""provenance_check: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, analyze a tiny inline source graph, and confirm the echo-chamber verdict
flows back through _dispatch exactly as a human would drive `python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
lineage result appears on the execute result. Tests observe structure, not
wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_SOURCES = json.dumps([{"id": "a", "claim": "C"}])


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
    assert check_manifest("provenance_check") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "provenance_check")

            # open a tab (protocol loop step) — observe status/app_id only; the
            # interface shows "Not executed yet" until execute runs.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "provenance_check",
                "params": {},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "provenance_check"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "provenance_check",
                "action": {"op": "analyze", "sources_json": _SOURCES},
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "analyze"
            assert executed["source_count"] == 1
            assert executed["edge_count"] == 0
            assert executed["claim_count"] == 1
            assert executed["echo_count"] == 0
            assert executed["independent_count"] == 0
            assert executed["clean"] is True
            assert len(executed["groups"]) == 1
            assert executed["groups"][0]["roots"] == ["a"]
            assert executed["groups"][0]["flag"] == "ok"
            assert executed["echoes"] == []
            assert executed["unresolved"] == []
            assert executed["verdict_params"] == {}
            assert executed["truncated"] is False
        finally:
            stop_services(services)


def test_unknown_op_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "provenance_check")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "provenance_check",
                "action": {"op": "bogus"},
            }), "execute")
            assert executed["success"] is False
            assert "Unknown op" in executed["error"]
        finally:
            stop_services(services)
