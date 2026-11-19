"""Capped webhook outbox for delivering agent results out of the box.

Extension-only: the only core import is AppHandler. Entries live in an
app-owned table reached through the agent-scoped DB handle carried by the
injected AppHandlerContext (duck-typed, no core internals). Delivery uses the
stdlib with a hard timeout, a destination guard and response caps. A shared
`apps/_lib/outbox` helper (and a shared network guard) is requested in
proposals/_lib-requests.md.
"""
from __future__ import annotations

import datetime
import ipaddress
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Optional

from apps._lib.interface import (
    app_header,
    error_line,
    join_lines,
    not_executed,
    status_open,
)
from apps._lib.output import truncate_text
from core.app.app_manager import AppHandler

_EPOCH = "1970-01-01T00:00:00+00:00"
_DEFAULT_TIMEOUT = 5
_MAX_TIMEOUT = 30
_DEFAULT_MAX_BODY = 2000
_MAX_MAX_BODY = 8000
_DEFAULT_MAX_QUEUE = 50
_MAX_MAX_QUEUE = 200
_DEFAULT_MAX_FLUSH = 5
_MAX_MAX_FLUSH = 20
_MAX_INTERFACE_LINES = 50
_MAX_TITLE = 120


def _get_svc(ctx) -> object | None:
    mgr = getattr(ctx, "_agent_app_mgr", None)
    return getattr(mgr, "_svc", None) if mgr is not None else None


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _agent_now(svc) -> datetime.datetime:
    """Mirror TimeService.now() from time_config (no core import)."""
    try:
        cfg = {r["key"]: r["value"] for r in svc.query("SELECT key, value FROM time_config")}
        real_epoch = datetime.datetime.fromisoformat(cfg.get("real_epoch", _EPOCH))
        agent_epoch = datetime.datetime.fromisoformat(cfg.get("agent_epoch", _EPOCH))
        ratio = float(cfg.get("ratio", "1.0"))
        if ratio <= 0:
            ratio = 1.0
        elapsed = (datetime.datetime.now(datetime.timezone.utc) - real_epoch).total_seconds()
        return agent_epoch + datetime.timedelta(seconds=elapsed * ratio)
    except Exception:
        return datetime.datetime.now(datetime.timezone.utc)


