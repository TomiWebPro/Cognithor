"""Capped webhook outbox for delivering agent results out of the box.

Extension-only: the only core import is AppHandler. Entries live in an
agent+app-scoped record store exposed by ``AppHandlerContext.app_store`` and the
clock comes from the authoritative ``ctx.agent_now()`` (issue #134) — no private
``_svc`` handle and no hardcoded core table names. Delivery uses the stdlib
with a hard timeout, a destination guard and response caps; a shared
`apps/_lib/outbox` helper (and a shared network guard) is still requested in
proposals/_lib-requests.md.
"""
from __future__ import annotations

import datetime
import http.client
import ipaddress
import json
import socket
import ssl
import threading
import time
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
    tab_result,
)
from apps._lib.output import truncate_text
from apps._lib.net_guard import is_blocked_ip as _is_blocked_ip
from core.app.app_manager import AppHandler

_DEFAULT_TIMEOUT = 5
_MAX_TIMEOUT = 30
_DEFAULT_MAX_BODY = 2000
_MAX_MAX_BODY = 8000
_DEFAULT_MAX_QUEUE = 50
_MAX_MAX_QUEUE = 200
_DEFAULT_MAX_FLUSH = 5
_MAX_MAX_FLUSH = 20
_MAX_REDIRECTS = 5
_MAX_INTERFACE_LINES = 50
_MAX_TITLE = 120


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


from apps._lib.schedule import iso_seconds as _fmt


_DNS_TIMEOUT_CAP = 5.0
# Issue #265: cap concurrent DNS workers per app so a burst of timed-out
# lookups cannot strand an unbounded number of daemon threads inside
# getaddrinfo. Saturation returns None (the existing resolve-failure
# path) instead of spawning another worker.
_DNS_WORKER_SEMAPHORE = threading.Semaphore(8)


def _getaddrinfo_bounded(hostname: str, port: int,
                         timeout_seconds: Optional[float] = None) -> Optional[list]:
    """Bound ``socket.getaddrinfo`` with a deadline (issue #190).

    getaddrinfo has no timeout argument and blocks synchronously, so a
    blackholing/attacker-controlled resolver would hang the agent (and the
    human simulator) turn well past the connection timeout. Run the lookup on
    a daemon worker and join with a cap; on expiry return None so each caller's
    existing error path renders an observable failure. An expired daemon thread
    is simply left to finish; it never keeps the process alive.
    """
    box: dict = {}

    def worker():
        try:
            try:
                box["infos"] = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
            except Exception as exc:
                box["error"] = exc
        finally:
            _DNS_WORKER_SEMAPHORE.release()

    if not _DNS_WORKER_SEMAPHORE.acquire(blocking=False):
        return None
    try:
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
    except Exception:
        _DNS_WORKER_SEMAPHORE.release()
        return None
    budget = _DNS_TIMEOUT_CAP if timeout_seconds is None else min(
        float(timeout_seconds), _DNS_TIMEOUT_CAP
    )
    thread.join(timeout=max(0.0, budget))
    if thread.is_alive():
        return None
    return box.get("infos")


def _validate_url(url: str, allow_private: bool, timeout_seconds: Optional[float] = None) -> tuple[str, str | None]:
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
            _port = parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError:
            return raw, "webhook_url has an invalid port"
        infos = _getaddrinfo_bounded(host, _port, timeout_seconds)
        if infos is None:
            return raw, f"Could not resolve webhook host: {host}"
        literals = [ipaddress.ip_address(info[4][0]) for info in infos]
    if not literals:
        return raw, f"Could not resolve webhook host: {host}"
    if not allow_private:
        for ip in literals:
            # Issue #333: shared policy also blocks 100.64.0.0/10 (CGNAT).
            if _is_blocked_ip(ip):
                return raw, f"Webhook host resolves to a non-public address: {host}"
    return raw, None


