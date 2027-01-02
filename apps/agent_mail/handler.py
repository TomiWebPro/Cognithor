"""Async, addressed agent-to-agent delegation bus (email-like, offline).

Extension-only: the only core import is AppHandler. Messages live in the
core-owned, agent+app-scoped record store reached through the injected
AppHandlerContext (``ctx.app_store``), and every timestamp comes from the
authoritative agent clock (``ctx.agent_now``) — no private ``_svc`` handle and
no hardcoded core SQL (issue #173). The sender is ALWAYS the runner-injected
trusted agent_id (#107); the model never picks a sender. A shared app-owned
table helper is requested in proposals/_lib-requests.md (gate owns apps/_lib/).
"""
from __future__ import annotations

import datetime
import json
import os
import re
import uuid
from typing import Optional

from apps._lib.interface import app_header, error_line, join_lines, not_executed, tab_result
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "agent_mail"
# One shared record namespace for this app; sender/recipient filtering happens
# in the handler against the trusted agent_id, exactly as the old single table.
_STORE_SCOPE = "__shared__"
_RECIPIENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")  # agent ids are mixed-case 6-char
_VALID_OPS = ("send", "inbox", "sent", "read", "ack", "reply", "delete", "clear")
_DEFAULT_MAX_ROWS = 20
_HARD_MAX_ROWS = 50
_DEFAULT_MAX_BODY = 2000
_HARD_MAX_BODY = 4000
_DEFAULT_MAX_INBOX = 50
_HARD_MAX_INBOX = 200
_DEFAULT_MAX_TOTAL = 1000
_HARD_MAX_TOTAL = 5000
_DEFAULT_MAX_CHARS = 2000
_HARD_MAX_CHARS = 2000
_MAX_SUBJECT = 120
_MAX_INTERFACE_LINES = 50
_MAX_INTERFACE_CHARS = 6000


def _store(ctx):
    """Return the core-owned record store, or None if no DB handle."""
    if ctx is None:
        return None
    return ctx.app_store(_STORE_SCOPE, _APP_ID)


def _now(ctx) -> datetime.datetime:
    """Authoritative agent clock, with the same UTC fallback as the old mirror."""
    value = ctx.agent_now() if ctx is not None else None
    return value if isinstance(value, datetime.datetime) else datetime.datetime.now(datetime.timezone.utc)


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean_str(value, cap: int) -> str:
    text = "".join(c for c in str(value or "") if c >= " " or c in "\t\n")
    return text.strip()[:max(0, cap)]


from apps._lib.schedule import iso_seconds as _fmt


def _field(rec, name: str, default=None):
    if rec is None:
        return default
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:  # sqlite3.Row and other row-like objects
        value = rec[name]
    except (KeyError, IndexError, TypeError):
        return getattr(rec, name, default)
    return value if value is not None else default


def _matching(rows, *, recipient=None, sender=None, message_id=None) -> list[dict]:
    out = rows
    if recipient is not None:
        out = [r for r in out if str(_field(r, "recipient", "")) == recipient]
    if sender is not None:
        out = [r for r in out if str(_field(r, "sender", "")) == sender]
    if message_id is not None:
        out = [r for r in out if str(_field(r, "id", "")) == message_id]
    return out


def _sorted_desc(rows, *fields) -> list[dict]:
    """Stable multi-key sort: last field is primary, all descending."""
    out = list(rows)
    for name in fields:
        out.sort(key=lambda r: str(_field(r, name, "")), reverse=True)
    return out


def _summary(row) -> dict:
    return {
        "id": str(row["id"]),
        "from": str(row["sender"] or ""),
        "to": str(row["recipient"] or ""),
        "subject": str(row["subject"] or ""),
        "thread": str(row["thread"] or ""),
        "status": str(row["status"] or "unread"),
        "created_at": str(row["created_at"] or ""),
    }


def _full(row) -> dict:
    out = _summary(row)
    out["body"] = str(row["body"] or "")
    out["read_at"] = str(row["read_at"] or "") if row["read_at"] else None
    return out


