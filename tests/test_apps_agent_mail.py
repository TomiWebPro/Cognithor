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


def test_truncation_is_reported_on_send_and_list() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            mid_body = "m" * 650
            sent_mid = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "send", "to": agent_id, "subject": "Mid", "body": mid_body},
            }), "execute")
            assert sent_mid["success"] is True
            assert sent_mid["truncated"] is False
            read_mid = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "read", "id": sent_mid["id"]},
            }), "execute")
            assert len(read_mid["message"]["body"]) == 650

            long_body = "x" * 2200
            sent_long = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "send", "to": agent_id, "subject": "Long", "body": long_body},
            }), "execute")
            assert sent_long["success"] is True
            assert sent_long["truncated"] is True
            assert sent_long["original_body_len"] == 2200
            assert sent_long["stored_body_len"] == 2000
            assert "truncated body 2200->2000" in sent_long["past_action_summary"]

            sent_short = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "send", "to": agent_id, "subject": "Short", "body": "ok"},
            }), "execute")
            assert sent_short["success"] is True
            assert sent_short["truncated"] is False

            inbox_cut = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "inbox", "max_rows": 1},
            }), "execute")
            assert inbox_cut["truncated"] is True
            assert "[truncated rows]" in inbox_cut["past_action_summary"]

            inbox_full = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "inbox", "max_rows": 10},
            }), "execute")
            assert inbox_full["truncated"] is False
        finally:
            stop_services(services)


def test_valid_ops_listed_on_open_and_unknown_op() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {},
            }), "open")
            for op_name in ("send", "inbox", "sent", "read", "ack", "reply", "delete", "clear"):
                assert op_name in opened["interface"]

            bad = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "action": {"op": "list_inbox"},
            }), "execute")
            assert bad["success"] is False
            assert "Valid ops:" in bad["error"]
            assert "inbox" in bad["error"] and "read" in bad["error"]
        finally:
            stop_services(services)


def test_missing_op_with_message_fields_fails_instead_of_inbox() -> None:
    """Omitting 'op' while passing send/read keys must fail loudly,
    not silently succeed as op='inbox'."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            for payload in (
                {"to": agent_id, "subject": "Hi", "body": "Body"},
                {"id": "abc123"},
            ):
                res = result_of(dispatch(services, agent_id, {
                    "command": "execute", "app_id": APP, "action": payload,
                }), "execute")
                assert res["success"] is False, payload
                assert "Missing 'op'" in res["error"]
                assert "Valid ops:" in res["error"]

            # Bare empty action still defaults to inbox for backwards compat
            empty = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "action": {},
            }), "execute")
            assert empty["success"] is True
            assert empty["op"] == "inbox"
        finally:
            stop_services(services)


def test_action_alias_for_op() -> None:
    """Agents sometimes pass 'action' instead of 'op'."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            sent = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"action": "send", "to": agent_id, "subject": "Act", "body": "ok"},
            }), "execute")
            assert sent["success"] is True
            assert sent["op"] == "send"
            inbox = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"action": "inbox"},
            }), "execute")
            assert inbox["success"] is True
            assert inbox["unread_count"] == 1
            bad = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"action": "list_inbox"},
            }), "execute")
            assert bad["success"] is False
            assert "Unknown op:" in bad["error"]
        finally:
            stop_services(services)


def test_message_id_alias_on_read_ack_delete() -> None:
    """Agents sometimes pass 'message_id' instead of 'id' for read/ack/delete."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            sent = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "send", "to": agent_id, "subject": "Alias", "body": "ok"},
            }), "execute")
            mid = sent["id"]
            read = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "read", "message_id": mid},
            }), "execute")
            assert read["success"] is True
            assert read["id"] == mid
            ack = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "ack", "message_id": mid},
            }), "execute")
            assert ack["success"] is True
            deleted = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "delete", "message_id": mid},
            }), "execute")
            assert deleted["success"] is True
        finally:
            stop_services(services)


def test_reply_accepts_message_id_alias() -> None:
    """Parity with read/ack/delete: reply also accepts 'message_id' for 'id'."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            sent = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "send", "to": agent_id, "subject": "Orig", "body": "ping"},
            }), "execute")
            replied = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "reply", "message_id": sent["id"], "body": "pong"},
            }), "execute")
            assert replied["success"] is True
            assert replied["thread"] == sent["thread"]
        finally:
            stop_services(services)


