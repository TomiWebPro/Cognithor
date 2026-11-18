"""Ephemeral, addressed agent-to-agent short-message channel (offline).

Extension-only: the only core import is AppHandler. Messages live in an
app-owned table reached through the agent-scoped DB handle carried by the
injected AppHandlerContext (duck-typed, exactly like apps/notify + agent_mail).
The sender is ALWAYS the runner-injected trusted agent_id (#107). No subjects,
threads or ack lifecycle; poll uses a monotonically increasing id cursor and a
turn-driven wait hint (nothing can wake a sleeping agent). A shared
app-owned-table helper is requested in proposals/_lib-requests.md (gate owns
apps/_lib/).
"""
from __future__ import annotations

import datetime
import re
import uuid
from typing import Optional

from apps._lib.interface import app_header, error_line, not_executed, status_open
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "agent_chat"
_EPOCH = "1970-01-01T00:00:00+00:00"
_RECIPIENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")  # agent ids are mixed-case 6-char
_VALID_OPS = ("send", "poll", "clear")
_DEFAULT_MAX_ROWS = 20
_HARD_MAX_ROWS = 50
_DEFAULT_MAX_BODY = 400
_HARD_MAX_BODY = 500
_DEFAULT_MAX_KEPT = 100
_HARD_MAX_KEPT = 200
_DEFAULT_MAX_CHARS = 400
_HARD_MAX_CHARS = 500
_DEFAULT_POLL_WAIT = 30
_HARD_MAX_POLL_WAIT = 300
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
        CREATE TABLE IF NOT EXISTS app_agent_chat (
            seq         INTEGER PRIMARY KEY AUTOINCREMENT,
            id          TEXT NOT NULL UNIQUE,
            sender      TEXT NOT NULL,
            recipient   TEXT NOT NULL,
            body        TEXT NOT NULL,
            created_at  TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_app_agent_chat_recipient
            ON app_agent_chat(recipient, id);
    """)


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


def _inbox_size(svc, recipient: str) -> int:
    row = svc.query_one(
        "SELECT COUNT(*) AS cnt FROM app_agent_chat WHERE recipient = ?", (recipient,)
    )
    return int(_field(row, "cnt", 0) or 0)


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


def execute_agent_chat(svc, agent_id: str, params: dict, config: dict) -> dict:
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
        result["past_action_summary"] = (
            f"agent_chat: {op} -> new={result['new_count']} "
            f"last={str(result.get('last_id', ''))[:8]}"
        ) if ok else f"agent_chat failed: {err}"
        return result

    if not agent_id:
        return done(False, "agent_id is required")
    if op not in _VALID_OPS:
        return done(False, f"Unknown op: {op!r}")

    try:
        _ensure_table(svc)
    except Exception as e:
        return done(False, f"Could not initialise chat table: {e}")

    if op == "send":
        recipient = _clean_str(params.get("to"), 64)
        if not _RECIPIENT_RE.match(recipient):
            return done(False, f"Invalid recipient: {recipient!r}")
        body = _clean_str(params.get("body"), max_body)
        if not body:
            return done(False, "body is required")
        if _inbox_size(svc, recipient) >= max_kept:
            return done(False, f"Inbox full for {recipient} ({max_kept})")

        row = svc.query_one("SELECT COALESCE(MAX(seq), 0) + 1 AS n FROM app_agent_chat")
        seq = int(_field(row, "n", 1) or 1)
        # Monotonic, zero-padded prefix keeps lexicographic id order == time order;
        # the uuid4 suffix keeps ids unique across agents/restarts.
        mid = f"{seq:012d}-{uuid.uuid4().hex[:8]}"
        svc.execute(
            "INSERT INTO app_agent_chat (seq, id, sender, recipient, body, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (seq, mid, agent_id, recipient, body, _fmt(_agent_now(svc))),
        )
        pruned = svc.execute(
            "DELETE FROM app_agent_chat WHERE recipient = ? AND seq NOT IN "
            "(SELECT seq FROM app_agent_chat WHERE recipient = ? ORDER BY seq DESC LIMIT ?)",
            (recipient, recipient, max_kept),
        )
        did_prune = int(getattr(pruned, "rowcount", 0) or 0) > 0
        return done(True, id=mid, to=recipient, last_id=mid, new_count=0,
                    truncated=did_prune,
                    past_action_summary=f"agent_chat: send -> id={mid} to={recipient}")

    if op == "poll":
        last_id = _clean_str(params.get("last_id"), 64)
        if last_id:
            newer = svc.query(
                "SELECT * FROM app_agent_chat WHERE recipient = ? AND id > ? "
                "ORDER BY id ASC LIMIT ?", (agent_id, last_id, max_rows),
            ) or []
            count_row = svc.query_one(
                "SELECT COUNT(*) AS cnt FROM app_agent_chat WHERE recipient = ? AND id > ?",
                (agent_id, last_id),
            )
            new_count = int(_field(count_row, "cnt", 0) or 0)
            cursor_row = svc.query_one(
                "SELECT id FROM app_agent_chat WHERE recipient = ? AND id > ? "
                "ORDER BY id DESC LIMIT 1", (agent_id, last_id),
            )
            cursor = str(_field(cursor_row, "id", "") or last_id)
        else:
            newest = svc.query(
                "SELECT * FROM app_agent_chat WHERE recipient = ? "
                "ORDER BY id DESC LIMIT ?", (agent_id, max_rows),
            ) or []
            newer = list(reversed(newest))  # chat order: oldest first, newest last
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
    cur = svc.execute("DELETE FROM app_agent_chat WHERE recipient = ?", (agent_id,))
    return done(True, cleared=int(getattr(cur, "rowcount", 0) or 0))


def generate_agent_chat_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    lines = [app_header(_APP_ID, tab_label), status_open(), ""]
    if result is None:
        result = params.get("result") or params.get("last_result")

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
        svc = _get_svc(getattr(self, "ctx", None))
        if svc is None:
            return {
                "success": False, "op": params.get("op", "poll"),
                "agent_id": params.get("agent_id", ""), "messages": [],
                "new_count": 0, "error": "Chat service unavailable (no agent-scoped DB handle)",
                "past_action_summary": "agent_chat failed: no DB handle",
            }
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        if not config:
            try:
                config = self.ctx.get_app_config(params.get("agent_id", ""), _APP_ID) or {}
            except Exception:
                config = {}
        result = execute_agent_chat(svc, params.get("agent_id", ""), params, config)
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
