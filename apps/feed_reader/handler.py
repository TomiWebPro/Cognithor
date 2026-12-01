from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Optional

from apps._lib.interface import app_header, join_lines, status_open, tab_result
from apps._lib.output import truncate_text
from apps._lib.net_guard import is_blocked_ip as _is_blocked_ip
from core.app.app_manager import AppHandler
from apps._lib.output import mark_truncated


def _read_bounded(resp, max_bytes: int, deadline) -> bytes:
    """Read at most ``max_bytes + 1`` with wall-clock deadline checks (#471/#472).

    Same rationale as the ``http_api`` copy: the socket timeout is idle-only,
    so chunk the read and check the shared per-call ``deadline`` after each
    chunk. Raises ``TimeoutError`` on exhaustion.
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

_DEFAULT_TIMEOUT = 10
_MAX_TIMEOUT = 30
_DEFAULT_MAX_BYTES = 65536
_MAX_MAX_BYTES = 262144
_MAX_REDIRECTS = 5
_DEFAULT_MAX_ITEMS = 10
_MAX_MAX_ITEMS = 20
_SUMMARY_CHARS = 240
_TITLE_CHARS = 200
_LINK_CHARS = 500
_PUBLISHED_CHARS = 120
_INTERFACE_LINES = 50
# Issue #210: cap the characters materialized while walking a feed's XML. The
# wire cap bounds the download, not the strings itertext() builds afterwards.
_MAX_EXPANDED_CHARS = 65536
_XML_DECL_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


def _has_xml_declarations(xml_text: str) -> bool:
    """True for DOCTYPE/ENTITY declarations, which ElementTree still expands."""
    return bool(_XML_DECL_RE.search(xml_text or ""))


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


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
    # canonical helper so this app cannot drift from fetch_url/http_api.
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
                 max_bytes: int = _MAX_MAX_BYTES, deadline: Optional[float] = None):
        self.allowed_hosts = allowed_hosts or set()
        # Issue #208: bound the chain and share one per-call deadline across
        # every hop instead of giving each hop a fresh full timeout.
        self.max_bytes = max_bytes
        self.deadline = deadline
        self.max_redirections = _MAX_REDIRECTS

    def http_error_302(self, req, fp, code, msg, headers):
        # Issue #208: the stdlib drains every 3xx body with a bare fp.read()
        # before following Location, defeating the advertised byte cap. Drain
        # at most the cap, close, then let the stdlib do its URL/loop checks and
        # call redirect_request() for destination validation.
        # Issue #471: respect the per-call deadline while draining so a
        # trickling 3xx body surfaces as a bounded error instead of hanging.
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
        err = _validate_destination(newurl, self.allowed_hosts)
        if err:
            raise urllib.error.URLError(err)
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is None:
            return None
        # Issue #297: urllib copies caller-supplied headers into the redirected
        # Request, so an Authorization/Cookie supplied for the trusted first
        # hop would be replayed to an unrelated public redirect target.
        # Mirror the #171 policy in http_api/notify: drop credentials whenever
        # the hop leaves the previous hop's origin.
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


def _localname(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _text_of(node: Optional[ET.Element], budget: Optional[dict] = None) -> str:
    """Collect a node's text, never materializing more than the shared budget.

    ``budget`` is threaded through every node walked for one parse so the sum
    of all extracted text stays bounded even for entity-free giant feeds.
    """
    if node is None:
        return ""
    parts: list[str] = []
    used = (budget or {}).get("used", 0)
    for chunk in node.itertext():
        if not chunk:
            continue
        remaining = _MAX_EXPANDED_CHARS - used
        if remaining <= 0:
            if budget is not None:
                budget["truncated"] = True
            break
        if len(chunk) > remaining:
            parts.append(chunk[:remaining])
            used = _MAX_EXPANDED_CHARS
            if budget is not None:
                budget["used"] = used
                budget["truncated"] = True
            break
        parts.append(chunk)
        used += len(chunk)
    if budget is not None:
        budget["used"] = used
    return "".join(parts).strip()


def _child_text(parent: Optional[ET.Element], names: set[str],
                budget: Optional[dict] = None) -> str:
    if parent is None:
        return ""
    for child in list(parent):
        if _localname(child.tag) in names:
            text = _text_of(child, budget)
            if text:
                return text
    return ""


def _item_link(item: ET.Element, budget: Optional[dict] = None) -> str:
    for child in list(item):
        if _localname(child.tag) != "link":
            continue
        href = child.get("href")
        if href:
            return href.strip()
        rel = (child.get("rel") or "alternate").lower()
        text = _text_of(child, budget)
        if rel in ("alternate", "") and (text or href):
            return (text or href or "").strip()
    return ""


def _truncate(text: str, limit: int) -> tuple[str, bool]:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text, False
    return text[: limit - 1] + "…", True


def _bound_field(text: str, limit: int) -> tuple[str, bool]:
    """Clamp a network-controlled field to one interface line (issue #235).

    Short values are returned unchanged so ordinary feeds render exactly as
    before; only oversized values go through _truncate()'s … marker.
    """
    text = text or ""
    if len(text) <= limit:
        return text, False
    return _truncate(text, limit)


def parse_feed(xml_text: str, max_items: int) -> dict:
    # Issue #210: reject declarations before ET.fromstring can expand them.
    if _has_xml_declarations(xml_text):
        return {"feed_title": "", "items": [], "item_count": 0, "truncated": True,
                "error": "XML DOCTYPE/ENTITY declarations are not allowed"}
    budget: dict = {"used": 0, "truncated": False}
    root = ET.fromstring(xml_text)
    root_name = _localname(root.tag)
    if root_name == "rss" or root_name == "rdf":
        channel = None
        for child in list(root):
            if _localname(child.tag) == "channel":
                channel = child
                break
        container = channel if channel is not None else root
        raw_title = _child_text(container, {"title"}, budget)
        item_nodes = [c for c in list(container) if _localname(c.tag) == "item"]
    elif root_name == "feed":
        raw_title = _child_text(root, {"title"}, budget)
        item_nodes = [c for c in list(root) if _localname(c.tag) == "entry"]
    else:
        return {"feed_title": "", "items": [], "item_count": 0, "truncated": True,
                "error": f"Unrecognized feed root: {root_name}"}

    title, title_trunc = _bound_field(raw_title, _TITLE_CHARS)
    items = []
    truncated = len(item_nodes) > max_items or title_trunc or budget["truncated"]
    for node in item_nodes[:max_items]:
        raw_title, t_trunc = _truncate(
            _child_text(node, {"title"}, budget), 200)
        raw_summary, s_trunc = _truncate(
            _child_text(node, {"description", "summary", "content"}, budget),
            _SUMMARY_CHARS,
        )
        published, p_trunc = _bound_field(
            _child_text(node, {"pubDate", "published", "updated", "date"}, budget),
            _PUBLISHED_CHARS,
        )
        link, l_trunc = _bound_field(_item_link(node, budget), _LINK_CHARS)
        items.append({
            "title": raw_title,
            "link": link,
            "published": published,
            "summary": raw_summary,
        })
        truncated = truncated or t_trunc or s_trunc or p_trunc or l_trunc or budget["truncated"]

    return {
        "feed_title": title,
        "items": items,
        "item_count": len(items),
        "truncated": truncated,
    }


def execute_feed_reader(
    url: str,
    max_items: int = _DEFAULT_MAX_ITEMS,
    timeout_seconds: int = _DEFAULT_TIMEOUT,
    max_bytes: int = _DEFAULT_MAX_BYTES,
    headers: Optional[dict] = None,
    allowed_hosts: Optional[set[str]] = None,
) -> dict:
    url = (url or "").strip()
    if not url:
        return {"success": False, "error": "url is required"}
    if urllib.parse.urlparse(url).scheme not in ("http", "https"):
        return {"success": False, "error": "Only http/https URLs are supported", "url": url}

    max_items = _clamp_int(max_items, _DEFAULT_MAX_ITEMS, 1, _MAX_MAX_ITEMS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _MAX_TIMEOUT)
    max_bytes = _clamp_int(max_bytes, _DEFAULT_MAX_BYTES, 1, _MAX_MAX_BYTES)
    allowed_hosts = allowed_hosts or set()

    policy_error = _validate_destination(url, allowed_hosts, timeout_seconds)
    if policy_error:
        return {
            "success": False, "ok": False, "url": url, "error": policy_error,
            "past_action_summary": f"Feed fetch blocked by destination policy for {url}",
        }

    req_headers = {"User-Agent": "Cognithor/1.0 (+feed_reader)", "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"}
    if isinstance(headers, dict):
        for k, v in headers.items():
            if k is not None and v is not None:
                req_headers[str(k)] = str(v)
    req = urllib.request.Request(url, headers=req_headers, method="GET")
    call_deadline = time.monotonic() + timeout_seconds
    opener = _build_pinned_opener(
        lambda u: _pinned_ip_for(u, allowed_hosts, timeout_seconds),
        _SafeRedirectHandler(
            allowed_hosts, max_bytes=max_bytes,
            deadline=call_deadline,
        ),
    )
    try:
        with opener.open(req, timeout=timeout_seconds) as resp:
            final_url = resp.geturl()
            final_error = _validate_destination(final_url, allowed_hosts, timeout_seconds)
            if final_error:
                return {
                    "success": False, "ok": False, "url": url, "final_url": final_url,
                    "error": final_error,
                    "past_action_summary": f"Feed fetch blocked by destination policy for {url}",
                }
            # Issue #472: chunk the final body read against the per-call
            # deadline so a trickling 200 cannot hang the turn.
            try:
                raw = _read_bounded(resp, max_bytes, call_deadline)
            except TimeoutError:
                return {
                    "success": False, "ok": False, "url": url, "final_url": final_url,
                    "error": f"Response read timed out after {timeout_seconds}s",
                    "past_action_summary": f"Feed fetch timed out reading response for {url}",
                }
            read_truncated = len(raw) > max_bytes
            body = _decode_body(raw[:max_bytes], resp.headers.get("Content-Type", ""))
        if _has_xml_declarations(body):
            return {
                "success": False, "ok": False, "url": url, "final_url": final_url,
                "error": "XML DOCTYPE/ENTITY declarations are not allowed",
                "past_action_summary": f"Feed rejected for {url}: XML declarations not allowed",
            }
        parsed = parse_feed(body, max_items)
        if parsed.get("error") and not parsed.get("items"):
            return {
                "success": False, "url": url, "final_url": final_url,
                "error": parsed["error"],
                "past_action_summary": f"Feed parse failed for {url}",
            }
        result = {
            "success": True, "ok": True, "url": url, "final_url": final_url,
            "feed_title": parsed["feed_title"], "items": parsed["items"],
            "item_count": parsed["item_count"],
            "truncated": bool(parsed["truncated"] or read_truncated),
        }
        result["past_action_summary"] = mark_truncated(
            f"Read feed {url} -> {parsed['item_count']} items",
            result["truncated"]
        )
        return result
    except urllib.error.HTTPError as e:
        return {
            "success": False, "url": url, "status": int(getattr(e, "code", 0) or 0),
            "error": f"HTTP {getattr(e, 'code', '?')}: {getattr(e, 'reason', 'error')}",
            "past_action_summary": f"Feed fetch failed for {url} -> HTTP {getattr(e, 'code', '?')}",
        }
    except Exception as e:
        return {
            "success": False, "url": url, "error": str(e),
            "past_action_summary": f"Feed fetch failed for {url}",
        }


def _cap_lines(lines: list[str], limit: int = _INTERFACE_LINES) -> list[str]:
    if len(lines) <= limit:
        return lines
    return lines[: limit - 1] + [f"  ... ({len(lines) - limit + 1} more lines omitted)"]


def generate_feed_reader_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    header = app_header("feed_reader", tab_label)
    if result is None:
        result = tab_result(params)

    request = []
    url = params.get("url") or (result or {}).get("url") or ""
    if url:
        # Issue #416: the request echo re-renders every turn — bound what is
        # rendered, not what is executed.
        shown_url, _, _ = truncate_text(url, max_chars=200)
        request.append(f"  Feed: {shown_url}")
    request.append(f"  Max items: {params.get('max_items', _DEFAULT_MAX_ITEMS)}")

    if result and result.get("success"):
        lines = [header, status_open(), ""]
        lines.extend(request)
        if result.get("feed_title"):
            lines.append(f"  Title: {result['feed_title']}")
        lines.append(f"  Items: {result.get('item_count', 0)}"
                     + (" (truncated)" if result.get("truncated") else ""))
        lines.append("")
        items = result.get("items", [])
        for i, item in enumerate(items[:3], 1):
            lines.append(f"  {i}. {item.get('title') or '(no title)'}")
            if item.get("link"):
                lines.append(f"     {item['link']}")
        if len(items) > 3:
            lines.append(f"  {len(items) - 3} more items in execute result; re-run with a new url to refresh")
        return join_lines(_cap_lines(lines))

    lines = [header, status_open(), ""]
    lines.extend(request)
    if result:
        lines.append(f"  Error: {result.get('error', 'Unknown error')}")
    else:
        lines.append('  Not executed yet. Run execute with {"url": "https://.../rss"}.')
    return join_lines(lines)


class FeedReaderHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_feed_reader_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        app_config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        headers = params.get("headers") if isinstance(params.get("headers"), dict) else {}
        allowed_hosts = _normalize_allowed_hosts(app_config.get("allowed_hosts"))
        result = execute_feed_reader(
            params.get("url", ""),
            max_items=params.get("max_items", _DEFAULT_MAX_ITEMS),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            max_bytes=params.get("max_bytes", _DEFAULT_MAX_BYTES),
            headers=headers,
            allowed_hosts=allowed_hosts,
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        # Issue #557: persist every labeled outcome so a failed execute
        # replaces stale success rows instead of leaving them replaying.
        if tab_label:
            if result.get("success"):
                stored = {k: v for k, v in result.items() if not k.startswith("_")}
            else:
                stored = {
                    "success": False,
                    "url": result.get("url", ""),
                    "final_url": result.get("final_url", ""),
                    "error": result.get("error", "unknown error"),
                    "past_action_summary": result.get("past_action_summary", ""),
                }
            result["_update_tabs"] = [
                {"app_id": "feed_reader", "tab_label": tab_label,
                 "params": {"result": stored}}
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or f"Read feed {params.get('url', '')}"
        return f"Feed reader failed: {result.get('error', 'unknown error')}"
