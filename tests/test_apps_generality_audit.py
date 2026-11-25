"""generality_audit: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, audit claim scope against evidence, and confirm results flow back through
_dispatch exactly as a human would drive `python -m cli_service.server -s`.
The open interface only shows the pending request; findings appear after execute.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

EVIDENCE = [{"id": "e1", "text": "In a sample of 10 users, 8 liked X.", "population": "sample"}]
CLAIMS = [{"id": "c1", "text": "All users like X.", "evidence": ["e1"]}]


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


def test_open_execute_and_audit() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "generality_audit")

            # Open the tab (protocol loop step). Assert only the open contract;
            # the audit findings are not on the pre-execute interface.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "generality_audit",
                "params": {"op": "audit", "evidence": EVIDENCE, "claims": CLAIMS},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "generality_audit"

            # Real execute through the simulator path.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "generality_audit",
                "action": {"op": "audit", "evidence": EVIDENCE, "claims": CLAIMS},
            }), "execute")
            assert executed["success"] is True
            assert executed["dirty"] is True
            assert executed["overgeneralized_count"] == 1
            assert executed["rows"][0]["verdict"] == "overgeneralized"
            assert executed["rewrite_params"]
        finally:
            stop_services(services)


def test_empty_evidence_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "generality_audit")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "generality_audit",
                "action": {"op": "audit", "evidence": [], "claims": []},
            }), "execute")
            assert executed["success"] is False
            assert "evidence must be a non-empty JSON array" in executed["error"]
        finally:
            stop_services(services)
