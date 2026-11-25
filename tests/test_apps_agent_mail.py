"""agent_mail: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, then send a message and read the inbox through _dispatch exactly as a
human would drive `python main.py -s`. The open interface only shows the
pending request; message state appears on execute, so assertions on it live
there.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

APP = "agent_mail"


def test_manifest_valid() -> None:
    assert check_manifest(APP) == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {"op": "send"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            sent = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "send", "to": agent_id, "subject": "Hi", "body": "Body"},
            }), "execute")
            assert sent["success"] is True
            assert sent["id"]
            assert sent["thread"]

            inbox = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "action": {"op": "inbox"},
            }), "execute")
            assert inbox["success"] is True
            assert inbox["unread_count"] == 1
            assert inbox["messages"][0]["subject"] == "Hi"
        finally:
            stop_services(services)


def test_missing_recipient_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "send", "subject": "Hi", "body": "Body"},
            }), "execute")
            assert executed["success"] is False
            assert "recipient" in executed["error"]
        finally:
            stop_services(services)
