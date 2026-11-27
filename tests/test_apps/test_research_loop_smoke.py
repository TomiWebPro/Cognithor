"""research_loop smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage and drives the loop a human drives in `python -m cli_service.server -s`:
open -> execute (one intake pass over an inline question) -> observe the
ambiguities/next_action -> close. The question is inline, so the observation is
offline and deterministic (stdlib app, no network/execution).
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

APP = "research_loop"
QUESTION = "What is the best framework and why?"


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
                "params": {"mode": "intake", "question": QUESTION},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP
            assert opened["tab_id"]

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": {"mode": "intake", "question": QUESTION},
            }), "execute")
            assert executed["success"] is True
            assert executed["mode"] == "intake"
            assert executed["op"] == "run"
            assert executed["next_action"] == "fetch"
            assert executed["counts"]["ambiguities"] == 1
            assert len(executed["rows"]) >= 1
            assert isinstance(executed["loop_state"], str)
            assert executed["loop_state"]

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
