"""agent_chat: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, then drive a real send/poll through _dispatch exactly as a human would
drive `python main.py -s`. The open interface only shows the pending request;
messages appear on execute, so assertions on message data live there.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

APP = "agent_chat"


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
                "action": {"op": "send", "to": agent_id, "body": "ping"},
            }), "execute")
            assert sent["success"] is True
            assert sent["id"]
            # The history names the receiver, as agent_mail's does.
            assert sent["past_action_summary"] == (
                f"agent_chat: send -> id={sent['id']} to={agent_id}")

            polled = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "action": {"op": "poll"},
            }), "execute")
            assert polled["success"] is True
            assert polled["new_count"] == 1
            assert polled["messages"][0]["body"] == "ping"
        finally:
            stop_services(services)


def test_missing_recipient_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "send", "body": "ping"},
            }), "execute")
            assert executed["success"] is False
            assert "recipient" in executed["error"]
        finally:
            stop_services(services)


def test_cursor_advances_only_past_returned_messages() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            ids = []
            for i in range(3):
                sent = result_of(dispatch(services, agent_id, {
                    "command": "execute", "app_id": APP,
                    "action": {"op": "send", "to": agent_id, "body": str(i)},
                }), "execute")
                ids.append(sent["id"])
            first = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "poll", "last_id": ids[0], "max_rows": 1},
            }), "execute")
            assert first["truncated"] is True
            assert [row["id"] for row in first["messages"]] == [ids[1]]
            assert first["last_id"] == ids[1]
            second = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "poll", "last_id": first["last_id"], "max_rows": 1},
            }), "execute")
            assert [row["id"] for row in second["messages"]] == [ids[2]]
        finally:
            stop_services(services)
