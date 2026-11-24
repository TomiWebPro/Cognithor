"""agent_mail: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, send an addressed delegation (real execute) and list the inbox, then
observe a clean missing-body error path. Results flow back through _dispatch
exactly as a human would drive `python main.py -s`.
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
    assert check_manifest("agent_mail") == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "agent_mail")

            # open a tab (protocol loop step): status + app_id only. The open
            # interface shows "Not executed yet"; results appear after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "agent_mail",
                "tab_label": "mail smoke",
                "params": {"op": "inbox"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "agent_mail"

            # real execute: send a subject/body delegation to self, then list
            # the inbox to observe it through the app-owned table.
            sent = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "agent_mail",
                "tab_label": "mail smoke",
                "action": {
                    "op": "send",
                    "to": agent_id,
                    "subject": "smoke delegation",
                    "body": "please review the smoke packet",
                },
            }), "execute")
            assert sent["success"] is True
            assert sent["op"] == "send"
            assert sent["id"]
            assert sent["thread"]

            inbox = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "agent_mail",
                "tab_label": "mail smoke",
                "action": {"op": "inbox"},
            }), "execute")
            assert inbox["success"] is True
            assert inbox["op"] == "inbox"
            assert inbox["unread_count"] >= 1
            assert any(m["subject"] == "smoke delegation" for m in inbox["messages"])
        finally:
            stop_services(services)


def test_missing_body_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "agent_mail")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "agent_mail",
                "action": {"op": "send", "to": agent_id, "subject": "no body"},
            }), "execute")
            assert executed["success"] is False
            assert "body" in executed["error"]
        finally:
            stop_services(services)
