"""call_site_audit: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, audit real call sites of a target function in a small Python file, then
observe a clean missing-func error path. Results flow back through _dispatch
exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_SOURCE = "def client():\n    process('a', 'b')\n"


@pytest.fixture(autouse=True)
def _isolate_root_logging():
    """make_services attaches a DbLogHandler; do not leak it into a later test."""
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)


def test_manifest_valid() -> None:
    assert check_manifest("call_site_audit") == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "calls.py").write_text(_SOURCE)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "call_site_audit")

            # open a tab (protocol loop step): status + app_id only. The open
            # interface shows "Not executed yet"; results appear after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "call_site_audit",
                "tab_label": "calls smoke",
                "params": {"op": "audit"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "call_site_audit"

            # real execute: audit a guarded file for calls to process(a, b).
            audited = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "call_site_audit",
                "tab_label": "calls smoke",
                "action": {
                    "op": "audit",
                    "func": "process",
                    "required_pos": 2,
                    "working_dir": str(tmp),
                },
            }), "execute")
            assert audited["success"] is True
            assert audited["op"] == "audit"
            assert audited["func"] == "process"
            assert audited["call_count"] >= 1
            assert audited["safe"] is True
            assert audited["unsafe_count"] == 0
        finally:
            stop_services(services)


def test_missing_func_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "call_site_audit")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "call_site_audit",
                "action": {"op": "audit", "working_dir": str(tmp)},
            }), "execute")
            assert executed["success"] is False
            assert "func" in executed["error"]
        finally:
            stop_services(services)
