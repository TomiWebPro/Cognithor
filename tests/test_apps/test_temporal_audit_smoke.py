"""temporal_audit smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage for the temporal_audit app and drives the loop a human drives in
`python -m cli_service.server -s`: open -> execute (audit one cued claim against
one dated source) -> observe the freshness verdict -> close. The claim and
source are inline, so the observation is offline and deterministic.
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

APP = "temporal_audit"
SOURCES = [
    {"id": "s1", "published": "2025-01-01", "url": "https://example.org/a"},
]
CLAIMS = [
    {"text": "Currently the service is available.", "sources": ["s1"]},
]
ACTION = {
    "op": "audit",
    "sources": SOURCES,
    "claims": CLAIMS,
    "question_as_of": "2025-01-01",
}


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
    assert check_manifest(APP) == []


def test_open_execute_observe_close() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": APP,
                "params": {"op": "audit", "sources": SOURCES, "claims": CLAIMS},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            audited = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": ACTION,
            }), "execute")
            assert audited["success"] is True
            assert audited["op"] == "audit"
            assert audited["claim_count"] == 1
            assert audited["cued_count"] == 1
            assert audited["dirty"] is False
            assert isinstance(audited["rows"], list) and len(audited["rows"]) == 1
            assert audited["rows"][0]["verdict"] == "fresh"

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