def test_inbox_interface_hints_read_op() -> None:
    """Inbox listing should show a concrete read command for the first message;
    sent listing should not (read only accepts messages addressed to you)."""
    from apps.agent_mail.handler import generate_agent_mail_interface

    text = generate_agent_mail_interface({
        "result": {
            "success": True,
            "op": "inbox",
            "unread_count": 1,
            "messages": [{"id": "abc123def456", "from": "boss1", "subject": "Do X",
                          "thread": "t12345678", "status": "unread"}],
        }
    })
    assert '{"op":"read","id":"abc123def456"}' in text

    sent_text = generate_agent_mail_interface({
        "result": {
            "success": True,
            "op": "sent",
            "unread_count": 0,
            "messages": [{"id": "sent123def45", "from": "me", "subject": "Sent X",
                          "thread": "t12345678", "status": "unread"}],
        }
    })
    assert '{"op":"read","id":"sent123def45"}' not in sent_text


def test_inbox_past_action_summary_hints_read_op() -> None:
    """past_action_summary on inbox must echo the read command so agents don't loop inbox."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            sent = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "send", "to": agent_id, "subject": "Ping", "body": "hello"},
            }), "execute")
            inbox = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "action": {"op": "inbox"},
            }), "execute")
            assert f'Next: {{"op":"read","id":"{sent["id"]}"}}' in inbox["past_action_summary"]

            sent_list = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "action": {"op": "sent"},
            }), "execute")
            assert '{"op":"read"' not in sent_list["past_action_summary"]
        finally:
            stop_services(services)


def test_unknown_op_includes_did_you_mean_hint() -> None:
    """Common guessed op names (list, list_inbox, get_message, etc.) should
    return a concrete Did you mean hint alongside Valid ops."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            for guessed, expected in (
                ("list", '{"op":"inbox"}'),
                ("list_inbox", '{"op":"inbox"}'),
                ("read_inbox", '{"op":"inbox"}'),
                ("get_message", '{"op":"read","id":"<id>"}'),
                ("read_thread", '{"op":"read","id":"<id>"}'),
                ("thread", '{"op":"read","id":"<id>"}'),
                ("list_sent", '{"op":"sent"}'),
                ("help", '{"op":"inbox"} or {"op":"send","to":"<agent_id>","subject":"...","body":"..."}'),
            ):
                bad = result_of(dispatch(services, agent_id, {
                    "command": "execute", "app_id": APP, "action": {"op": guessed},
                }), "execute")
                assert bad["success"] is False, guessed
                assert f"Did you mean {expected}?" in bad["error"], (guessed, bad["error"])
                assert "Valid ops:" in bad["error"], guessed
        finally:
            stop_services(services)


def test_duplicate_unread_send_is_rejected() -> None:
    """Identical unread send bursts (same sender/recipient/subject/body) must be
    rejected cleanly, while distinct sends or re-sends after read still succeed."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            first = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "send", "to": agent_id, "subject": "REVISE: Brief", "body": "Missing file."},
            }), "execute")
            assert first["success"] is True

            dup = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "send", "to": agent_id, "subject": "REVISE: Brief", "body": "Missing file."},
            }), "execute")
            assert dup["success"] is False
            assert "Duplicate unread message" in dup["error"]
            assert first["id"] in dup["error"]

            diff = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "send", "to": agent_id, "subject": "REVISE: Brief v2", "body": "Missing file."},
            }), "execute")
            assert diff["success"] is True

            read = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "read", "id": first["id"]},
            }), "execute")
            assert read["success"] is True

            resend = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "send", "to": agent_id, "subject": "REVISE: Brief", "body": "Missing file."},
            }), "execute")
            assert resend["success"] is True
        finally:
            stop_services(services)


def test_read_past_action_summary_preserves_subject_and_body_preview() -> None:
    """When an agent reads two messages in a row, the second overwrites the single
    agent_mail tab; past_action_summary must keep from/subject/body preview so
    priority-change tokens like TITAN-909D survive across turns."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            sent = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {
                    "op": "send",
                    "to": agent_id,
                    "subject": "PRIORITY CHANGE: Release codename TITAN-909D",
                    "body": "Use codename TITAN-909D in launch_brief.md.",
                },
            }), "execute")
            read = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "read", "id": sent["id"]},
            }), "execute")
            assert read["success"] is True
            summary = read["past_action_summary"]
            assert f"id={sent['id']}" in summary
            assert f"from={agent_id}" in summary
            assert "PRIORITY CHANGE: Release codename TITAN-909D" in summary
            assert "Use codename TITAN-909D in launch_brief.md." in summary
        finally:
            stop_services(services)