# Issue #174: `_validate_url` resolves the webhook host to check public-ness,
# but urllib then resolves it AGAIN at connect time — a DNS-rebinding TOCTOU.
# Pin the socket to the address validated here (keeping the original Host/SNI)
# so the checked address is the one actually connected to. App-local copies of
# fetch_url's pattern pending the shared apps/_lib/net.py helper (builders may
# not edit apps/_lib/).


def _with_port(ip: str, host: str) -> str:
    """Keep the port urllib supplies in ``host`` while substituting a pinned IP."""
    if ":" in host:
        if host.startswith("["):
            return f"[{ip}]:" + host.rsplit(":", 1)[1]
        return f"{ip}:" + host.rsplit(":", 1)[1]
    return ip


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection to a pinned IP with SNI/certs for the real hostname."""

    def __init__(self, host, *args, sni_host: Optional[str] = None, **kwargs):
        super().__init__(host, *args, **kwargs)
        self._sni_host = sni_host or self.host

    def connect(self):
        self.sock = socket.create_connection(
            (self.host, self.port), self.timeout, self.source_address
        )
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self._sni_host)


class _PinnedHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, resolve):
        super().__init__()
        self._resolve = resolve

    def http_open(self, req):
        ip, err = self._resolve(req.full_url)
        if err:
            raise urllib.error.URLError(err)
        def factory(host, *args, **kwargs):
            return http.client.HTTPConnection(_with_port(ip, host), *args, **kwargs)
        return self.do_open(factory, req)


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, resolve, context=None):
        super().__init__(context=context)
        self._resolve = resolve

    def https_open(self, req):
        ip, err = self._resolve(req.full_url)
        if err:
            raise urllib.error.URLError(err)
        sni_host = urllib.parse.urlsplit(req.full_url).hostname or ""
        def factory(host, *args, **kwargs):
            return _PinnedHTTPSConnection(
                _with_port(ip, host), *args, context=self._context,
                sni_host=sni_host, **kwargs
            )
        return self.do_open(factory, req)


def _pinned_ip_for(url: str, allow_private: bool, timeout_seconds: Optional[float] = None) -> tuple[Optional[str], str | None]:
    """Resolve the webhook host once and return (ip, error) for pinning."""
    raw = str(url or "").strip()
    parts = urllib.parse.urlsplit(raw)
    host = parts.hostname or ""
    # Issue #560: malformed ports raise ValueError outside the error path.
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return None, "webhook_url has an invalid port"
    try:
        literals = [ipaddress.ip_address(host)]
    except (ValueError, TypeError):
        infos = _getaddrinfo_bounded(host, port, timeout_seconds)
        literals = []
        if infos is not None:
            try:
                literals = [ipaddress.ip_address(info[4][0]) for info in infos if info[4]]
            except (OSError, ValueError):
                literals = []
    if not literals:
        return None, f"Could not resolve webhook host: {host}"
    if not allow_private:
        for ip in literals:
            # Issue #333: shared policy also blocks 100.64.0.0/10 (CGNAT).
            if _is_blocked_ip(ip):
                return None, f"Webhook host resolves to a non-public address: {host}"
    return str(literals[0]), None


def _build_pinned_opener(resolve, *extra):
    return urllib.request.build_opener(
        _PinnedHTTPHandler(resolve), _PinnedHTTPSHandler(resolve), *extra
    )


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Re-validate every redirect hop before following it.

    The one-time `_validate_url` check on the configured webhook is not enough:
    the default `urlopen` opener follows 3xx responses to any host, so a public
    webhook could bounce the POST to loopback / link-local metadata (SSRF).
    Mirrors the guard in `http_api`/`feed_reader`; kept app-local because a
    shared net guard is tracked separately in `proposals/_lib-requests.md`.
    """

    def __init__(self, allow_private: bool, max_bytes: int = _MAX_MAX_BODY,
                 deadline: Optional[float] = None):
        self.allow_private = allow_private
        # Issue #208: bound the chain and carry one deadline per flush across
        # every hop of every delivery instead of a fresh timeout per hop.
        self.max_bytes = max_bytes
        self.deadline = deadline
        self.max_redirections = _MAX_REDIRECTS

    def http_error_302(self, req, fp, code, msg, headers):
        # Issue #208: the stdlib's bare fp.read() on each 3xx body lets a
        # malicious webhook stream an unbounded intermediate response. Drain at
        # most the body cap, close, then let the stdlib run its URL/loop checks
        # and call redirect_request() for destination validation.
        # Issue #471: respect the flush deadline while draining — a trickling
        # 3xx body must surface as a bounded error, not hang the flush.
        try:
            _read_bounded(fp, self.max_bytes, self.deadline)
        except TimeoutError as e:
            try:
                fp.close()
            except Exception:
                pass
            raise urllib.error.URLError(f"Redirect body drain timed out: {e}")
        except Exception:
            pass
        finally:
            try:
                fp.close()
            except Exception:
                pass
        if self.deadline is not None:
            req.timeout = max(0.0, self.deadline - time.monotonic())
        return super().http_error_302(req, fp, code, msg, headers)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        newurl = urllib.parse.urljoin(req.full_url, newurl)
        _, err = _validate_url(newurl, self.allow_private)
        if err:
            raise urllib.error.URLError(err)
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is None:
            return None
        # Issue #171: urllib copies every header except content-length/content-
        # type into the redirected Request, so the configured bearer token would
        # be delivered to an unrelated public redirect target. Drop credentials
        # as soon as a hop leaves the previous hop's origin.
        old = urllib.parse.urlsplit(req.full_url)
        new = urllib.parse.urlsplit(newurl)
        # Issue #560: a malformed redirect port must not escape as an
        # uncaught ValueError; treat as cross-origin so credentials are dropped.
        try:
            old_origin = (
                (old.scheme or "").lower(), (old.hostname or "").lower(),
                old.port or (443 if old.scheme == "https" else 80),
            )
            new_origin = (
                (new.scheme or "").lower(), (new.hostname or "").lower(),
                new.port or (443 if new.scheme == "https" else 80),
            )
        except ValueError:
            old_origin, new_origin = None, None
        if new_origin != old_origin:
            drop = {"authorization", "proxy-authorization", "cookie"}
            redirected.headers = {
                k: v for k, v in redirected.headers.items()
                if k.lower() not in drop
            }
        return redirected


