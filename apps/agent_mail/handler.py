"""Async, addressed agent-to-agent delegation bus (email-like, offline).

Extension-only: the only core import is AppHandler. Messages live in an
app-owned table reached through the agent-scoped DB handle carried by the
injected AppHandlerContext (duck-typed, exactly like apps/notify). The sender
is ALWAYS the runner-injected trusted agent_id (#107); the model never picks a
sender. A shared app-owned-table helper is requested in
proposals/_lib-requests.md (gate owns apps/_lib/).
"""
from __future__ import annotations

import datetime
import json
import re
import uuid
from typing import Optional

from apps._lib.interface import app_header, error_line, join_lines, not_executed, status_open
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "agent_mail"
_EPOCH = "1970-01-01T00:00:00+00:00"
_RECIPIENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")  # agent ids are mixed-case 6-char
_VALID_OPS = ("send", "inbox", "sent", "read", "ack", "reply", "delete", "clear")
_DEFAULT_MAX_ROWS = 20
_HARD_MAX_ROWS = 50
_DEFAULT_MAX_BODY = 2000
_HARD_MAX_BODY = 4000
_DEFAULT_MAX_INBOX = 50
_HARD_MAX_INBOX = 200
_DEFAULT_MAX_CHARS = 500
_HARD_MAX_CHARS = 2000
_MAX_SUBJECT = 120
_MAX_INTERFACE_LINES = 50
_MAX_INTERFACE_CHARS = 6000


def _get_svc(ctx) -> object | None:
    mgr = getattr(ctx, "_agent_app_mgr", None)
    return getattr(mgr, "_svc", None) if mgr is not None else None


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean_str(value, cap: int) -> str:
    text = "".join(c for c in str(value or "") if c >= " " or c in "\t\n")
    return text.strip()[:max(0, cap)]


