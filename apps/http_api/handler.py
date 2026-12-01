from __future__ import annotations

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
from typing import Optional

from apps._lib.interface import app_header, join_lines, status_open, tab_result
from apps._lib.output import truncate_text
from core.app.app_manager import AppHandler
from apps._lib.net_guard import is_blocked_ip as _is_blocked_ip

_DEFAULT_TIMEOUT = 10
_MAX_TIMEOUT = 30
_DEFAULT_MAX_BYTES = 65536
_MAX_MAX_BYTES = 262144
_MAX_REDIRECTS = 5
_BODY_PREVIEW_CHARS = 4000
_INTERFACE_LINES = 50
_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _read_bounded(resp, max_bytes: int, deadline) -> bytes:
    """Read at most ``max_bytes + 1`` with wall-clock deadline checks (#471/#472).

    The socket timeout is an *idle* timeout that resets on every byte, so a
    server that trickles one byte at a time keeps ``read(n)`` alive forever.
    Reading in small chunks and checking the shared per-call ``deadline``
    after each chunk bounds total time as well as total bytes. Raises
    ``TimeoutError`` when the budget is exhausted so the caller can return
    its bounded failure shape instead of hanging the turn.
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


def _effective_origin(url: str) -> tuple[str, str, int]:
    """Return the (scheme, host, effective port) triple of a URL.

    Issue #184: hostname-only comparison lets a model keep the configured
    host while downgrading https→http or switching to an attacker port, which
    leaks the configured bearer token. Defaults are filled in so a URL that
    omits the port still matches the configured origin.
    """
    try:
        parsed = urllib.parse.urlparse((url or "").strip())
        scheme = (parsed.scheme or "").lower()
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except (ValueError, AttributeError):
        return "", "", 0
    if port is None:
        port = 443 if scheme == "https" else 80
    return scheme, host, port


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

    App-local copy of the network policy pending the shared apps/_lib/net.py
    helper (issue #098) — kept byte-identical to fetch_url's canonical version
    so the three net apps cannot silently drift. Returns (addresses, None) on
    success or ([], error) when any resolved address is non-public/unparseable
    or resolution fails.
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
    # Issue #560: ParseResult.port raises ValueError on malformed ports.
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
    try:
        ip = ipaddress.ip_address(host_for_ip)
        if _is_blocked_ip(ip):
            return f"Blocked destination host/IP (not public): {hostname}"
        return None
    except ValueError:
        pass

    # DNS resolution: all resolved addresses must be public. Delegated to the
    # canonical helper so this app cannot drift from fetch_url/feed_reader.
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    _, error = _resolve_public_ips(hostname, port, timeout_seconds)
    return error


# Issue #174: `_validate_destination` resolves the hostname to check that it is
# public, but urllib then resolves it AGAIN when it opens the socket — the
# check/connect skew is a DNS-rebinding TOCTOU. Pin the connection to the
# address validated here while keeping the original Host/SNI, so the address
# that was checked is the address that is actually connected to. These are
# app-local copies of fetch_url's pattern pending the shared apps/_lib/net.py
# helper (builders may not edit apps/_lib/).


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


def _pinned_ip_for(url: str, allowed_hosts: set[str], timeout_seconds: Optional[float] = None) -> tuple[Optional[str], str | None]:
    """Resolve once (honouring the allowlist) and return (ip, error)."""
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        return None, "Invalid URL"
    hostname = parsed.hostname or ""
    if not hostname:
        return None, "URL must include a host"
    # Issue #560: malformed ports raise ValueError outside the error path.
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        return None, "Invalid URL port"
    if _host_matches_allowlist(hostname, allowed_hosts):
        infos = _getaddrinfo_bounded(hostname, port, timeout_seconds)
        ips = [info[4][0] for info in (infos or []) if info[4]]
        if not ips:
            return None, f"Could not resolve host: {hostname}"
        return ips[0], None
    ips, err = _resolve_public_ips(hostname, port, timeout_seconds)
    if err:
        return None, err
    return ips[0], None


def _build_pinned_opener(resolve, *extra):
    return urllib.request.build_opener(
        _PinnedHTTPHandler(resolve), _PinnedHTTPSHandler(resolve), *extra
    )


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_hosts: Optional[set[str]] = None,
                 trusted_origin=None, secret_headers=None,
                 max_bytes: int = _MAX_MAX_BYTES, deadline: Optional[float] = None):
        self.allowed_hosts = allowed_hosts or set()
        self.trusted_origin = trusted_origin
        self.secret_headers = {str(h).lower() for h in (secret_headers or set())}
        # Issue #208: bound the redirect chain and share one per-call deadline
        # across every hop instead of giving each hop a fresh full timeout.
        self.max_bytes = max_bytes
        self.deadline = deadline
        self.max_redirections = _MAX_REDIRECTS

    def http_error_302(self, req, fp, code, msg, headers):
        # Issue #208: urllib's default handler does a bare fp.read() on every
        # 3xx response before following Location, so a multi-megabyte (or
        # endless) intermediate body defeats the advertised byte cap. Drain at
        # most the cap, close the body, then hand back to the stdlib for its
        # URL/loop checks and redirect_request() destination validation.
        # Issue #471: the drain itself must respect the per-call deadline — a
        # server that trickles one byte at a time would otherwise keep the
        # idle-timeout read alive forever. A deadline expiry surfaces as a
        # URLError so the execute path returns its bounded failure shape.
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

    # stdlib aliases these names to the base class function at definition time,
    # so rebind them to our bounded override explicitly.
    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        newurl = urllib.parse.urljoin(req.full_url, newurl)
        err = _validate_destination(newurl, self.allowed_hosts)
        if err:
            raise urllib.error.URLError(err)
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is None:
            return None
        # Issue #171: urllib copies every request header except
        # content-length/content-type into the redirected Request, so a
        # configured bearer token / API key would ride along to an unrelated
        # public host. Drop credentials whenever the hop leaves the configured
        # trust zone (or, with no configured zone, the initial request origin).
        zone = self.trusted_origin or _effective_origin(req.full_url)
        if _effective_origin(newurl) != zone:
            drop = {"authorization", "proxy-authorization", "cookie"} | self.secret_headers
            redirected.headers = {
                k: v for k, v in redirected.headers.items()
                if k.lower() not in drop
            }
        return redirected


def _parse_config_headers(value) -> dict:
    if isinstance(value, dict):
        return {str(k): str(v) for k, v in value.items() if k is not None and v is not None}
    if isinstance(value, str) and value.strip():
        try:
            obj = json.loads(value)
            if isinstance(obj, dict):
                return {str(k): str(v) for k, v in obj.items() if k is not None and v is not None}
        except Exception:
            pass
    return {}


def _build_url(base_url: str, path: str, query) -> str:
    base = (base_url or "").strip()
    path = (path or "").strip()
    url = base.rstrip("/") + "/" + path.lstrip("/") if path else base
    if isinstance(query, dict) and query:
        pairs = [
            (str(k), v if isinstance(v, (list, tuple)) else str(v))
            for k, v in query.items() if k is not None
        ]
        qs = urllib.parse.urlencode(pairs, doseq=True)
        url = url + ("&" if "?" in url else "?") + qs
    return url


def _prepare_body(body, headers: dict):
    if body is None or body == "":
        return None, headers
    if isinstance(body, (dict, list)):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        if not any(k.lower() == "content-type" for k in headers):
            headers = dict(headers)
            headers["Content-Type"] = "application/json"
        return data, headers
    return str(body).encode("utf-8"), headers


def execute_http_api(
    base_url: str,
    method: str = "GET",
    path: str = "",
    query=None,
    headers=None,
    body="",
    timeout_seconds: int = _DEFAULT_TIMEOUT,
    max_bytes: int = _DEFAULT_MAX_BYTES,
    allowed_hosts: Optional[set[str]] = None,
    trusted_origin=None,
    secret_headers=None,
) -> dict:
    base_url = (base_url or "").strip()
    if not base_url:
        return {"success": False, "error": "base_url is required (configure it for this agent or pass it per call)"}

    method = (method or "GET").upper()
    if method not in _METHODS:
        return {"success": False, "error": f"Unsupported method: {method}"}

    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _MAX_TIMEOUT)
    max_bytes = _clamp_int(max_bytes, _DEFAULT_MAX_BYTES, 1, _MAX_MAX_BYTES)
    allowed_hosts = allowed_hosts or set()

    url = _build_url(base_url, path, query)
    if urllib.parse.urlparse(url).scheme not in ("http", "https"):
        return {"success": False, "error": "Only http/https URLs are supported", "url": url}

    policy_error = _validate_destination(url, allowed_hosts, timeout_seconds)
    if policy_error:
        return {
            "success": False, "ok": False, "method": method, "url": url,
            "error": policy_error,
            "past_action_summary": f"HTTP API blocked by destination policy for {url}",
        }

    req_headers = {"User-Agent": "Cognithor/1.0 (+http_api)", "Accept": "*/*"}
    if isinstance(headers, dict):
        for k, v in headers.items():
            if k is not None and v is not None:
                req_headers[str(k)] = str(v)
    data, req_headers = _prepare_body(body, req_headers)

    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    call_deadline = time.monotonic() + timeout_seconds
    opener = _build_pinned_opener(
        lambda u: _pinned_ip_for(u, allowed_hosts, timeout_seconds),
        _SafeRedirectHandler(
            allowed_hosts, trusted_origin=trusted_origin,
            secret_headers=secret_headers, max_bytes=max_bytes,
            deadline=call_deadline,
        ),
    )
    try:
        with opener.open(req, timeout=timeout_seconds) as resp:
            status = int(getattr(resp, "status", None) or resp.getcode())
            final_url = resp.geturl()
            final_error = _validate_destination(final_url, allowed_hosts, timeout_seconds)
            if final_error:
                return {
                    "success": False, "ok": False, "method": method,
                    "url": url, "final_url": final_url, "error": final_error,
                    "past_action_summary": f"HTTP API blocked by destination policy for {url}",
                }
            content_type = resp.headers.get("Content-Type", "")
            # Issue #472: the final body read must respect the per-call
            # deadline, not just the idle socket timeout — a trickling 200
            # would otherwise hang the turn indefinitely.
            try:
                raw = _read_bounded(resp, max_bytes, call_deadline)
            except TimeoutError:
                return {
                    "success": False, "ok": False, "method": method,
                    "url": url, "final_url": final_url,
                    "error": f"Response read timed out after {timeout_seconds}s",
                    "past_action_summary": f"HTTP API {method} {url} timed out reading response",
                }
            truncated = len(raw) > max_bytes
            body_bytes = raw[:max_bytes]
            text = _decode_body(body_bytes, content_type)
            if "json" in content_type.lower() and text:
                try:
                    text = json.dumps(json.loads(text), ensure_ascii=False, indent=2)
                except Exception:
                    pass
            if len(text) > _BODY_PREVIEW_CHARS:
                text = text[:_BODY_PREVIEW_CHARS] + "\n... (body truncated)"
                truncated = True
            ok = 200 <= status < 300
            result = {
                "success": True, "ok": ok, "status": status, "method": method,
                "url": url, "final_url": final_url, "content_type": content_type,
                "body": text, "body_bytes_read": len(body_bytes), "truncated": truncated,
            }
            result["past_action_summary"] = f"HTTP API {method} {url} -> {status}"
            return result
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read(max_bytes) or b""
        except Exception:
            err_body = b""
        text = _decode_body(err_body, e.headers.get("Content-Type", "") if e.headers else "")
        if len(text) > _BODY_PREVIEW_CHARS:
            text = text[:_BODY_PREVIEW_CHARS] + "\n... (truncated)"
        return {
            "success": True, "ok": False, "status": int(getattr(e, "code", 0) or 0),
            "method": method, "url": url, "final_url": getattr(e, "url", url),
            "content_type": e.headers.get("Content-Type", "") if e.headers else "",
            "body": text, "body_bytes_read": len(err_body),
            "error": f"HTTP {getattr(e, 'code', '?')}: {getattr(e, 'reason', 'error')}",
            "past_action_summary": f"HTTP API {method} {url} -> HTTP {getattr(e, 'code', '?')}",
        }
    except Exception as e:
        return {
            "success": False, "ok": False, "method": method, "url": url,
            "error": str(e),
            "past_action_summary": f"HTTP API {method} {url} failed",
        }


def _cap_lines(lines: list[str], limit: int = _INTERFACE_LINES) -> list[str]:
    if len(lines) <= limit:
        return lines
    return lines[: limit - 1] + [f"  ... ({len(lines) - limit + 1} more lines omitted)"]


def generate_http_api_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    header = app_header("http_api", tab_label)
    if result is None:
        result = tab_result(params)

    request = []
    method = (result or {}).get("method") or params.get("method") or "GET"
    url = (result or {}).get("url") or params.get("url") or ""
    if not url:
        base = params.get("base_url", "")
        url = _build_url(base, params.get("path", ""), params.get("query")) if base else ""
    # Issue #416: the request echo is re-rendered every turn, so bound what
    # is *rendered* (execution still uses the full URL).
    shown_url, _, _ = truncate_text(url, max_chars=200)
    request.append(f"  {method} {shown_url}" if url else f"  {method} (no request yet)")

    lines = [header, status_open(), ""]
    lines.extend(request)
    if result and result.get("success"):
        lines.append(f"  HTTP: {result.get('status')} (ok={result.get('ok')})")
        if result.get("final_url") and result.get("final_url") != url:
            shown_final, _, _ = truncate_text(result["final_url"], max_chars=200)
            lines.append(f"  Final URL: {shown_final}")
        if result.get("content_type"):
            lines.append(f"  Content-Type: {result['content_type']}")
        lines.append(f"  Body bytes: {result.get('body_bytes_read', 0)}"
                     + (" (truncated)" if result.get("truncated") else ""))
        if result.get("error"):
            lines.append(f"  Note: {result['error']}")
        body = result.get("body") or ""
        if body:
            lines.append("")
            preview = body[:1200]
            if len(body) > 1200:
                preview = preview + "\n  ... (body truncated)"
            for line in preview.splitlines()[:8]:
                lines.append(f"  {line}")
            if len(body.splitlines()) > 8:
                lines.append(f"  ... ({len(body.splitlines()) - 8} more lines in execute result)")
        return join_lines(_cap_lines(lines))

    if result:
        lines.append(f"  Error: {result.get('error', 'Unknown error')}")
    else:
        lines.append('  Not executed yet. Configure base_url, then run execute with {"path": "..."}.')
    return join_lines(lines)


class HttpApiHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_http_api_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        app_config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}

        base_url = params.get("base_url") or app_config.get("base_url") or ""
        # Issue #135: configured `headers` typically carry a bearer token or
        # API key; never let a model-chosen per-call base_url smuggle them to
        # another host. Issue #184: hostname-only matching was bypassable by
        # downgrading https→http or changing the port while keeping the host,
        # so pin the full (scheme, host, effective port) origin. Operator-listed
        # `trusted_hosts` are the only host exception, and even they must keep
        # the configured scheme and port. Otherwise the call goes out with
        # model-supplied headers only — no configured secret is attached.
        configured_scheme, configured_host, configured_port = _effective_origin(app_config.get("base_url") or "")
        scheme, effective_host, port = _effective_origin(base_url)
        url_for_policy = _build_url(base_url, params.get("path", ""), params.get("query"))

        # A https→http downgrade sends credentials in cleartext and is never
        # safe, not even for an explicitly trusted host.
        if configured_scheme == "https" and scheme == "http":
            return {
                "success": False, "ok": False, "method": (params.get("method") or "GET").upper(),
                "url": url_for_policy,
                "error": (
                    "Blocked by credential policy: configured origin is https but the "
                    "request uses http; refusing to send configured headers over cleartext."
                ),
                "past_action_summary": f"HTTP API blocked by credential policy (https→http downgrade) for {url_for_policy}",
            }

        trusted_hosts = _normalize_allowed_hosts(app_config.get("trusted_hosts"))
        # Issue #337: `trusted_hosts` is documented as extra *hosts* that may
        # receive the configured secret headers, so it resolves with an exact
        # match only. The suffix predicate stays for `allowed_hosts` (network
        # policy where subdomain matching is intended); reusing it here would
        # attach the bearer secret to any model-chosen sibling subdomain.
        same_trust_zone = bool(configured_host) and (
            scheme == configured_scheme
            and port == configured_port
            and (
                effective_host == configured_host
                or effective_host in trusted_hosts
            )
        )
        config_headers = _parse_config_headers(app_config.get("headers")) if same_trust_zone else {}
        call_headers = params.get("headers") if isinstance(params.get("headers"), dict) else {}
        headers = dict(config_headers)
        headers.update({str(k): str(v) for k, v in call_headers.items() if k is not None and v is not None})
        query = params.get("query") if isinstance(params.get("query"), dict) else {}
        allowed_hosts = _normalize_allowed_hosts(app_config.get("allowed_hosts"))

        result = execute_http_api(
            base_url,
            method=params.get("method", "GET"),
            path=params.get("path", ""),
            query=query,
            headers=headers,
            body=params.get("body", ""),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            max_bytes=params.get("max_bytes", _DEFAULT_MAX_BYTES),
            allowed_hosts=allowed_hosts,
            # Issue #171: configured secrets are only attached inside the
            # configured trust zone; strip them on any hop that leaves it.
            trusted_origin=(
                (configured_scheme, configured_host, configured_port)
                if config_headers else None
            ),
            secret_headers=set(config_headers) if config_headers else None,
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        # Issue #557: persist every labeled outcome, not just successes — a
        # failed execute must replace the stale success world, not leave the
        # tab replaying old rows. Failures store a compact snapshot (no body).
        if tab_label:
            if result.get("success"):
                stored = {k: v for k, v in result.items() if not k.startswith("_")}
                stored["agent_id"] = agent_id
            else:
                stored = {
                    "success": False,
                    "method": result.get("method", params.get("method", "GET")),
                    "url": result.get("url", ""),
                    "final_url": result.get("final_url", ""),
                    "error": result.get("error", "unknown error"),
                    "agent_id": agent_id,
                    "past_action_summary": result.get("past_action_summary", ""),
                }
            result["_update_tabs"] = [
                {"app_id": "http_api", "tab_label": tab_label,
                 "params": {"result": stored}}
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or f"HTTP API call for {params.get('path', '')}"
        return f"HTTP API failed: {result.get('error', 'unknown error')}"