def _unread_count(rows, agent_id: str) -> int:
    return sum(
        1 for r in _matching(rows, recipient=agent_id)
        if str(_field(r, "status", "")) == "unread"
    )


def _inbox_size(rows, recipient: str) -> int:
    return len(_matching(rows, recipient=recipient))


# E12b3: the inbox listing is unread-first, then created_at DESC, id DESC.
# The explicit order statement is only true when every listed message is
# unread (then the oldest is the last id); for a mixed inbox it would be a
# false instruction, so it is withheld there. COGNITHOR_MAIL_INBOX_ORDER_LABEL
# =0 restores the old summary byte for byte (the A/B knob).
_INBOX_ORDER_LABEL = (
    " order: ids are newest-first; the OLDEST message is the LAST id")

# E12b5b probe knob: a truthful wording for a MIXED inbox (some listed rows
# are already read). The unread subset keeps the same newest-first order, so
# the oldest unread is the last unread id. COGNITHOR_MAIL_INBOX_MIXED_LABEL=0
# restores the withheld (empty) wording for the A/B.
_INBOX_MIXED_ORDER_LABEL = (
    " order: ids are newest-first; the OLDEST unread is the LAST unread id")


def _inbox_order_label(listed) -> str:
    if os.environ.get("COGNITHOR_MAIL_INBOX_ORDER_LABEL", "1") != "1":
        return ""
    if not listed:
        return ""
    if any(m["status"] != "unread" for m in listed):
        if (os.environ.get("COGNITHOR_MAIL_INBOX_MIXED_LABEL", "1") == "1"
                and any(m["status"] == "unread" for m in listed)):
            return _INBOX_MIXED_ORDER_LABEL
        return ""
    return _INBOX_ORDER_LABEL



def _reply_params(row) -> str:
    return json.dumps({
        "op": "reply",
        "to": str(row["sender"] or ""),
        "thread": str(row["thread"] or ""),
        "body": "<your reply>",
    }, ensure_ascii=False)


def _task_params(row, max_chars: int) -> str:
    subject = str(row["subject"] or "delegation")
    lead, _, _ = truncate_text(str(row["body"] or ""), max_chars=max_chars, marker="\u2026")
    return json.dumps({
        "op": "add", "title": subject[:_MAX_SUBJECT], "task": lead[:max_chars],
    }, ensure_ascii=False)