def _fmt(dt: datetime.datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _ensure_table(svc) -> None:
    svc.execute_script("""
        CREATE TABLE IF NOT EXISTS app_notify_outbox (
            id           TEXT PRIMARY KEY,
            agent_id     TEXT NOT NULL,
            title        TEXT DEFAULT '',
            message      TEXT NOT NULL,
            status       TEXT DEFAULT 'pending',
            response     TEXT DEFAULT '',
            created_at   TEXT NOT NULL,
            delivered_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_app_notify_outbox_agent
            ON app_notify_outbox(agent_id, status);
    """)


def _validate_url(url: str, allow_private: bool) -> tuple[str, str | None]:
    """Return (normalized_url, error). Blocks non-public destinations by default."""
    raw = str(url or "").strip()
    if not raw:
        return raw, "webhook_url is not configured"
    parts = urllib.parse.urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return raw, "webhook_url must be an http(s) URL with a host"
    host = parts.hostname
    try:
        literals = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80))
            literals = [ipaddress.ip_address(info[4][0]) for info in infos]
        except OSError:
            return raw, f"Could not resolve webhook host: {host}"
    if not literals:
        return raw, f"Could not resolve webhook host: {host}"
    if not allow_private:
        for ip in literals:
            if (ip.is_private or ip.is_loopback or ip.is_link_local
                    or ip.is_multicast or ip.is_reserved or ip.is_unspecified):
                return raw, f"Webhook host resolves to a non-public address: {host}"
    return raw, None


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Re-validate every redirect hop before following it.

    The one-time `_validate_url` check on the configured webhook is not enough:
    the default `urlopen` opener follows 3xx responses to any host, so a public
    webhook could bounce the POST to loopback / link-local metadata (SSRF).
    Mirrors the guard in `http_api`/`feed_reader`; kept app-local because a
    shared net guard is tracked separately in `proposals/_lib-requests.md`.
    """

    def __init__(self, allow_private: bool):
        self.allow_private = allow_private

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        newurl = urllib.parse.urljoin(req.full_url, newurl)
        _, err = _validate_url(newurl, self.allow_private)
        if err:
            raise urllib.error.URLError(err)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _summary(row) -> dict:
    return {
        "id": str(row["id"]),
        "title": str(row["title"] or ""),
        "message": str(row["message"] or ""),
        "status": str(row["status"] or "pending"),
        "created_at": str(row["created_at"] or ""),
        "delivered_at": str(row["delivered_at"] or "") if row["delivered_at"] else None,
    }


def _outbox_rows(svc, agent_id: str, limit: int) -> list[dict]:
    rows = svc.query(
        "SELECT * FROM app_notify_outbox WHERE agent_id = ? "
        "ORDER BY created_at DESC, id DESC LIMIT ?",
        (agent_id, limit),
    )
    return [_summary(r) for r in rows]


def _outbox_count(svc, agent_id: str) -> int:
    row = svc.query_one(
        "SELECT COUNT(*) AS cnt FROM app_notify_outbox WHERE agent_id = ?", (agent_id,)
    )
    return int(row["cnt"] or 0) if row else 0


def _send(svc, agent_id: str, message, title, max_queue: int, max_body: int) -> dict:
    text = str(message or "").strip()
    if not text:
        return {"success": False, "error": "message is required for send", "action": "send"}
    text = text[:max_body]
    title = str(title or "").strip()[:_MAX_TITLE]
    if _outbox_count(svc, agent_id) >= max_queue:
        return {
            "success": False,
            "error": f"Outbox full ({max_queue}). Clear or flush it first.",
            "action": "send",
        }
    entry_id = uuid.uuid4().hex[:10]
    svc.execute(
        "INSERT INTO app_notify_outbox (id, agent_id, title, message, status, response, "
        "created_at, delivered_at) VALUES (?, ?, ?, ?, 'pending', '', ?, NULL)",
        (entry_id, agent_id, title, text, _fmt(_agent_now(svc))),
    )
    return {
        "success": True,
        "action": "send",
        "agent_id": agent_id,
        "id": entry_id,
        "queued": True,
        "outbox_count": _outbox_count(svc, agent_id),
        "past_action_summary": f"Queued notification {entry_id}: {text[:60]}",
    }


def _list(svc, agent_id: str, limit: int, config: Optional[dict] = None) -> dict:
    entries = _outbox_rows(svc, agent_id, limit)
    return {
        "success": True,
        "action": "list",
        "agent_id": agent_id,
        "outbox": entries,
        "outbox_count": _outbox_count(svc, agent_id),
        "webhook_configured": bool((config or {}).get("webhook_url")),
        "past_action_summary": f"Listed {len(entries)} outbox entry/entries",
    }


def _flush(svc, agent_id: str, config: dict, max_body: int,
           max_queue: int, max_flush: int, timeout: int, allow_private: bool) -> dict:
    url, err = _validate_url(config.get("webhook_url", ""), allow_private)
    if err:
        return {"success": False, "error": err, "action": "flush"}
    rows = svc.query(
        "SELECT * FROM app_notify_outbox WHERE agent_id = ? AND status = 'pending' "
        "ORDER BY created_at ASC LIMIT ?",
        (agent_id, max_flush),
    )
    api_key = str(config.get("api_key", "") or "")
    delivered = 0
    failed = 0
    for row in rows:
        payload = json.dumps({
            "id": str(row["id"]),
            "title": str(row["title"] or ""),
            "message": str(row["message"] or ""),
        }).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        opener = urllib.request.build_opener(_SafeRedirectHandler(allow_private))
        status = ""
        response = ""
        ok = False
        try:
            with opener.open(req, timeout=timeout) as resp:  # guarded by _validate_url + redirect handler
                status = f"HTTP {resp.status}"
                final_url = resp.geturl()
                _, final_err = _validate_url(final_url, allow_private)
                if final_err:
                    raise urllib.error.URLError(final_err)
                raw = resp.read(max_body + 1)
                response, truncated, _ = truncate_text(
                    raw.decode("utf-8", errors="replace"),
                    max_chars=max_body, marker="…[truncated]",
                )
                ok = True
        except urllib.error.HTTPError as e:
            status = f"HTTP {e.code}"
            response = f"HTTP error: {e.code}"
        except Exception as e:  # network/timeout/parse — record, do not crash the turn
            status = "error"
            response = f"{type(e).__name__}: {e}"[:max_body]
        response = response[:max_body]
        svc.execute(
            "UPDATE app_notify_outbox SET status = ?, response = ?, delivered_at = ? "
            "WHERE id = ? AND agent_id = ?",
            ("delivered" if ok else "failed", f"{status} {response}".strip(),
             _fmt(_agent_now(svc)), str(row["id"]), agent_id),
        )
        if ok:
            delivered += 1
        else:
            failed += 1
    return {
        "success": True,
        "action": "flush",
        "agent_id": agent_id,
        "delivered": delivered,
        "failed": failed,
        "outbox": _outbox_rows(svc, agent_id, min(max_queue, _MAX_INTERFACE_LINES)),
        "outbox_count": _outbox_count(svc, agent_id),
        "webhook_configured": True,
        "past_action_summary": f"Flushed outbox: {delivered} delivered, {failed} failed",
    }


def _clear(svc, agent_id: str) -> dict:
    cur = svc.execute(
        "DELETE FROM app_notify_outbox WHERE agent_id = ? AND status = 'delivered'",
        (agent_id,),
    )
    cleared = int(getattr(cur, "rowcount", 0) or 0)
    return {
        "success": True,
        "action": "clear",
        "agent_id": agent_id,
        "cleared": cleared,
        "outbox_count": _outbox_count(svc, agent_id),
        "past_action_summary": f"Cleared {cleared} delivered outbox entry/entries",
    }


def execute_notify(svc, agent_id: str, params: dict, config: dict) -> dict:
    timeout = _clamp_int(config.get("timeout_seconds", _DEFAULT_TIMEOUT),
                         _DEFAULT_TIMEOUT, 1, _MAX_TIMEOUT)
    max_body = _clamp_int(config.get("max_body_chars", _DEFAULT_MAX_BODY),
                          _DEFAULT_MAX_BODY, 40, _MAX_MAX_BODY)
    max_queue = _clamp_int(config.get("max_queue", _DEFAULT_MAX_QUEUE),
                           _DEFAULT_MAX_QUEUE, 1, _MAX_MAX_QUEUE)
    max_flush = _clamp_int(config.get("max_flush", _DEFAULT_MAX_FLUSH),
                           _DEFAULT_MAX_FLUSH, 1, _MAX_MAX_FLUSH)
    allow_private = config.get("allow_private", False) is True

    if not agent_id:
        return {"success": False, "error": "agent_id is required"}

    try:
        _ensure_table(svc)
    except Exception as e:
        return {"success": False, "error": f"Could not initialise outbox: {e}"}

    action = str(params.get("action") or "send").lower()
    if action in ("send", "queue", "enqueue"):
        return _send(svc, agent_id, params.get("message", ""), params.get("title", ""),
                     max_queue, max_body)
    if action in ("flush", "deliver", "send_pending"):
        return _flush(svc, agent_id, config, max_body, max_queue,
                      max_flush, timeout, allow_private)
    if action in ("clear", "prune"):
        return _clear(svc, agent_id)
    return _list(svc, agent_id, _MAX_INTERFACE_LINES // 3, config)


def generate_notify_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    lines = [app_header("notify", tab_label), status_open(), ""]

    if result is None:
        result = params.get("result") or params.get("last_result")

    if result and result.get("success") and result.get("queued"):
        lines.append(f"  Queued: {result.get('id', '')}")
        if result.get("past_action_summary"):
            lines.append(f"  {result['past_action_summary']}")
    entries = (result or {}).get("outbox") if result else None
    if entries is None:
        entries = params.get("outbox", [])
    lines.append(f"  Outbox: {len(entries)} entry/entries")
    for e in entries:
        flag = "" if e.get("status") == "delivered" else f" [{e.get('status', 'pending')}]"
        lines.append(f"  {e.get('id', '')}{flag} {str(e.get('message', ''))[:80]}")
        if e.get("delivered_at"):
            lines.append(f"    delivered={e['delivered_at']}")

    if result and result.get("success") and result.get("action") == "flush":
        lines.append("")
        lines.append(f"  Flushed: {result.get('delivered', 0)} delivered, "
                     f"{result.get('failed', 0)} failed")
    elif result and result.get("success") and result.get("action") == "clear":
        lines.append("")
        lines.append(f"  Cleared: {result.get('cleared', 0)}")
    elif result and not result.get("success"):
        lines.append(error_line(result))
    elif result is None:
        lines.append(not_executed(
            'Run execute with {"action": "send"|"list"|"flush"|"clear"}.'))

    if len(lines) > _MAX_INTERFACE_LINES:
        lines = lines[:_MAX_INTERFACE_LINES - 1] + [
            f"  ... ({len(lines) - _MAX_INTERFACE_LINES + 1} more lines truncated)"
        ]
    return join_lines(lines)


class NotifyHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_notify_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        svc = _get_svc(self.ctx)
        if svc is None:
            return {
                "success": False,
                "error": "Notify service unavailable (no agent-scoped DB handle in handler context)",
                "past_action_summary": "Notify failed: no DB handle",
            }
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        result = execute_notify(svc, params.get("agent_id", ""), params, config)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": "notify",
                "tab_label": tab_label,
                "params": {"result": stored},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or f"Notify {params.get('action', 'send')}"
        return f"Notify failed: {result.get('error', 'unknown error')}"