def test_inbox_suppresses_read_hint_when_all_read() -> None:
    """When unread==0, inbox must not nudge agents back into re-reading old mail."""
    from apps.agent_mail.handler import generate_agent_mail_interface

    iface_unread = generate_agent_mail_interface({
        "last_result": {
            "success": True,
            "op": "inbox",
            "unread_count": 1,
            "messages": [{"id": "m1", "from": "a", "subject": "S", "thread": "t1", "status": "unread"}],
        }
    })
    assert 'Next: read with {"op":"read","id":"m1"}' in iface_unread

    iface_read = generate_agent_mail_interface({
        "last_result": {
            "success": True,
            "op": "inbox",
            "unread_count": 0,
            "messages": [{"id": "m1", "from": "a", "subject": "S", "thread": "t1", "status": "read"}],
        }
    })
    assert 'Next: read with {"op":"read"' not in iface_read

    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            sent = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "send", "to": agent_id, "subject": "Ping", "body": "hello"},
            }), "execute")
            result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "read", "id": sent["id"]},
            }), "execute")
            inbox = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "action": {"op": "inbox"},
            }), "execute")
            assert "unread=0" in inbox["past_action_summary"]
            assert '{"op":"read"' not in inbox["past_action_summary"]
            assert "all read" in inbox["past_action_summary"]
        finally:
            stop_services(services)


def test_read_sent_by_you_vs_unknown_id_hints() -> None:
    """Distinguish reading one's own sent message from an unknown message id."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            sent = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "send", "to": "other_agent", "subject": "Hi", "body": "check"},
            }), "execute")
            self_read = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "read", "id": sent["id"]},
            }), "execute")
            assert self_read["success"] is False
            assert "sent by you" in self_read["error"]
            assert '{"op":"sent"}' in self_read["error"]

            unknown = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "read", "id": "nonexistent-id-123"},
            }), "execute")
            assert unknown["success"] is False
            assert "Unknown message id" in unknown["error"]
            assert '{"op":"inbox"}' in unknown["error"]
        finally:
            stop_services(services)



def test_forwarding_keeps_one_thread_across_hops() -> None:
    """Paper 7: each hop of a relay started a new thread id."""
    with tempfile.TemporaryDirectory() as tmp:
        services, a = make_services(Path(tmp))
        try:
            b, c, d, outsider = (
                services["agent_mgr"].create_agent(name=n).agent_id for n in ("b", "c", "d", "x"))
            for agent in (a, b, c, d, outsider):
                install_app(services, agent, APP)

            def mail(agent: str, **action) -> dict:
                return result_of(dispatch(services, agent, {
                    "command": "execute", "app_id": APP, "action": action,
                }), "execute")

            def send(agent: str, to: str, subject: str, **extra) -> dict:
                sent = mail(agent, op="send", to=to, subject=subject, body="TOKEN", **extra)
                assert sent["success"] is True
                return sent

            hop1 = send(a, b, "HOP1")
            assert mail(b, op="read", id=hop1["id"])["message"]["body"] == "TOKEN"
            hop2 = send(b, c, "HOP2", id=hop1["id"])
            hop3 = send(c, d, "HOP3", thread_id=hop2["thread"])
            assert hop1["thread"] == hop2["thread"] == hop3["thread"]
            assert mail(d, op="read", id=hop3["id"])["thread"] == hop1["thread"]
            # Forwarding one's own sent message stays on its thread as well.
            assert send(a, c, "FYI", id=hop1["id"])["thread"] == hop1["thread"]

            # A plain send is still a new conversation, and an agent outside the
            # thread can join it neither by message id nor by thread id.
            assert send(b, c, "News")["thread"] != hop1["thread"]
            assert send(outsider, d, "Spoof", id=hop1["id"])["thread"] != hop1["thread"]
            assert send(outsider, d, "Spoof2", thread=hop1["thread"])["thread"] != hop1["thread"]
        finally:
            stop_services(services)


def test_read_message_shows_how_to_forward_it() -> None:
    from apps.agent_mail.handler import generate_agent_mail_interface

    rendered = generate_agent_mail_interface({"result": {
        "success": True, "op": "read", "unread_count": 0,
        "message": {"id": "m1", "from": "a", "to": "b", "subject": "S", "body": "B",
                    "thread": "t1", "status": "read"},
    }})

    assert ('Forward on this thread: {"op":"send","to":"<agent_id>","subject":"...",'
            '"body":"...","id":"m1"}') in rendered