def _summary(row: dict) -> dict:
    return {
        "id": str(row.get("id") or ""),
        "title": str(row.get("title") or ""),
        "message": str(row.get("message") or ""),
        "status": str(row.get("status") or "pending"),
        "created_at": str(row.get("created_at") or ""),
        "delivered_at": str(row["delivered_at"] or "") if row.get("delivered_at") else None,
    }


def _outbox_rows(store, agent_id: str, limit: int) -> list[dict]:
    rows = store.all()
    rows.sort(key=lambda r: (str(r.get("created_at") or ""), str(r.get("id") or "")),
              reverse=True)
    return [_summary(r) for r in rows[:limit]]


def _outbox_count(store, agent_id: str) -> int:
    return len(store.all())


def _send(store, agent_id: str, message, title, max_queue: int, max_body: int,
          now: datetime.datetime) -> dict:
    text = str(message or "").strip()
    if not text:
        return {"success": False, "error": "message is required for send", "action": "send"}
    text = text[:max_body]
    title = str(title or "").strip()[:_MAX_TITLE]
    if _outbox_count(store, agent_id) >= max_queue:
        return {
            "success": False,
            "error": f"Outbox full ({max_queue}). Clear or flush it first.",
            "action": "send",
        }
    entry_id = uuid.uuid4().hex[:10]
    store.put(entry_id, {
        "id": entry_id, "agent_id": agent_id, "title": title, "message": text,
        "status": "pending", "response": "", "created_at": _fmt(now),
        "delivered_at": None,
    })
    return {
        "success": True,
        "action": "send",
        "agent_id": agent_id,
        "id": entry_id,
        "queued": True,
        "outbox_count": _outbox_count(store, agent_id),
        "past_action_summary": f"Queued notification {entry_id}: {text[:60]}",
    }


