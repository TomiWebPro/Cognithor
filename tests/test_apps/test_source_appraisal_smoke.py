"""source_appraisal smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage for the source_appraisal app and drives the loop a human drives in
`python -m cli_service.server -s`: open -> execute (appraise one inline doc)
-> observe the credibility verdict -> close. The doc is inline, so the
observation is offline and deterministic.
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

APP = "source_appraisal"
DOC = {
    "doc_id": "d1",
    "title": "A study",
    "url": "https://example.org/study",
    "text": (
        "This doi journal article presents its abstract and methods. "
        "The authors report et al results with careful statistical controls."
    ),
}
ACTION = {"op": "appraise", "docs_json": [DOC]}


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
                "params": {"op": "appraise", "docs_json": [DOC]},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            appraised = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": ACTION,
            }), "execute")
            assert appraised["success"] is True
            assert appraised["op"] == "appraise"
            assert appraised["doc_count"] == 1
            assert len(appraised["results"]) == 1
            assert appraised["results"][0]["doc_id"] == "d1"
            assert appraised["results"][0]["credibility"] == "independent_primary"
            assert isinstance(appraised["tier_counts"], dict)

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
