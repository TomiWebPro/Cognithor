"""agent_chat: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, send an addressed ping (real execute) and poll it back, then observe a
clean invalid-op error path. Results flow back through _dispatch exactly as a
human would drive `python main.py -s`.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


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
    assert check_manifest("agent_chat") == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "agent_chat")

            # open a tab (protocol loop step): status + app_id only. The open
            # interface shows "Not executed yet"; results appear after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "agent_chat",
                "tab_label": "chat smoke",
                "params": {"op": "poll"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "agent_chat"

            # real execute: send a short ping addressed to self, then poll it
            # back out of the app-owned inbox.
            sent = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "agent_chat",
                "tab_label": "chat smoke",
                "action": {"op": "send", "to": agent_id, "body": "ping-from-smoke"},
            }), "execute")
            assert sent["success"] is True
            assert sent["op"] == "send"
            assert sent["id"]

            polled = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "agent_chat",
                "tab_label": "chat smoke",
                "action": {"op": "poll"},
            }), "execute")
            assert polled["success"] is True
            assert polled["op"] == "poll"
            assert polled["new_count"] >= 1
            assert any(m["body"] == "ping-from-smoke" for m in polled["messages"])
        finally:
            stop_services(services)


def test_invalid_op_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "agent_chat")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "agent_chat",
                "action": {"op": "bogus"},
            }), "execute")
            assert executed["success"] is False
            assert "op" in executed["error"]
        finally:
            stop_services(services)