def _list(store, agent_id: str, limit: int, config: Optional[dict] = None) -> dict:
    entries = _outbox_rows(store, agent_id, limit)
    return {
        "success": True,
        "action": "list",
        "agent_id": agent_id,
        "outbox": entries,
        "outbox_count": _outbox_count(store, agent_id),
        "webhook_configured": bool((config or {}).get("webhook_url")),
        "past_action_summary": f"Listed {len(entries)} outbox entry/entries",
    }


def _read_bounded(resp, max_bytes: int, deadline) -> bytes:
    """Read at most ``max_bytes + 1`` with wall-clock deadline checks (#471/#472).

    Same rationale as the ``http_api`` copy: the socket timeout is idle-only,
    so chunk the read and check the shared flush ``deadline`` after each
    chunk. Raises ``TimeoutError`` on exhaustion.
    """
    buf = bytearray()
    while len(buf) <= max_bytes:
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError("Response read timed out (flush deadline exhausted)")
        try:
            chunk = resp.read(min(8192, max_bytes + 1 - len(buf)))
        except TimeoutError:
            raise
        except Exception:
            break
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def _flush(store, agent_id: str, config: dict, max_body: int,
           max_queue: int, max_flush: int, timeout: int, allow_private: bool,
           now: datetime.datetime) -> dict:
    url, err = _validate_url(config.get("webhook_url", ""), allow_private, timeout)
    if err:
        return {"success": False, "error": err, "action": "flush"}
    rows = [r for r in store.all() if str(r.get("status") or "") == "pending"]
    rows.sort(key=lambda r: str(r.get("created_at") or ""))
    rows = rows[:max_flush]
    api_key = str(config.get("api_key", "") or "")
    # Issue #262: never send the configured bearer token over cleartext HTTP.
    # An http:// webhook with an api_key configured is refused with an
    # observable error (mirrors the http_api https→http credential policy).
    # Uncredentialed http webhooks — and loopback testing via allow_private
    # with no api_key — keep working.
    if api_key and urllib.parse.urlsplit(url).scheme == "http" and not allow_private:
        return {
            "success": False,
            "action": "flush",
            "agent_id": agent_id,
            "delivered": 0,
            "failed": 0,
            "error": "refusing to send configured bearer token over cleartext http; use an https webhook_url",
            "past_action_summary": "Flush blocked by credential policy (cleartext http webhook with api_key)",
        }
    delivered = 0
    failed = 0
    timed_out = False
    skipped = 0
    # Issue #208: one wall-clock budget for the whole flush, shared by every
    # delivery and every redirect hop, so an endless 3xx chain cannot multiply
    # the timeout by the number of queued messages.
    deadline = time.monotonic() + timeout
    for row in rows:
        # Issue #283: stop starting new deliveries once the flush budget is
        # gone; report the skip observably instead of blocking for
        # max_flush × timeout.
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            skipped += 1
            continue
        payload = json.dumps({
            "id": str(row.get("id") or ""),
            "title": str(row.get("title") or ""),
            "message": str(row.get("message") or ""),
        }).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        # Issue #283: every per-message step shares the flush budget — DNS,
        # open and response re-validation all get the remainder, not a fresh
        # full timeout, so queued messages cannot multiply the wall clock.
        remaining = max(0.0, deadline - time.monotonic())
        opener = _build_pinned_opener(
            lambda u: _pinned_ip_for(u, allow_private, remaining),
            _SafeRedirectHandler(allow_private, max_bytes=max_body,
                                 deadline=deadline),
        )
        status = ""
        response = ""
        ok = False
        try:
            # Issue #208: remaining flush budget, not a fresh full timeout.
            with opener.open(req, timeout=max(0.0, deadline - time.monotonic())) as resp:  # guarded by _validate_url + redirect handler
                status = f"HTTP {resp.status}"
                final_url = resp.geturl()
                _, final_err = _validate_url(
                    final_url, allow_private,
                    max(0.0, deadline - time.monotonic()),
                )
                if final_err:
                    raise urllib.error.URLError(final_err)
                # Issue #472: chunk the final body read against the flush
                # deadline so a trickling 200 cannot hang the whole flush.
                try:
                    raw = _read_bounded(resp, max_body, deadline)
                except TimeoutError:
                    timed_out = True
                    raise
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
        updated = dict(row)
        updated["status"] = "delivered" if ok else "failed"
        updated["response"] = f"{status} {response}".strip()
        updated["delivered_at"] = _fmt(now)
        store.put(str(row.get("id") or ""), updated)
        if ok:
            delivered += 1
        else:
            failed += 1
    # Issue #283: surface flush-budget exhaustion observably so the simulator
    # turn ends with a visible outcome instead of silently dropping rows.
    summary = f"Flushed outbox: {delivered} delivered, {failed} failed"
    if timed_out:
        summary += f" (timed_out, {skipped} skipped)"
    return {
        "success": True,
        "action": "flush",
        "agent_id": agent_id,
        "delivered": delivered,
        "failed": failed,
        "timed_out": timed_out,
        "skipped": skipped,
        "outbox": _outbox_rows(store, agent_id, min(max_queue, _MAX_INTERFACE_LINES)),
        "outbox_count": _outbox_count(store, agent_id),
        "webhook_configured": True,
        "past_action_summary": summary,
    }


