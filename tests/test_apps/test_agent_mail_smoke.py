"""agent_mail smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage for the agent_mail app and drives the loop a human drives in
`python -m cli_service.server -s`: open -> execute (send) -> observe (inbox)
-> close. Both sender and recipient are the same offline test agent, so the
observation is deterministic.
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

APP = "agent_mail"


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
                "params": {"op": "send"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            sent = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": {
                    "op": "send",
                    "to": agent_id,
                    "subject": "Hi",
                    "body": "Body",
                },
            }), "execute")
            assert sent["success"] is True
            assert sent["id"]
            assert sent["thread"]

            inbox = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": {"op": "inbox"},
            }), "execute")
            assert inbox["success"] is True
            assert inbox["unread_count"] == 1
            assert inbox["messages"][0]["subject"] == "Hi"

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)


def test_tabbed_inbox_summary_carries_message_ids() -> None:
    """#408 drops the inbox rows, so the summary must carry the ids to read.

    Live E12 smoke: a worker saw ``unread=1`` but no message id anywhere in
    its next-turn context, so it could only re-execute inbox until the guard
    stalled it.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {},
            }), "open")
            assert opened["status"] == "opened"
            sent = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "send", "to": agent_id,
                           "subject": "delegation", "body": "do it"},
            }), "execute")
            assert sent["success"]
            inbox = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "inbox"},
            }), "execute")
            assert inbox["success"]
            assert "messages" not in inbox  # #408 row echo stays gone
            assert sent["id"] in inbox["past_action_summary"]
        finally:
            stop_services(services)


def test_tabbed_read_keeps_the_message_body() -> None:
    """The read body is the payload; the tab must keep it for later turns."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {},
            }), "open")
            sent = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "send", "to": agent_id,
                           "subject": "delegation", "body": "DELEGATE-do-it"},
            }), "execute")
            read = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "read", "id": sent["id"]},
            }), "execute")
            assert read["success"]
            assert read["message"]["body"] == "DELEGATE-do-it"
        finally:
            stop_services(services)


def test_tabbed_inbox_summary_lists_every_listed_id() -> None:
    """E12b: a fixed 5-id cut stranded messages 6+ - every listed id survives.

    #408 drops the inbox rows from tabbed results, so the summary line is the
    only carrier. With 7 unread messages the two oldest ids were unreachable
    and the agent could only re-list until the guard stalled it.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {},
            }), "open")
            ids = []
            for n in range(7):
                sent = result_of(dispatch(services, agent_id, {
                    "command": "execute", "app_id": APP, "tab_label": APP,
                    "action": {"op": "send", "to": agent_id,
                               "subject": f"notice-{n}", "body": "body"},
                }), "execute")
                assert sent["success"]
                ids.append(sent["id"])
            inbox = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "inbox"},
            }), "execute")
            assert inbox["success"]
            assert "messages" not in inbox  # #408 row echo stays gone
            for mid in ids:
                assert mid in inbox["past_action_summary"]
            # The line stays bounded by the listing itself (max_rows).
            small = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "inbox", "max_rows": 2},
            }), "execute")
            assert sum(mid in small["past_action_summary"] for mid in ids) == 2
        finally:
            stop_services(services)


def test_inbox_order_label_on_by_default(monkeypatch) -> None:
    """E12b3: an all-unread inbox summary states the order and keeps ids."""
    monkeypatch.delenv("COGNITHOR_MAIL_INBOX_ORDER_LABEL", raising=False)
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {},
            }), "open")
            ids = []
            for n in range(3):
                sent = result_of(dispatch(services, agent_id, {
                    "command": "execute", "app_id": APP, "tab_label": APP,
                    "action": {"op": "send", "to": agent_id,
                               "subject": f"note-{n}", "body": "body"},
                }), "execute")
                ids.append(sent["id"])
            inbox = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "inbox"},
            }), "execute")
            summary = inbox["past_action_summary"]
            assert "order: ids are newest-first; the OLDEST message is the LAST id" in summary
            for mid in ids:
                assert mid in summary
            # Only the inbox listing carries the label.
            sent_list = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "sent"},
            }), "execute")
            assert "order:" not in sent_list["past_action_summary"]
        finally:
            stop_services(services)


