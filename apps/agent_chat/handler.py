"""Ephemeral, addressed agent-to-agent short-message channel (offline).

Extension-only: the only core import is AppHandler. Messages live in the
core-owned, agent+app-scoped record store reached through the injected
AppHandlerContext (``ctx.app_store``), and every timestamp comes from the
authoritative agent clock (``ctx.agent_now``) — no private ``_svc`` handle and
no hardcoded core SQL (issue #173). The sender is ALWAYS the runner-injected
trusted agent_id (#107). No subjects, threads or ack lifecycle; poll uses a
monotonically increasing id cursor and a turn-driven wait hint (nothing can
wake a sleeping agent). A shared app-owned-table helper is requested in
proposals/_lib-requests.md (gate owns apps/_lib/).
"""
from __future__ import annotations

import datetime
import re
import uuid
from typing import Optional

from apps._lib.interface import app_header, error_line, not_executed, tab_result
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "agent_chat"
# One shared record namespace for this app; recipient filtering happens in the
# handler against the trusted agent_id, exactly as the old single table did.
_STORE_SCOPE = "__shared__"
_RECIPIENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")  # agent ids are mixed-case 6-char
_VALID_OPS = ("send", "poll", "clear")
_DEFAULT_MAX_ROWS = 20
_HARD_MAX_ROWS = 50
_DEFAULT_MAX_BODY = 400
_HARD_MAX_BODY = 500
_DEFAULT_MAX_KEPT = 100
_HARD_MAX_KEPT = 200
_DEFAULT_MAX_TOTAL = 1000
_HARD_MAX_TOTAL = 5000
_DEFAULT_MAX_CHARS = 400
_HARD_MAX_CHARS = 500
_DEFAULT_POLL_WAIT = 30
_HARD_MAX_POLL_WAIT = 300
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


def _for_recipient(rows, recipient: str) -> list[dict]:
    return [r for r in rows if str(r.get("recipient", "")) == recipient]


def _message(row, max_chars: int) -> dict:
    body, was_cut, _ = truncate_text(
        str(row["body"] or ""), max_chars=max_chars, marker="\u2026"
    )
    return {
        "id": str(row["id"]),
        "from": str(row["sender"] or ""),
        "body": body,
        "created_at": str(row["created_at"] or ""),
        "_body_cut": was_cut,
    }


