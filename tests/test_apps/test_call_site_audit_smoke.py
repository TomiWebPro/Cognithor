"""call_site_audit smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage for the call_site_audit app and drives the loop a human drives in
`python -m cli_service.server -s`: open -> execute (audit three calls to one
target function against a two-positional signature) -> observe the ok/unsafe
classification -> close. The source is a tiny inline fixture in a temp dir, so
the observation is offline and deterministic (AST only, no execution).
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

APP = "call_site_audit"
# process(1, 2) -> ok, process(1) -> missing_required, process(1, 2, flag=True)
# -> ok because "flag" is an allowed keyword in the new signature.
SOURCE = "process(1, 2)\nprocess(1)\nprocess(1, 2, flag=True)\n"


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
        work = Path(tmp) / "work"
        work.mkdir()
        (work / "a.py").write_text(SOURCE)

        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": APP,
                "params": {
                    "func": "process", "required_pos": 2, "working_dir": str(work),
                },
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            audited = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": {
                    "func": "process",
                    "required_pos": 2,
                    "keywords": ["flag"],
                    "working_dir": str(work),
                },
            }), "execute")
            assert audited["success"] is True
            assert audited["op"] == "audit"
            assert audited["func"] == "process"
            assert audited["scanned_files"] == 1
            assert audited["call_count"] == 3
            assert audited["ok_count"] == 2
            assert audited["unsafe_count"] == 1
            assert audited["safe"] is False
            assert isinstance(audited["findings"], list) and len(audited["findings"]) == 3
            assert "a.py" in audited["unsafe_files"]
            assert isinstance(audited["focus_hint"], str) and audited["focus_hint"]

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
