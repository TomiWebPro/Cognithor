"""provenance_check smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage for the provenance_check app and drives the loop a human drives in
`python -m cli_service.server -s`: open -> execute (analyze one inline source
registry with an echo chamber) -> observe the claim groups/echoes -> close.
The sources are inline, so the observation is offline and deterministic.
"""

from __future__ import annotations

import json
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

APP = "provenance_check"
SOURCES = [
    {"id": "wire1", "url": "https://wire.example/story", "claim": "X failed"},
    {
        "id": "blog2",
        "url": "https://blog.example/post",
        "cites": "wire1",
        "claim": "X failed",
    },
    {
        "id": "report3",
        "url": "https://agency.example/report",
        "origin": "agency",
        "claim": "X failed",
    },
]
ACTION = {
    "op": "analyze",
    "sources_json": json.dumps(SOURCES),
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
                "params": {},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            analyzed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": ACTION,
            }), "execute")
            assert analyzed["success"] is True
            assert analyzed["op"] == "analyze"
            assert analyzed["source_count"] == 3
            assert analyzed["claim_count"] == 1
            assert analyzed["echo_count"] == 1
            assert analyzed["clean"] is False
            assert len(analyzed["groups"]) == 1
            assert analyzed["groups"][0]["flag"] == "echo"
            assert analyzed["echoes"][0]["origin"] == "wire1"
            assert any(u["id"] == "agency" for u in analyzed["unresolved"])
            assert "source_diversity" in analyzed["diversity_hint"]

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
