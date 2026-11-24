"""source_appraisal: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real appraisal over one inline doc, and confirm the result flows
back through _dispatch exactly as a human would drive `python main.py -s`.

The open interface only shows the pending request; the credibility verdict
appears on the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import logging

import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_DOC = {
    "doc_id": "d1",
    "title": "A study",
    "url": "https://example.org/study",
    "text": (
        "This doi journal article presents its abstract and methods. "
        "The authors report et al results with careful statistical controls."
    ),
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
    assert check_manifest("source_appraisal") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "source_appraisal")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; the verdict appears only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "source_appraisal",
                "params": {"op": "appraise", "docs_json": [_DOC]},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "source_appraisal"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "source_appraisal",
                "action": {"op": "appraise", "docs_json": [_DOC]},
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "appraise"
            assert executed["doc_count"] == 1
            assert len(executed["results"]) == 1
            assert executed["results"][0]["doc_id"] == "d1"
            assert executed["results"][0]["credibility"] == "independent_primary"
            assert isinstance(executed["tier_counts"], dict)
        finally:
            stop_services(services)


def test_malformed_docs_json_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "source_appraisal")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "source_appraisal",
                "action": {"op": "appraise", "docs_json": "not json"},
            }), "execute")
            assert executed["success"] is False
            assert "docs_json" in executed["error"]
        finally:
            stop_services(services)
