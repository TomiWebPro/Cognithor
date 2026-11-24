"""generality_audit: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, audit one universally-quantified claim against sample-scoped evidence in
tiny inline payloads, and confirm the verdict flows back through _dispatch
exactly as a human would drive `python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
audit rows appear on the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import logging

from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_EVIDENCE = [{
    "id": "e1",
    "text": "In a sample of 12 users, 9 preferred the new layout.",
    "population": "sample",
}]
_CLAIMS = [{
    "id": "c1",
    "text": "All users always prefer the new layout.",
    "evidence": ["e1"],
}]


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
    assert check_manifest("generality_audit") == []


def test_open_execute_and_observe(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "generality_audit")

        # open a tab (protocol loop step). The open interface only shows the
        # pending request; the audit rows appear only after execute.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "generality_audit",
            "params": {"op": "audit"},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "generality_audit"

        # real execute through the simulator path
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "generality_audit",
            "action": {"op": "audit", "evidence": _EVIDENCE, "claims": _CLAIMS},
        }), "execute")
        assert executed["success"] is True
        assert executed["op"] == "audit"
        assert executed["dirty"] is True
        assert executed["claim_count"] == 1
        assert executed["evidence_count"] == 1
        assert executed["overgeneralized_count"] == 1
        assert executed["rows"][0]["verdict"] == "overgeneralized"
        assert isinstance(executed["rewrite_params"], str) and executed["rewrite_params"]
    finally:
        stop_services(services)


def test_empty_evidence_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "generality_audit")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "generality_audit",
            "action": {"op": "audit", "evidence": [], "claims": _CLAIMS},
        }), "execute")
        assert executed["success"] is False
        assert "evidence" in executed["error"]
    finally:
        stop_services(services)