def execute_agent_mail(ctx, agent_id: str, params: dict, config: dict) -> dict:
    raw_op = params.get("op")
    if raw_op in (None, "") and params.get("action") not in (None, ""):
        raw_op = params.get("action")
    op = str(raw_op or "inbox").lower()
    max_rows = _clamp_int(params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
                          _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
    max_body = _clamp_int(config.get("max_body_chars", _DEFAULT_MAX_BODY),
                          _DEFAULT_MAX_BODY, 1, _HARD_MAX_BODY)
    max_inbox = _clamp_int(config.get("max_inbox", _DEFAULT_MAX_INBOX),
                           _DEFAULT_MAX_INBOX, 1, _HARD_MAX_INBOX)
    max_total = _clamp_int(config.get("max_total_rows", _DEFAULT_MAX_TOTAL),
                           _DEFAULT_MAX_TOTAL, 1, _HARD_MAX_TOTAL)
    max_chars = _clamp_int(params.get("max_chars", _DEFAULT_MAX_CHARS),
                           _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)

    store = _store(ctx)
    now_str = _fmt(_now(ctx)) if store is not None else ""

    def done(ok, err="", _rows=None, **kw):
        # Issue #296: pure-read ops pass the already-loaded rows instead of
        # re-reading + re-decoding the whole store a second time. Mutating
        # ops (read/ack/delete/clear, self-send) leave _rows=None so the
        # count reflects the just-applied write.
        rows = _rows if _rows is not None else (store.all() if store is not None else [])
        result = {
            "success": ok, "op": op, "agent_id": agent_id,
            "unread_count": _unread_count(rows, agent_id),
            "truncated": False, "error": err,
            "messages": [], "message": None, "task_params": "", "reply_params": "",
        }
        result.update(kw)
        if ok:
            # A caller-provided summary wins (send/read name the id and peer);
            # listing ops carry their bounded id list so a tabbed inbox stays
            # actionable - #408 drops the rows, so this line is the ONLY place
            # the message ids reach the next turn.
            result["past_action_summary"] = result.get("past_action_summary") or (
                f"agent_mail: {op} -> unread={result['unread_count']} "
                f"id={result.get('id', '')} thread={str(result.get('thread', ''))[:8]}")
        else:
            result["past_action_summary"] = f"agent_mail failed: {err}"
        return result

    if not agent_id:
        return done(False, "agent_id is required")
    if not raw_op and any(
        params.get(k) not in (None, "")
        for k in ("to", "subject", "body", "id", "thread", "action")
    ):
        return done(
            False,
            f"Missing 'op' field. Valid ops: {', '.join(_VALID_OPS)}",
        )
    if op not in _VALID_OPS:
        _hint_map = {
            "list": '{"op":"inbox"}',
            "list_inbox": '{"op":"inbox"}',
            "read_inbox": '{"op":"inbox"}',
            "list_messages": '{"op":"inbox"}',
            "messages": '{"op":"inbox"}',
            "list_sent": '{"op":"sent"}',
            "get_message": '{"op":"read","id":"<id>"}',
            "read_message": '{"op":"read","id":"<id>"}',
            "read_thread": '{"op":"read","id":"<id>"}',
            "thread": '{"op":"read","id":"<id>"}',
            "send_message": '{"op":"send","to":"<agent_id>","subject":"...","body":"..."}',
            "forward": '{"op":"send","to":"<agent_id>","subject":"...","body":"...","id":"<received_id>"}',
            "help": '{"op":"inbox"} or {"op":"send","to":"<agent_id>","subject":"...","body":"..."}',
        }
        did_you_mean = f" Did you mean {_hint_map[op]}?" if op in _hint_map else ""
        return done(
            False,
            f"Unknown op: {op!r}.{did_you_mean} Valid ops: {', '.join(_VALID_OPS)}",
        )
    if store is None:
        return done(False, "Mail service unavailable (no agent-scoped record store)")

    rows = store.all()

    if op == "inbox":
        all_inbox = _matching(rows, recipient=agent_id)
        # SQL order: status unread-first, then created_at DESC, id DESC.
        all_inbox = sorted(
            all_inbox,
            key=lambda r: (0 if str(_field(r, "status", "")) == "unread" else 1,
                           _desc(str(_field(r, "created_at", ""))),
                           _desc(str(_field(r, "id", "")))),
        )
        truncated = len(all_inbox) > max_rows
        inbox = all_inbox[:max_rows]
        listed = [(_full if params.get("_bodies") else _summary)(r) for r in inbox]
        if params.get("_bodies"):
            # The human player reads by listing. Left unread, their mail would
            # make the agent's next identical send a refused duplicate.
            for r in inbox:
                if str(_field(r, "status", "")) == "unread":
                    store.put(_field(r, "id"),
                              {**dict(r), "status": "read", "read_at": now_str})
        # Every listed id must survive: #408 drops the rows from tabbed
        # results, so this line is the only place the ids reach the next turn.
        # A fixed 5-id cut stranded messages 6+ (E12b: 7 unread, ids 6/7
        # unreachable, the agent re-listed until the guard stalled it). The
        # count is already bounded by max_rows (default 20, hard 50).
        ids = ",".join(m["id"] for m in listed)
        unread = _unread_count(rows, agent_id)
        if listed and unread > 0:
            next_hint = f' Next: {{"op":"read","id":"{listed[0]["id"]}"}}'
        elif listed:
            next_hint = " (all read; send/reply as needed)"
        else:
            next_hint = ""
        return done(True, _rows=rows, messages=listed, truncated=truncated,
                    past_action_summary=(
                        f"agent_mail: inbox -> unread={unread} "
                        f"ids={ids}{_inbox_order_label(listed)}{next_hint}"
                        + (" [truncated rows]" if truncated else "")))

    if op == "sent":
        all_sent = _sorted_desc(_matching(rows, sender=agent_id), "created_at", "id")
        truncated = len(all_sent) > max_rows
        sent = all_sent[:max_rows]
        listed = [(_full if params.get("_bodies") else _summary)(r) for r in sent]
        ids = ",".join(m["id"] for m in listed)
        return done(True, _rows=rows, messages=listed, truncated=truncated,
                    past_action_summary=(
                        f"agent_mail: sent -> unread={_unread_count(rows, agent_id)} "
                        f"ids={ids}"
                        + (" [truncated rows]" if truncated else "")))

    if op == "send" or op == "reply":
        recipient = _clean_str(params.get("to"), 64)
        original = None
        if op == "reply":
            mid = _clean_str(params.get("id") or params.get("message_id"), 64)
            if mid:
                found = _matching(rows, message_id=mid, recipient=agent_id)
                original = found[0] if found else None
                if original is None:
                    return done(False, "Unknown message id for reply")
                recipient = str(original["sender"] or "")
        if not _RECIPIENT_RE.match(recipient):
            return done(False, f"Invalid recipient: {recipient!r}")
        body_cap = min(max_body, max_chars)
        raw_body = "".join(c for c in str(params.get("body") or "") if c >= " " or c in "\t\n").strip()
        body = _clean_str(params.get("body"), body_cap)
        if not body:
            return done(False, "body is required")
        raw_subject = "".join(c for c in str(params.get("subject") or "") if c >= " " or c in "\t\n").strip()
        subject = _clean_str(params.get("subject"), _MAX_SUBJECT)
        body_truncated = len(raw_body) > len(body)
        subject_truncated = len(raw_subject) > len(subject)
        truncated = body_truncated or subject_truncated
        if op == "send" and not subject:
            return done(False, "subject is required for send")
        if op == "reply" and original is not None and not subject:
            subject = "Re: " + str(original["subject"] or "")[:_MAX_SUBJECT - 4]
        if _inbox_size(rows, recipient) >= max_inbox:
            return done(False, f"Inbox full for {recipient} ({max_inbox})")
        if op == "send":
            dup = next(
                (r for r in rows
                 if str(_field(r, "sender", "")) == agent_id
                 and str(_field(r, "recipient", "")) == recipient
                 and str(_field(r, "subject", "")) == subject
                 and str(_field(r, "body", "")) == body
                 and str(_field(r, "status", "")) == "unread"),
                None,
            )
            if dup is not None:
                return done(
                    False,
                    f"Duplicate unread message with identical recipient, subject, and body "
                    f"already exists (id={_field(dup, 'id', '')}). Wait for a reply or change "
                    f"the subject/body.",
                )

        thread = _clean_str(params.get("thread") or params.get("thread_id"), 80)
        if op == "send":
            # A send that names a message this agent sent or received forwards
            # it, so every hop of a relay stays on one thread.
            mid = _clean_str(params.get("id") or params.get("message_id"), 64)
            found = mid and (_matching(rows, message_id=mid, recipient=agent_id)
                             or _matching(rows, message_id=mid, sender=agent_id))
            original = found[0] if found else None
        if not thread and original is not None:
            thread = str(original["thread"] or "")
        if not thread:
            thread = uuid.uuid4().hex[:8]
        else:  # continue only a thread this sender participates in
            participates = [
                r for r in rows
                if str(_field(r, "thread", "")) == thread
                and (str(_field(r, "sender", "")) == agent_id
                     or str(_field(r, "recipient", "")) == agent_id)
            ]
            if not participates:
                thread = uuid.uuid4().hex[:8]

        mid = uuid.uuid4().hex[:12]
        new_row = {
            "id": mid, "sender": agent_id, "recipient": recipient,
            "subject": subject, "body": body, "thread": thread,
            "status": "unread", "created_at": now_str, "read_at": None,
        }
        store.put(mid, new_row)
        # Issue #296: global ceiling across ALL recipients in the __shared__
        # bucket — per-recipient caps alone let never-polled recipients grow
        # the store without bound. Prune oldest-first from the in-memory
        # rows (no second full read) and report the trim observably.
        trimmed = 0
        if len(rows) + 1 > max_total:
            ordered = sorted(rows + [new_row],
                             key=lambda r: (str(_field(r, "created_at", "")),
                                            str(_field(r, "id", ""))))
            for victim in ordered[:len(rows) + 1 - max_total]:
                if store.delete(str(_field(victim, "id", ""))):
                    trimmed += 1
        # A self-send or a global trim changes counts derived from the
        # pre-send rows — reload for those cases.
        trunc_note = ""
        if body_truncated:
            trunc_note += f" [truncated body {len(raw_body)}->{len(body)} chars; pass max_chars up to {_HARD_MAX_CHARS}]"
        if subject_truncated:
            trunc_note += f" [truncated subject {len(raw_subject)}->{len(subject)} chars]"
        extra = {}
        if body_truncated:
            extra["original_body_len"] = len(raw_body)
            extra["stored_body_len"] = len(body)
        return done(True, _rows=None if (recipient == agent_id or trimmed) else rows,
                    id=mid, thread=thread, to=recipient, trimmed=trimmed,
                    truncated=truncated, **extra,
                    past_action_summary=f"agent_mail: {op} -> id={mid} to={recipient} thread={thread[:8]}{trunc_note}")

    if op in ("read", "ack", "delete"):
        mid = _clean_str(params.get("id") or params.get("message_id"), 64)
        if not mid:
            return done(False, "id is required")
        found = _matching(rows, message_id=mid, recipient=agent_id)
        row = found[0] if found else None
        if row is None:
            sent_by_me = _matching(rows, message_id=mid, sender=agent_id)
            if sent_by_me:
                return done(
                    False,
                    f"Message {mid!r} was sent by you (not addressed to you). "
                    'Use {"op":"sent"} to inspect sent messages.',
                )
            return done(
                False,
                f"Unknown message id {mid!r} (or not addressed to you). "
                'Run {"op":"inbox"} to list valid incoming ids.',
            )
        if op == "read":
            fresh = dict(row)
            if str(row["status"]) == "unread":
                fresh["status"] = "read"
                fresh["read_at"] = now_str
                store.put(mid, fresh)
            body_preview, _, _ = truncate_text(
                " ".join(str(fresh.get("body") or "").split()),
                max_chars=min(max_chars, 800), marker="\u2026",
            )
            read_summary = (
                f"agent_mail: read -> id={mid} from={fresh.get('sender', '')} "
                f"thread={str(row['thread'] or '')[:8]} "
                f"subject={str(fresh.get('subject') or '')!r} "
                f"body={body_preview!r}"
            )
            return done(True, id=mid, thread=str(row["thread"] or ""),
                        message=_full(fresh), task_params=_task_params(row, max_chars),
                        reply_params=_reply_params(row),
                        past_action_summary=read_summary)
        if op == "ack":
            fresh = dict(row)
            fresh["status"] = "acked"
            fresh["read_at"] = row["read_at"] or now_str  # COALESCE(read_at, now)
            store.put(mid, fresh)
            return done(True, id=mid, thread=str(row["thread"] or ""),
                        message=_full(fresh), reply_params=_reply_params(row))
        store.delete(mid)
        return done(True, id=mid, thread=str(row["thread"] or ""))

    # op == "clear" — only this agent's received mail
    inbox = _matching(rows, recipient=agent_id)
    for r in inbox:
        store.delete(str(_field(r, "id", "")))
    return done(True, cleared=len(inbox))


class _Desc:
    """Sort key wrapper that reverses string comparison (SQL `DESC`)."""
    __slots__ = ("value",)

    def __init__(self, value: str):
        self.value = value

    def __lt__(self, other: "_Desc") -> bool:
        return self.value > other.value


def _desc(value: str) -> _Desc:
    return _Desc(value)


def generate_agent_mail_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    lines = [app_header(_APP_ID, tab_label), ""]
    if result is None:
        result = tab_result(params)

    if result and result.get("success") and result.get("message"):
        msg = result["message"]
        lines.append(f"  Read {msg.get('id', '')} [{str(msg.get('thread', ''))[:8]}] {msg.get('status', '')}")
        lines.append(f"  From: {msg.get('from', '')}  To: {msg.get('to', '')}")
        lines.append(f"  Subject: {msg.get('subject', '')}")
        body, _, _ = truncate_text(str(msg.get("body", "")), max_chars=2000, marker="\u2026")
        lines.append(f"  Body: {body}")
        if msg.get("id"):
            lines.append('  Forward on this thread: {"op":"send","to":"<agent_id>","subject":"...",'
                         f'"body":"...","id":"{msg["id"]}"}}')
    elif result and result.get("success") and result.get("id"):
        lines.append(f"  {result.get('op', '')}: id={result.get('id', '')} "
                     f"thread={str(result.get('thread', ''))[:8]}")

    unread = (result or {}).get("unread_count")
    if unread is None:
        unread = params.get("unread_count", 0)
    lines.append(f"  Unread: {unread}")
    rows = (result or {}).get("messages") or params.get("messages") or []
    if rows:
        lines.append(f"  {result.get('op', 'inbox')}: {len(rows)} message(s)")
        for m in rows:
            lines.append(f"  {m.get('id', '')} {m.get('from', '')} \u2192 {m.get('subject', '')} "
                         f"[{str(m.get('thread', ''))[:8]}] ({m.get('status', '')})")
        first_id = rows[0].get("id", "")
        if (first_id and unread and (result or {}).get("op", "inbox") == "inbox"
                and not (result and result.get("reply_params"))):
            lines.append(f'  Next: read with {{"op":"read","id":"{first_id}"}}')

    if result and result.get("reply_params"):
        lines.append(f"  Next: reply {result['reply_params'][:160]}")
    if result and not result.get("success"):
        lines.append(error_line(result))
    elif result is None:
        lines.append(not_executed(
            f'Valid ops: {", ".join(_VALID_OPS)}. '
            'Run execute with {"op":"inbox"}, {"op":"sent"}, {"op":"read","id":"<received_id>"}, '
            '{"op":"ack","id":"<received_id>"}, {"op":"reply","id":"<received_id>","body":"..."}, '
            'or {"op":"send","to":"<agent_id>","subject":"...","body":"..."}.'
        ))
    else:
        lines.append('  Commands: {"op":"inbox"} | {"op":"sent"} | {"op":"read","id":"<id>"} | {"op":"ack","id":"<id>"} | {"op":"send","to":"<agent_id>","subject":"...","body":"..."}')

    out, _, _, _ = truncate_lines("\n".join(lines), max_lines=_MAX_INTERFACE_LINES,
                                  max_chars=_MAX_INTERFACE_CHARS)
    return out


class AgentMailHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_agent_mail_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        ctx = getattr(self, "ctx", None)
        if _store(ctx) is None:
            return {
                "success": False, "op": params.get("op", "inbox"), "agent_id": params.get("agent_id", ""),
                "unread_count": 0, "error": "Mail service unavailable (no agent-scoped DB handle)",
                "past_action_summary": "agent_mail failed: no DB handle",
            }
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        if not config:
            try:
                config = ctx.get_app_config(params.get("agent_id", ""), _APP_ID) or {}
            except Exception:
                config = {}
        result = execute_agent_mail(ctx, params.get("agent_id", ""), params, config)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            # Snapshot the full payload for the tab BEFORE trimming the
            # one-shot execute result (which goes into past_actions).
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            # #408 drops listing rows from the result (the past action keeps
            # the ids), but a read/ack message is the payload itself.
            keep_message = (str(result.get("op")) in ("read", "ack")
                            and isinstance(result.get("message"), dict))
            for _k in ("messages", "message", "task_params", "reply_params"):
                if _k == "message" and keep_message:
                    continue
                result.pop(_k, None)
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {"result": stored},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or f"agent_mail: {params.get('op', 'inbox')}"
        return f"agent_mail failed: {result.get('error', 'unknown error')}"
