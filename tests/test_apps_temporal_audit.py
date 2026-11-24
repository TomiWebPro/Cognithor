"""temporal_audit: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real temporal audit over one cued claim and one dated source,
and confirm the result flows back through _dispatch exactly as a human would
drive `python main.py -s`.

The open interface only shows the pending request; the verdict rows appear on
the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import logging

import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_SOURCES = [
    {"id": "s1", "published": "2025-01-01", "url": "https://example.org/a"},
]
_CLAIMS = [
    {"text": "Currently the service is available.", "sources": ["s1"]},
]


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
    assert check_manifest("temporal_audit") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "temporal_audit")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; the verdict rows appear only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "temporal_audit",
                "params": {"op": "audit", "sources": _SOURCES, "claims": _CLAIMS},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "temporal_audit"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "temporal_audit",
                "action": {
                    "op": "audit",
                    "sources": _SOURCES,
                    "claims": _CLAIMS,
                    "question_as_of": "2025-01-01",
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "audit"
            assert executed["claim_count"] == 1
            assert executed["cued_count"] == 1
            assert executed["dirty"] is False
            assert isinstance(executed["rows"], list) and len(executed["rows"]) == 1
            assert executed["rows"][0]["verdict"] == "fresh"
        finally:
            stop_services(services)


def test_audit_without_claims_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "temporal_audit")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "temporal_audit",
                "action": {"op": "audit", "sources": _SOURCES},
            }), "execute")
            assert executed["success"] is False
            assert "claims" in executed["error"]
        finally:
            stop_services(services)