def test_inbox_order_label_knob_off(monkeypatch) -> None:
    """The A/B knob restores the old summary byte for byte."""
    monkeypatch.setenv("COGNITHOR_MAIL_INBOX_ORDER_LABEL", "0")
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {},
            }), "open")
            sent = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "send", "to": agent_id,
                           "subject": "hi", "body": "body"},
            }), "execute")
            inbox = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "inbox"},
            }), "execute")
            summary = inbox["past_action_summary"]
            assert sent["id"] in summary
            assert "order:" not in summary
        finally:
            stop_services(services)


def test_inbox_order_label_mixed_wording_by_default(monkeypatch) -> None:
    """A mixed inbox gets the truthful unread-order wording (E12b5b)."""
    monkeypatch.delenv("COGNITHOR_MAIL_INBOX_ORDER_LABEL", raising=False)
    monkeypatch.delenv("COGNITHOR_MAIL_INBOX_MIXED_LABEL", raising=False)
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {},
            }), "open")
            first = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "send", "to": agent_id,
                           "subject": "one", "body": "body"},
            }), "execute")
            result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "send", "to": agent_id,
                           "subject": "two", "body": "body"},
            }), "execute")
            read = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "read", "id": first["id"]},
            }), "execute")
            assert read["success"]
            inbox = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "inbox"},
            }), "execute")
            summary = inbox["past_action_summary"]
            assert ("order: ids are newest-first; the OLDEST unread is the LAST unread id"
                    in summary)
            assert "OLDEST message is the LAST id" not in summary
        finally:
            stop_services(services)



def test_inbox_order_label_mixed_wording_knob_off(monkeypatch) -> None:
    """The A/B knob withholds the mixed wording again."""
    monkeypatch.delenv("COGNITHOR_MAIL_INBOX_ORDER_LABEL", raising=False)
    monkeypatch.setenv("COGNITHOR_MAIL_INBOX_MIXED_LABEL", "0")
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {},
            }), "open")
            first = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "send", "to": agent_id,
                           "subject": "one", "body": "body"},
            }), "execute")
            result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "read", "id": first["id"]},
            }), "execute")
            inbox = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "inbox"},
            }), "execute")
            assert "order:" not in inbox["past_action_summary"]
        finally:
            stop_services(services)


def test_inbox_order_label_mixed_wording_needs_unread(monkeypatch) -> None:
    """No unread left: the unread-order sentence would be vacuous, so skip it."""
    monkeypatch.delenv("COGNITHOR_MAIL_INBOX_ORDER_LABEL", raising=False)
    monkeypatch.delenv("COGNITHOR_MAIL_INBOX_MIXED_LABEL", raising=False)
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {},
            }), "open")
            first = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "send", "to": agent_id,
                           "subject": "one", "body": "body"},
            }), "execute")
            result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "read", "id": first["id"]},
            }), "execute")
            inbox = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": APP,
                "action": {"op": "inbox"},
            }), "execute")
            assert "order:" not in inbox["past_action_summary"]
        finally:
            stop_services(services)


def test_tab_keeps_the_rows_the_result_drops() -> None:
    """The tab stores the full listing; only the one-shot result is trimmed."""
    from apps.agent_mail.handler import generate_agent_mail_interface

    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            handler = services["app_tab_mgr"].get_handler(APP)
            sent = handler.execute({"agent_id": agent_id, "op": "send", "to": agent_id,
                                    "subject": "delegation", "body": "do it"})
            inbox = handler.execute({"agent_id": agent_id, "op": "inbox", "_tab_label": APP})

            assert "messages" not in inbox
            params = inbox["_update_tabs"][0]["params"]
            assert [m["id"] for m in params["result"]["messages"]] == [sent["id"]]
            assert "delegation" in generate_agent_mail_interface(params, tab_label=APP)
        finally:
            stop_services(services)