def _fmt(dt: datetime.datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _agent_now(svc) -> datetime.datetime:
    """Mirror TimeService.now() from time_config (no core import)."""
    try:
        cfg = {r["key"]: r["value"] for r in svc.query("SELECT key, value FROM time_config")}
        real = datetime.datetime.fromisoformat(cfg.get("real_epoch", _EPOCH))
        agent = datetime.datetime.fromisoformat(cfg.get("agent_epoch", _EPOCH))
        ratio = float(cfg.get("ratio", "1.0"))
        if ratio <= 0:
            ratio = 1.0
        elapsed = (datetime.datetime.now(datetime.timezone.utc) - real).total_seconds()
        return agent + datetime.timedelta(seconds=elapsed * ratio)
    except Exception:
        return datetime.datetime.now(datetime.timezone.utc)


def _ensure_table(svc) -> None:
    svc.execute_script("""
        CREATE TABLE IF NOT EXISTS app_agent_mail (
            id          TEXT PRIMARY KEY,
            sender      TEXT NOT NULL,
            recipient   TEXT NOT NULL,
            subject     TEXT DEFAULT '',
            body        TEXT NOT NULL,
            thread      TEXT NOT NULL,
            status      TEXT NOT NULL DEFAULT 'unread',
            created_at  TEXT NOT NULL,
            read_at     TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_app_agent_mail_recipient
            ON app_agent_mail(recipient, status);
    """)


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


def _unread_count(svc, agent_id: str) -> int:
    row = svc.query_one(
        "SELECT COUNT(*) AS cnt FROM app_agent_mail WHERE recipient = ? AND status = 'unread'",
        (agent_id,),
    )
    return int(row["cnt"] or 0) if row else 0


def _inbox_size(svc, recipient: str) -> int:
    row = svc.query_one(
        "SELECT COUNT(*) AS cnt FROM app_agent_mail WHERE recipient = ?", (recipient,)
    )
    return int(row["cnt"] or 0) if row else 0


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


def execute_agent_mail(
    svc, agent_id: str, params: dict, config: dict,
) -> dict:
    op = str(params.get("op") or "inbox").lower()
    max_rows = _clamp_int(params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
                          _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
    max_body = _clamp_int(config.get("max_body_chars", _DEFAULT_MAX_BODY),
                          _DEFAULT_MAX_BODY, 1, _HARD_MAX_BODY)
    max_inbox = _clamp_int(config.get("max_inbox", _DEFAULT_MAX_INBOX),
                           _DEFAULT_MAX_INBOX, 1, _HARD_MAX_INBOX)
    max_chars = _clamp_int(params.get("max_chars", _DEFAULT_MAX_CHARS),
                           _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)

    def done(ok, err="", **kw):
        result = {
            "success": ok, "op": op, "agent_id": agent_id,
            "unread_count": _unread_count(svc, agent_id),
            "truncated": False, "error": err,
            "messages": [], "message": None, "task_params": "", "reply_params": "",
        }
        result.update(kw)
        result["past_action_summary"] = (
            f"agent_mail: {op} -> unread={result['unread_count']} "
            f"id={result.get('id', '')} thread={str(result.get('thread', ''))[:8]}"
        ) if ok else f"agent_mail failed: {err}"
        return result

    if not agent_id:
        return done(False, "agent_id is required")
    if op not in _VALID_OPS:
        return done(False, f"Unknown op: {op!r}")

    try:
        _ensure_table(svc)
    except Exception as e:
        return done(False, f"Could not initialise mail table: {e}")

    if op == "inbox":
        rows = svc.query(
            "SELECT * FROM app_agent_mail WHERE recipient = ? "
            "ORDER BY CASE status WHEN 'unread' THEN 0 ELSE 1 END, created_at DESC, id DESC LIMIT ?",
            (agent_id, max_rows),
        ) or []
        return done(True, messages=[_summary(r) for r in rows])

    if op == "sent":
        rows = svc.query(
            "SELECT * FROM app_agent_mail WHERE sender = ? "
            "ORDER BY created_at DESC, id DESC LIMIT ?", (agent_id, max_rows)
        ) or []
        return done(True, messages=[_summary(r) for r in rows])

    if op == "send" or op == "reply":
        recipient = _clean_str(params.get("to"), 64)
        original = None
        if op == "reply":
            mid = _clean_str(params.get("id"), 64)
            if mid:
                original = svc.query_one(
                    "SELECT * FROM app_agent_mail WHERE id = ? AND recipient = ?",
                    (mid, agent_id),
                )
                if original is None:
                    return done(False, "Unknown message id for reply")
                recipient = str(original["sender"] or "")
        if not _RECIPIENT_RE.match(recipient):
            return done(False, f"Invalid recipient: {recipient!r}")
        body = _clean_str(params.get("body"), min(max_body, max_chars))
        if not body:
            return done(False, "body is required")
        subject = _clean_str(params.get("subject"), _MAX_SUBJECT)
        if op == "send" and not subject:
            return done(False, "subject is required for send")
        if op == "reply" and original is not None and not subject:
            subject = "Re: " + str(original["subject"] or "")[:_MAX_SUBJECT - 4]
        if _inbox_size(svc, recipient) >= max_inbox:
            return done(False, f"Inbox full for {recipient} ({max_inbox})")

        thread = _clean_str(params.get("thread"), 80)
        if not thread and original is not None:
            thread = str(original["thread"] or "")
        if not thread:
            thread = uuid.uuid4().hex[:8]
        else:  # continue only a thread this sender participates in
            participates = svc.query_one(
                "SELECT 1 FROM app_agent_mail WHERE thread = ? AND (sender = ? OR recipient = ?) LIMIT 1",
                (thread, agent_id, agent_id),
            )
            if participates is None:
                thread = uuid.uuid4().hex[:8]

        mid = uuid.uuid4().hex[:12]
        svc.execute(
            "INSERT INTO app_agent_mail (id, sender, recipient, subject, body, thread, "
            "status, created_at, read_at) VALUES (?, ?, ?, ?, ?, ?, 'unread', ?, NULL)",
            (mid, agent_id, recipient, subject, body, thread, _fmt(_agent_now(svc))),
        )
        return done(True, id=mid, thread=thread, to=recipient,
                    past_action_summary=f"agent_mail: {op} -> id={mid} to={recipient} thread={thread[:8]}")

    if op in ("read", "ack", "delete"):
        mid = _clean_str(params.get("id"), 64)
        if not mid:
            return done(False, "id is required")
        row = svc.query_one(
            "SELECT * FROM app_agent_mail WHERE id = ? AND recipient = ?", (mid, agent_id)
        )
        if row is None:
            return done(False, "Unknown message id (or not addressed to you)")
        if op == "read":
            if str(row["status"]) == "unread":
                svc.execute(
                    "UPDATE app_agent_mail SET status = 'read', read_at = ? "
                    "WHERE id = ? AND recipient = ? AND status = 'unread'",
                    (_fmt(_agent_now(svc)), mid, agent_id),
                )
            fresh = dict(row)
            fresh["status"] = "read"
            return done(True, id=mid, thread=str(row["thread"] or ""),
                        message=_full(fresh), task_params=_task_params(row, max_chars),
                        reply_params=_reply_params(row))
        if op == "ack":
            svc.execute(
                "UPDATE app_agent_mail SET status = 'acked', read_at = COALESCE(read_at, ?) "
                "WHERE id = ? AND recipient = ?",
                (_fmt(_agent_now(svc)), mid, agent_id),
            )
            fresh = dict(row)
            fresh["status"] = "acked"
            return done(True, id=mid, thread=str(row["thread"] or ""),
                        message=_full(fresh), reply_params=_reply_params(row))
        svc.execute("DELETE FROM app_agent_mail WHERE id = ? AND recipient = ?", (mid, agent_id))
        return done(True, id=mid, thread=str(row["thread"] or ""))

    # op == "clear" — only this agent's received mail
    cur = svc.execute("DELETE FROM app_agent_mail WHERE recipient = ?", (agent_id,))
    return done(True, cleared=int(getattr(cur, "rowcount", 0) or 0))


def generate_agent_mail_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    lines = [app_header(_APP_ID, tab_label), status_open(), ""]
    if result is None:
        result = params.get("result") or params.get("last_result")

    if result and result.get("success") and result.get("message"):
        msg = result["message"]
        lines.append(f"  Read {msg.get('id', '')} [{str(msg.get('thread', ''))[:8]}] {msg.get('status', '')}")
        lines.append(f"  From: {msg.get('from', '')}  To: {msg.get('to', '')}")
        lines.append(f"  Subject: {msg.get('subject', '')}")
        body, _, _ = truncate_text(str(msg.get("body", "")), max_chars=600, marker="\u2026")
        lines.append(f"  Body: {body}")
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

    if result and result.get("task_params"):
        lines.append(f"  Next: task_board.add {result['task_params'][:160]}")
    if result and result.get("reply_params"):
        lines.append(f"  Next: reply {result['reply_params'][:160]}")
    if result and not result.get("success"):
        lines.append(error_line(result))
    elif result is None:
        lines.append(not_executed(
            'Run execute with {"op":"send","to":"<agent_id>","subject":"...","body":"..."}.'
        ))

    out, _, _, _ = truncate_lines("\n".join(lines), max_lines=_MAX_INTERFACE_LINES,
                                  max_chars=_MAX_INTERFACE_CHARS)
    return out


class AgentMailHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_agent_mail_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        svc = _get_svc(self.ctx)
        if svc is None:
            return {
                "success": False, "op": params.get("op", "inbox"), "agent_id": params.get("agent_id", ""),
                "unread_count": 0, "error": "Mail service unavailable (no agent-scoped DB handle)",
                "past_action_summary": "agent_mail failed: no DB handle",
            }
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        if not config:
            try:
                config = self.ctx.get_app_config(params.get("agent_id", ""), _APP_ID) or {}
            except Exception:
                config = {}
        result = execute_agent_mail(svc, params.get("agent_id", ""), params, config)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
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
