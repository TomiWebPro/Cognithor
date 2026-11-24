"""api_diff: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, snapshot the public surface of a small Python file (real execute), then
observe a clean diff-without-baseline error path. Results flow back through
_dispatch exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_SOURCE = "def process(alpha, beta):\n    return alpha + beta\n"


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
    assert check_manifest("api_diff") == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        mod = tmp / "mod.py"
        mod.write_text(_SOURCE)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "api_diff")

            # open a tab (protocol loop step): status + app_id only. The open
            # interface shows "Not executed yet"; results appear after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "api_diff",
                "tab_label": "api smoke",
                "params": {"op": "snapshot"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "api_diff"

            # real execute: snapshot one public symbol from the guarded file.
            snap = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "api_diff",
                "tab_label": "api smoke",
                "action": {"op": "snapshot", "path": str(mod)},
            }), "execute")
            assert snap["success"] is True
            assert snap["op"] == "snapshot"
            assert snap["symbol_count"] >= 1
            assert snap["surface_json"]
            assert snap["safe"] is True
        finally:
            stop_services(services)


def test_diff_without_baseline_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        mod = tmp / "mod.py"
        mod.write_text(_SOURCE)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "api_diff")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "api_diff",
                "action": {"op": "diff", "path": str(mod)},
            }), "execute")
            assert executed["success"] is False
            assert "baseline" in executed["error"]
        finally:
            stop_services(services)
