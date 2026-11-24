"""evidence_synth: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, mine candidate claims from a tiny inline passage with the ``extract``
lens, and confirm the result flows back through _dispatch exactly as a human
would drive `python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
claims appear on the execute result. Tests observe structure, not wording.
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

        # open a tab (protocol loop step). The open interface only shows the
        # pending request; the claims appear only after execute.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "evidence_synth",
            "params": {"mode": "extract"},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "evidence_synth"

        # real execute through the simulator path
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
