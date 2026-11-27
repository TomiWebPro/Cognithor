"""source_compare smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage for the source_compare app and drives the loop a human drives in
`python -m cli_service.server -s`: open -> execute (compare two inline texts)
-> observe (agree/contradict rows) -> close. Both texts are inline, so the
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

APP = "source_compare"
TEXT_A = (
    "The satellite rose to a higher orbit. "
    "Telemetry data was collected in June 2025."
)
TEXT_B = (
    "The satellite fell to a lower orbit. "
    "Telemetry data was collected in June 2025."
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
    assert check_manifest(APP) == []


def test_open_execute_observe_close() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": APP,
                "params": {"op": "compare"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            compared = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": {
                    "op": "compare",
                    "text_a": TEXT_A,
                    "text_b": TEXT_B,
                },
            }), "execute")
            assert compared["success"] is True
            assert compared["op"] == "compare"
            assert compared["has_conflict"] is True
            assert compared["contradict_count"] >= 1
            assert any(row["kind"] == "contradict" for row in compared["rows"])
            assert "evidence_matrix" in compared["compare_hint"]

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
