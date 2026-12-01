from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import threading
import time
import urllib.parse
from typing import Optional

from core.app.app_manager import AppHandler
from apps._lib.net_guard import is_blocked_ip as _is_blocked_ip
from apps._lib.output import truncate_text, mark_truncated

_DEFAULT_TIMEOUT = 10
_MAX_TIMEOUT = 30
_DEFAULT_MAX_BYTES = 65536
_MAX_MAX_BYTES = 262144
_BODY_PREVIEW_CHARS = 4000
# Issue #056: tab params are persisted and the interface is rebuilt every
# turn, so a separate, much smaller cap applies to the body stored there.
_PERSIST_BODY_CHARS = 800
_MAX_REDIRECTS = 5
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    if n < lo:
        n = lo
    if n > hi:
        n = hi
    return n


def _read_bounded(resp, max_bytes: int, deadline) -> bytes:
    """Read at most ``max_bytes + 1`` with wall-clock deadline checks (#472).

    The socket timeout is idle-only, so chunk the read and check the shared
    per-call ``deadline`` after each chunk. Raises ``TimeoutError`` on
    exhaustion so the caller returns its bounded failure shape.
    """
    buf = bytearray()
    while len(buf) <= max_bytes:
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError("Response read timed out (per-call deadline exhausted)")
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


def _attach_tab_update(
    result: dict,
    params: dict,
    app_id: str,
    *,
    state: dict | None = None,
    condition=None,
) -> dict:
    """Attach a sanitized ``_update_tabs`` payload for a labeled tab (issue #089).

    Local stand-in for the shared helper requested in
    ``proposals/_lib-requests.md``; builders may not edit ``apps/_lib/``.
    ``condition`` is optional — callers may use it to persist only on a
    selected outcome. Fetch_url intentionally passes none (issue #061): a
    labeled tab must reflect the latest attempt even when it failed.
    """
    tab_label = params.get("_tab_label") or params.get("tab_label")
    if not tab_label:
        return result
    if condition is not None and not condition(result):
        return result
    stored = state if state is not None else result
    stored = {k: v for k, v in stored.items() if not k.startswith("_")}
    result["_update_tabs"] = [
        {"app_id": app_id, "tab_label": tab_label, "params": {"result": stored}}
    ]
    return result


