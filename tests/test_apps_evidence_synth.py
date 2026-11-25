"""evidence_synth: manifest validity + one real open/execute through the simulator.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
mine candidate claims from a tiny inline passage with the ``extract`` lens, and
confirm the result flows back through _dispatch exactly as a human would drive
`python -m cli_service.server -s`.

The open result carries only status + app_id (the open interface shows the
pending request, "not executed yet"). The claims belong to execute and are
asserted there only. Structure is observed, not wording.
"""

from __future__ import annotations

import logging

from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_TEXT = (
    "The schema reliably enables ACID transactions across every distributed node "
    "in the production cluster, which is our key finding. Joins are surprisingly "
    "fast on very large datasets according to the benchmark results that were "
    "published last year by the maintainers."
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
    assert check_manifest("evidence_synth") == []


def test_open_execute_and_observe(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "evidence_synth")

        # Protocol loop: open returns only status + app_id. No claims are
        # asserted here -- the open interface shows "not executed yet".
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "evidence_synth",
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "evidence_synth"

        # Real execute through the simulator path (the human simulation loop).
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "evidence_synth",
            "action": {"mode": "extract", "text": _TEXT},
        }), "execute")
        assert executed["success"] is True
        assert executed["mode"] == "extract"
        assert executed["counts"]["claim_count"] == 2
        assert len(executed["rows"]) == 2
        assert isinstance(executed["verdict"], str) and executed["verdict"]
        assert isinstance(executed["handoff"], str) and executed["handoff"]
    finally:
        stop_services(services)


def test_unknown_mode_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "evidence_synth")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "evidence_synth",
            "action": {"mode": "bogus"},
        }), "execute")
        assert executed["success"] is False
        assert "mode" in executed["error"]
    finally:
        stop_services(services)