def _clear(store, agent_id: str) -> dict:
    cleared = 0
    for row in store.all():
        if str(row.get("status") or "") == "delivered" and store.delete(str(row.get("id") or "")):
            cleared += 1
    return {
        "success": True,
        "action": "clear",
        "agent_id": agent_id,
        "cleared": cleared,
        "outbox_count": _outbox_count(store, agent_id),
        "past_action_summary": f"Cleared {cleared} delivered outbox entry/entries",
    }


def execute_notify(ctx, agent_id: str, params: dict, config: dict) -> dict:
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

    store = ctx.app_store(agent_id, "notify")
    if store is None:
        return {"success": False, "error": "Notify service unavailable (no handler context)"}
    now = ctx.agent_now() or datetime.datetime.now(datetime.timezone.utc)

    action = str(params.get("action") or "send").lower()
    if action in ("send", "queue", "enqueue"):
        return _send(store, agent_id, params.get("message", ""), params.get("title", ""),
                     max_queue, max_body, now)
    if action in ("flush", "deliver", "send_pending"):
        return _flush(store, agent_id, config, max_body, max_queue,
                      max_flush, timeout, allow_private, now)
    if action in ("clear", "prune"):
        return _clear(store, agent_id)
    return _list(store, agent_id, _MAX_INTERFACE_LINES // 3, config)


def generate_notify_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    lines = [app_header("notify", tab_label), status_open(), ""]

    if result is None:
        result = tab_result(params)

    if result and result.get("success") and result.get("queued"):
        lines.append(f"  Queued: {result.get('id', '')}")
        if result.get("past_action_summary"):
            lines.append(f"  {result['past_action_summary']}")
    entries = (result or {}).get("outbox") if result else None
    if entries is None:
        entries = params.get("outbox", [])
    count = result.get("outbox_count", len(entries)) if result else len(entries)
    lines.append(f"  Outbox: {count} entry/entries")
    for e in entries[:3]:
        flag = "" if e.get("status") == "delivered" else f" [{e.get('status', 'pending')}]"
        lines.append(f"  {e.get('id', '')}{flag} {str(e.get('message', ''))[:60]}")
        if e.get("delivered_at"):
            lines.append(f"    delivered={e['delivered_at']}")
    if len(entries) > 3:
        lines.append(f"  ... {len(entries) - 3} more in execute result; re-run with {{'action':'list'}} to refresh.")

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
        if self.ctx is None:
            return {
                "success": False,
                "error": "Notify service unavailable (no handler context)",
                "past_action_summary": "Notify failed: no handler context",
            }
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        result = execute_notify(self.ctx, params.get("agent_id", ""), params, config)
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