def _decode_body(data: bytes, content_type: str) -> str:
    charset = "utf-8"
    if "charset=" in (content_type or "").lower():
        try:
            part = content_type.lower().split("charset=", 1)[1].split(";", 1)[0].strip()
            if part:
                charset = part.strip('"\'')
        except Exception:
            charset = "utf-8"
    try:
        return data.decode(charset, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def _normalize_allowed_hosts(allowed_hosts) -> set[str]:
    hosts: set[str] = set()
    if isinstance(allowed_hosts, str):
        items = [h.strip() for h in allowed_hosts.split(",")]
    elif isinstance(allowed_hosts, list):
        items = [str(h).strip() for h in allowed_hosts]
    else:
        items = []
    for h in items:
        if not h:
            continue
        h = h.lower().rstrip(".")
        if h.startswith("[") and h.endswith("]"):
            h = h[1:-1]
        hosts.add(h)
    return hosts


def _host_matches_allowlist(hostname: str, allowed_hosts: set[str]) -> bool:
    host = (hostname or "").lower().rstrip(".")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if host in allowed_hosts:
        return True
    return any(host == ah or host.endswith("." + ah) for ah in allowed_hosts if ah)


# Issue #333: destination policy lives in apps/_lib/net_guard.py so every
# network app blocks the same ranges (including 100.64.0.0/10).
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


def _resolve_public_ips(hostname: str, port: int, timeout_seconds: Optional[float] = None) -> tuple[list[str], str | None]:
    """Resolve once; all-or-nothing public-address check.

    Returns (addresses, None) on success or ([], error) when any resolved
    address is non-public/unparseable or resolution fails. Callers pin the
    actual connection to one of the returned addresses, so the address that
    was validated is the address that is connected to (no check/connect skew).
    """
    infos = _getaddrinfo_bounded(hostname, port, timeout_seconds)
    if infos is None:
        return [], f"Could not resolve host: {hostname}"

    addrs: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        addrs.append(sockaddr[0])
    if not addrs:
        return [], f"Could not resolve host: {hostname}"

    for addr in addrs:
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return [], f"Blocked destination host/IP (unparseable resolved address): {hostname}"
        if _is_blocked_ip(ip):
            return [], f"Blocked destination host/IP (not public): {hostname}"
    return addrs, None


def _validate_destination(url: str, allowed_hosts: Optional[set[str]] = None, timeout_seconds: Optional[float] = None) -> str | None:
    allowed_hosts = allowed_hosts or set()
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        return "Invalid URL"
    if parsed.scheme not in ("http", "https"):
        return "Only http/https URLs are supported"
    hostname = parsed.hostname
    if not hostname:
        return "URL must include a host"
    # Issue #560: ParseResult.port raises ValueError on malformed ports
    # (":abc", ":99999"). Read it inside the validator so a model-supplied
    # URL gets the structured invalid-port error (with the tab update) rather
    # than escaping as an uncaught handler exception.
    try:
        _port_probe = parsed.port
    except ValueError:
        return "Invalid URL port"
    del _port_probe
    if _host_matches_allowlist(hostname, allowed_hosts):
        return None

    host_for_ip = hostname
    if host_for_ip.startswith("[") and host_for_ip.endswith("]"):
        host_for_ip = host_for_ip[1:-1]

    # Literal IP
    try:
        ip = ipaddress.ip_address(host_for_ip)
        if _is_blocked_ip(ip):
            return f"Blocked destination host/IP (not public): {hostname}"
        return None
    except ValueError:
        pass

    # DNS resolution: all resolved addresses must be public.
    # The addresses themselves are returned to the caller for connection
    # pinning (issue #088); validation-only callers ignore them.
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        return "Invalid URL port"
    _, error = _resolve_public_ips(hostname, port, timeout_seconds)
    return error


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection to a pinned IP with SNI/certs for the real hostname.

    Issue #088: resolving a hostname and then letting the HTTP stack resolve
    it AGAIN at connect time re-opens DNS-rebinding TOCTOU. We connect to the
    already-validated IP but present the original hostname via Host/SNI so
    virtual hosting and certificate verification keep working.
    """

    def __init__(self, host, *args, sni_host: Optional[str] = None, **kwargs):
        super().__init__(host, *args, **kwargs)
        self._sni_host = sni_host or host

    def connect(self):
        self.sock = socket.create_connection(
            (self.host, self.port), self.timeout, self.source_address
        )
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self._sni_host)


def _single_pinned_request(
    parsed: urllib.parse.ParseResult,
    pinned_ip: str,
    method: str,
    req_headers: dict,
    timeout_seconds: float,
) -> tuple[int, str, object, http.client.HTTPMessage]:
    """One HTTP transaction against a pinned IP. Returns (status, reason, body_reader, headers).

    ``timeout_seconds`` is the *remaining* share of the caller's overall
    deadline (#218), not a fresh full per-hop budget. http.client accepts a
    float socket timeout.
    """
    scheme = parsed.scheme
    host = parsed.hostname or ""
    port = parsed.port or (443 if scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query

    default_port = 443 if scheme == "https" else 80
    host_header = host if port == default_port else f"{host}:{port}"

    if scheme == "https":
        conn = _PinnedHTTPSConnection(
            pinned_ip, port, timeout=timeout_seconds,
            context=ssl.create_default_context(), sni_host=host,
        )
    else:
        conn = http.client.HTTPConnection(pinned_ip, port, timeout=timeout_seconds)
    try:
        conn.putrequest(method, path, skip_host=True)
        conn.putheader("Host", host_header)
        for k, v in req_headers.items():
            if k.lower() == "host":
                continue
            conn.putheader(k, v)
        conn.endheaders()
        resp = conn.getresponse()
        return resp.status, resp.reason, resp, resp.headers
    except Exception:
        try:
            conn.close()
        except Exception:
            pass
        raise


def execute_fetch_url(
    url: str,
    method: str = "GET",
    headers: Optional[dict] = None,
    timeout_seconds: int = _DEFAULT_TIMEOUT,
    max_bytes: int = _DEFAULT_MAX_BYTES,
    allowed_hosts: Optional[set[str]] = None,
) -> dict:
    url = (url or "").strip()
    if not url:
        return {"success": False, "error": "url is required"}
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return {"success": False, "error": "Only http/https URLs are supported", "url": url}

    method = (method or "GET").upper()
    if method not in ("GET", "HEAD"):
        return {"success": False, "error": f"Unsupported method: {method}", "url": url}

    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _MAX_TIMEOUT)
    max_bytes = _clamp_int(max_bytes, _DEFAULT_MAX_BYTES, 1, _MAX_MAX_BYTES)

    # Issue #218: one wall-clock budget for the entire redirect chain. The old
    # loop gave each hop a fresh full timeout, so five self-redirects could
    # occupy ~5x the advertised budget. Each hop below now gets only what is
    # left of this deadline; when it is exhausted we stop opening new hops.
    deadline = time.monotonic() + timeout_seconds

    def _timeout_result(final_url: str) -> dict:
        return {
            "success": False,
            "ok": False,
            "url": url,
            "final_url": final_url,
            "error": f"Fetch timed out after {timeout_seconds}s",
            "past_action_summary": f"Fetch failed for {url}",
        }

    allowed_hosts = allowed_hosts or set()
    policy_error = _validate_destination(url, allowed_hosts, timeout_seconds)
    if policy_error:
        return {
            "success": False,
            "ok": False,
            "url": url,
            "error": policy_error,
            "past_action_summary": f"Fetch blocked by destination policy for {url}",
        }

    req_headers = {"User-Agent": "Cognithor/1.0 (+fetch_url)"}
    if isinstance(headers, dict):
        for k, v in headers.items():
            if k is None or v is None:
                continue
            req_headers[str(k)] = str(v)

    # Resolve once per hop and connect to the validated address (issue #088).
    # Every redirect hop re-validates policy AND re-pins, so a rebinding
    # hostname cannot smuggle the connection onto an internal address.
    current_url = url
    final_url = url
    hops = 0
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return _timeout_result(current_url)
            parsed = urllib.parse.urlparse(current_url)
            hostname = parsed.hostname or ""
            hop_error = _validate_destination(current_url, allowed_hosts, remaining)
            if hop_error:
                return {
                    "success": False,
                    "ok": False,
                    "url": url,
                    "final_url": current_url,
                    "error": hop_error,
                    "past_action_summary": f"Fetch blocked by destination policy for {url}",
                }

            try:
                port = parsed.port or (443 if parsed.scheme == "https" else 80)
            except ValueError:
                return {
                    "success": False,
                    "ok": False,
                    "url": url,
                    "final_url": current_url,
                    "error": "Invalid URL port",
                    "past_action_summary": f"Fetch failed for {url}",
                }

            if _host_matches_allowlist(hostname, allowed_hosts):
                # Explicitly trusted host: still resolve for connection, but
                # skip the public-address requirement.
                try:
                    infos = _getaddrinfo_bounded(hostname, port, remaining)
                    pinned = [info[4][0] for info in (infos or []) if info[4]]
                except Exception:
                    pinned = []
                if not pinned:
                    return {
                        "success": False,
                        "ok": False,
                        "url": url,
                        "final_url": current_url,
                        "error": f"Could not resolve host: {hostname}",
                        "past_action_summary": f"Fetch failed for {url}",
                    }
            else:
                pinned, resolve_error = _resolve_public_ips(hostname, port, remaining)
                if resolve_error:
                    return {
                        "success": False,
                        "ok": False,
                        "url": url,
                        "final_url": current_url,
                        "error": resolve_error,
                        "past_action_summary": f"Fetch blocked by destination policy for {url}",
                    }

            # Re-check after DNS/policy work so a slow resolver cannot leave
            # a positive-but-expired socket timeout for the connection itself.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return _timeout_result(current_url)
            status, reason, resp, resp_headers = _single_pinned_request(
                parsed, pinned[0], method, req_headers, remaining
            )
            try:
                final_url = current_url
                location = resp_headers.get("Location", "")
                if (
                    status in _REDIRECT_STATUSES
                    and location
                    and method in ("GET", "HEAD")
                ):
                    hops += 1
                    if hops > _MAX_REDIRECTS:
                        return {
                            "success": False,
                            "ok": False,
                            "url": url,
                            "final_url": current_url,
                            "error": f"Too many redirects (>{_MAX_REDIRECTS})",
                            "past_action_summary": f"Fetch failed for {url}",
                        }
                    current_url = urllib.parse.urljoin(current_url, location)
                    # Issue #297: caller-supplied headers (including any
                    # Authorization/Cookie) must not be replayed to an
                    # unrelated public redirect target. Same-origin hops keep
                    # their headers; cross-origin hops are rebuilt with only
                    # the default User-Agent (mirrors the #171 policy in
                    # http_api/notify).
                    old_p = urllib.parse.urlsplit(final_url)
                    new_p = urllib.parse.urlsplit(current_url)
                    try:
                        old_origin = (
                            (old_p.scheme or "").lower(), (old_p.hostname or "").lower(),
                            old_p.port or (443 if old_p.scheme == "https" else 80),
                        )
                        new_origin = (
                            (new_p.scheme or "").lower(), (new_p.hostname or "").lower(),
                            new_p.port or (443 if new_p.scheme == "https" else 80),
                        )
                    except ValueError:
                        # Issue #560: malformed redirect port — treat as
                        # cross-origin so no caller headers are replayed.
                        old_origin, new_origin = None, None
                    if new_origin != old_origin:
                        req_headers = {"User-Agent": "Cognithor/1.0 (+fetch_url)"}
                    continue

                content_type = resp_headers.get("Content-Type", "")
                body_bytes = b""
                truncated = False
                if method != "HEAD":
                    # Issue #472: chunk the final body read against the shared
                    # redirect-chain deadline so a trickling 200 cannot hang
                    # the turn past the advertised timeout.
                    try:
                        body_bytes = _read_bounded(resp, max_bytes, deadline)
                    except TimeoutError:
                        return _timeout_result(current_url)
                    if len(body_bytes) > max_bytes:
                        truncated = True
                        body_bytes = body_bytes[:max_bytes]
                body_text = _decode_body(body_bytes, content_type) if body_bytes else ""
                if len(body_text) > _BODY_PREVIEW_CHARS:
                    body_text = body_text[:_BODY_PREVIEW_CHARS] + f"\n... ({len(body_text) - _BODY_PREVIEW_CHARS} more chars truncated)"
                    truncated = True

                if 200 <= int(status) < 300:
                    result = {
                        "success": True,
                        "ok": True,
                        "status": int(status),
                        "url": url,
                        "final_url": final_url,
                        "content_type": content_type,
                        "body": body_text,
                        "body_bytes_read": len(body_bytes),
                        "truncated": truncated,
                    }
                    result["past_action_summary"] = mark_truncated(f"Fetched {url} -> {status}", truncated)
                    return result
                return {
                    "success": True,
                    "ok": False,
                    "status": int(status),
                    "url": url,
                    "final_url": final_url,
                    "content_type": content_type,
                    "body": body_text,
                    "body_bytes_read": len(body_bytes),
                    "truncated": truncated,
                    "error": f"HTTP {status}: {reason}",
                    "past_action_summary": f"Fetched {url} -> HTTP {status}",
                }
            finally:
                try:
                    resp.close()
                except Exception:
                    pass
    except Exception as e:
        return {
            "success": False,
            "ok": False,
            "url": url,
            "final_url": final_url,
            "error": str(e),
            "past_action_summary": f"Fetch failed for {url}",
        }


def generate_fetch_url_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    """Render the tab via the shared interface helper (issue #071).

    Only fetch-specific request/result detail lives here; header, open status,
    error and empty-state scaffolding come from ``apps._lib.interface``.
    """
    from apps._lib.interface import build_interface, tab_result

    if result is None:
        result = tab_result(params)

    url = params.get("url") or (result or {}).get("url") or ""
    method = params.get("method") or "GET"

    request_lines = []
    if url:
        request_lines.append(f"  URL: {url}")
    request_lines.append(f"  Method: {method}")

    def success_lines(res: dict):
        out = [f"  HTTP: {res.get('status')} (ok={res.get('ok')})"]
        if res.get("final_url") and res.get("final_url") != url:
            out.append(f"  Final URL: {res.get('final_url')}")
        if res.get("content_type"):
            out.append(f"  Content-Type: {res.get('content_type')}")
        out.append(
            f"  Body bytes: {res.get('body_bytes_read', 0)}"
            + (" (truncated)" if res.get("truncated") else "")
        )
        if res.get("error"):
            out.append(f"  Note: {res.get('error')}")
        body = res.get("body") or ""
        if body:
            out.append("")
            preview = body if len(body) <= 1200 else body[:1200] + "\n... (preview truncated)"
            for line in preview.splitlines()[:40]:
                out.append(f"  {line}")
            if len(preview.splitlines()) > 40:
                out.append("  ... (more lines omitted)")
        elif method != "HEAD":
            out.append("  Body: (empty)")
        return out

    return build_interface(
        "fetch_url",
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"url": "https://..."}.',
    )


class FetchUrlHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_fetch_url_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        headers = params.get("headers") if isinstance(params.get("headers"), dict) else {}
        app_config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        allowed_hosts = _normalize_allowed_hosts(app_config.get("allowed_hosts"))
        result = execute_fetch_url(
            params.get("url", ""),
            method=params.get("method", "GET"),
            headers=headers,
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            max_bytes=params.get("max_bytes", _DEFAULT_MAX_BYTES),
            allowed_hosts=allowed_hosts,
        )
        def _persisted_state(res: dict) -> dict:
            stored = {k: v for k, v in res.items() if not k.startswith("_")}
            # Issue #056: keep the full bounded preview in the immediate
            # execute return (current-turn observation), but persist only a
            # short excerpt in tab params — those are re-rendered on EVERY
            # turn, so carrying a multi-KB body is avoidable per-turn bloat.
            body = stored.get("body")
            if isinstance(body, str):
                stored["body_chars"] = len(body)
                stored["body_persist_truncated"] = len(body) > _PERSIST_BODY_CHARS
                if stored["body_persist_truncated"]:
                    stored["body"], _, _ = truncate_text(
                        body,
                        max_chars=_PERSIST_BODY_CHARS,
                        marker="\n... [persisted preview truncated]",
                    )
            return stored

        # Issue #061: persist the tab state on EVERY outcome, not just
        # success-shaped ones. Blocked-destination / DNS / transport errors,
        # invalid URLs and unsupported methods all return success=False;
        # previously no _update_tabs was emitted for them, so an open labeled
        # tab kept its stale (or "Not executed yet") params.result and hid the
        # real failure from the context that is rebuilt every turn. The shared
        # interface already renders an "Error: ..." line from a stored failed
        # result, so persisting it makes the failure immediately observable in
        # the simulator. The immediate execute return is unchanged.
        return _attach_tab_update(
            result,
            params,
            "fetch_url",
            state=_persisted_state(result),
        )

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or f"Fetched {params.get('url', '')}"
        return f"Fetch failed: {result.get('error', 'unknown error')}"