def execute_agent_chat(ctx, agent_id: str, params: dict, config: dict) -> dict:
    op = str(params.get("op") or "poll").lower()
    max_rows = _clamp_int(
        params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
        _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS,
    )
    max_body = _clamp_int(
        config.get("max_body_chars", _DEFAULT_MAX_BODY),
        _DEFAULT_MAX_BODY, 1, _HARD_MAX_BODY,
    )
    max_kept = _clamp_int(
        config.get("max_kept", _DEFAULT_MAX_KEPT),
        _DEFAULT_MAX_KEPT, 1, _HARD_MAX_KEPT,
    )
    max_total = _clamp_int(
        config.get("max_total_rows", _DEFAULT_MAX_TOTAL),
        _DEFAULT_MAX_TOTAL, 1, _HARD_MAX_TOTAL,
    )
    max_chars = _clamp_int(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    poll_wait = _clamp_int(
        config.get("poll_wait_seconds", _DEFAULT_POLL_WAIT),
        _DEFAULT_POLL_WAIT, 1, _HARD_MAX_POLL_WAIT,
    )

    def done(ok, err="", **kw):
        result = {
            "success": ok, "op": op, "agent_id": agent_id,
            "messages": [], "new_count": 0, "last_id": "", "wait_hint": "",
            "id": "", "cleared": 0, "truncated": False, "error": err,
        }
        result.update(kw)
        if not ok:
            result["past_action_summary"] = f"agent_chat failed: {err}"
        elif "past_action_summary" not in kw:
            # A caller-provided summary wins: "send" names the id and receiver.
            result["past_action_summary"] = (
                f"agent_chat: {op} -> new={result['new_count']} "
                f"last={str(result.get('last_id', ''))[:8]}"
            )
        return result

    if not agent_id:
        return done(False, "agent_id is required")
    if op not in _VALID_OPS:
        return done(False, f"Unknown op: {op!r}")

    store = _store(ctx)
    if store is None:
        return done(False, "Chat service unavailable (no agent-scoped record store)")
    now_str = _fmt(_now(ctx))
    rows = store.all()

    if op == "send":
        recipient = _clean_str(params.get("to"), 64)
        if not _RECIPIENT_RE.match(recipient):
            return done(False, f"Invalid recipient: {recipient!r}")
        body = _clean_str(params.get("body"), max_body)
        if not body:
            return done(False, "body is required")
        inbox = _for_recipient(rows, recipient)
        if len(inbox) >= max_kept:
            return done(False, f"Inbox full for {recipient} ({max_kept})")

        seq = max([int(_field(r, "seq", 0) or 0) for r in rows], default=0) + 1
        # Monotonic, zero-padded prefix keeps lexicographic id order == time order;
        # the uuid4 suffix keeps ids unique across agents/restarts.
        mid = f"{seq:012d}-{uuid.uuid4().hex[:8]}"
        store.put(mid, {
            "seq": seq, "id": mid, "sender": agent_id,
            "recipient": recipient, "body": body, "created_at": now_str,
        })
        kept = sorted(inbox, key=lambda r: int(_field(r, "seq", 0) or 0),
                      reverse=True)[:max_kept]
        kept_ids = {str(_field(r, "id", "")) for r in kept}
        did_prune = False
        pruned_ids: set[str] = set()
        for r in inbox:
            if str(_field(r, "id", "")) not in kept_ids:
                if store.delete(str(_field(r, "id", ""))):
                    pruned_ids.add(str(_field(r, "id", "")))
                did_prune = True
        # Issue #296: global ceiling across ALL recipients in the __shared__
        # bucket, enforced oldest-first from the in-memory rows.
        new_row = {"id": mid, "seq": seq, "created_at": now_str}
        trimmed = 0
        live_rows = [r for r in rows
                     if str(_field(r, "id", "")) not in pruned_ids]
        live_total = len(live_rows) + 1
        if live_total > max_total:
            ordered = sorted(live_rows + [new_row],
                             key=lambda r: (int(_field(r, "seq", 0) or 0),
                                            str(_field(r, "id", ""))))
            for victim in ordered[:live_total - max_total]:
                if store.delete(str(_field(victim, "id", ""))):
                    trimmed += 1
        return done(True, id=mid, to=recipient, last_id=mid, new_count=0,
                    truncated=(did_prune or trimmed > 0), trimmed=trimmed,
                    past_action_summary=f"agent_chat: send -> id={mid} to={recipient}")

    if op == "poll":
        inbox = _for_recipient(rows, agent_id)
        last_id = _clean_str(params.get("last_id"), 64)
        if last_id:
            newer_all = [r for r in inbox if str(_field(r, "id", "")) > last_id]
            newer = sorted(newer_all, key=lambda r: str(_field(r, "id", "")))[:max_rows]
            new_count = len(newer_all)
            cursor = max((str(_field(r, "id", "")) for r in newer), default=last_id)
        else:
            newer = sorted(inbox, key=lambda r: str(_field(r, "id", "")),
                           reverse=True)[:max_rows]
            newer = list(reversed(newer))  # chat order: oldest first, newest last
            new_count = len(newer)
            cursor = str(newer[-1]["id"]) if newer else ""

        messages = []
        body_cut = False
        for r in newer:
            msg = _message(r, max_chars)
            body_cut = body_cut or bool(msg.pop("_body_cut", False))
            messages.append(msg)

        result = done(True, messages=messages, new_count=new_count, last_id=cursor,
                      truncated=(new_count > len(newer)) or body_cut)
        if new_count == 0:
            result["wait_hint"] = (
                f"wait {poll_wait}s for a reply (turn-driven polling; "
                "this never wakes a sleeping agent)"
            )
            result["_wait_seconds"] = poll_wait
        return result

    # op == "clear" — only this agent's received messages (sender keeps no copy)
    inbox = _for_recipient(rows, agent_id)
    for r in inbox:
        store.delete(str(_field(r, "id", "")))
    return done(True, cleared=len(inbox))


def generate_agent_chat_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    lines = [app_header(_APP_ID, tab_label), ""]
    if result is None:
        result = tab_result(params)

    if result and result.get("success"):
        lines.append(f"  New: {result.get('new_count', 0)}")
        msgs = result.get("messages") or []
        if result.get("op") == "send" and result.get("id"):
            lines.append(f"  Sent: {result.get('id')} -> {result.get('to', '')}")
        for m in msgs:
            lines.append(f"  {m.get('from', '')}: {m.get('body', '')}")
        if result.get("wait_hint"):
            lines.append(f"  {result['wait_hint']}")
        else:
            lines.append(f"  Next: poll with {{\"last_id\": \"{str(result.get('last_id', ''))[:64]}\"}}")
        if result.get("truncated"):
            lines.append("  (output truncated to caps)")
    elif result:
        lines.append(error_line(result))
    else:
        lines.append(not_executed(
            'Run execute with {"op":"send","to":"<agent_id>","body":"ping"} '
            'or {"op":"poll"}.'
        ))

    out, _, _, _ = truncate_lines(
        "\n".join(lines), max_lines=_MAX_INTERFACE_LINES, max_chars=_MAX_INTERFACE_CHARS
    )
    return out


class AgentChatHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_agent_chat_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        ctx = getattr(self, "ctx", None)
        if _store(ctx) is None:
            return {
                "success": False, "op": params.get("op", "poll"),
                "agent_id": params.get("agent_id", ""), "messages": [],
                "new_count": 0, "error": "Chat service unavailable (no agent-scoped DB handle)",
                "past_action_summary": "agent_chat failed: no DB handle",
            }
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        if not config:
            try:
                config = ctx.get_app_config(params.get("agent_id", ""), _APP_ID) or {}
            except Exception:
                config = {}
        result = execute_agent_chat(ctx, params.get("agent_id", ""), params, config)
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
            return result.get("past_action_summary") or (
                f"agent_chat: {result.get('op', 'poll')}"
            )
        return f"agent_chat failed: {result.get('error', 'unknown error')}"
