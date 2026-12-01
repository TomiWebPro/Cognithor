from __future__ import annotations

import html
import http.client
import ipaddress
import re
import socket
import ssl
import threading
import time
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Optional

from core.app.app_manager import AppHandler
from apps._lib.net_guard import is_blocked_ip as _is_blocked_ip
from apps._lib.interface import tab_result

_DEFAULT_MAX_RESULTS = 5
_MAX_MAX_RESULTS = 10
_DEFAULT_TIMEOUT = 10
_MAX_TIMEOUT = 30
_MAX_BODY_BYTES = 262144
_USER_AGENT = "Cognithor/1.0 (+web_search)"
_SEARCH_URL = "https://lite.duckduckgo.com/lite/"

# --- per-field result budgets (issue #090) -------------------------------
# External search markup can carry unbounded title/url/snippet text. Bound
# each field at parse time so both the execute result and the snapshot
# persisted into tab params stay small regardless of upstream verbosity.
_MAX_TITLE_CHARS = 200
_MAX_URL_CHARS = 500
_MAX_SNIPPET_CHARS = 240  # matches the interface render budget

# Issue #274: the model-supplied query is re-rendered verbatim on every
# rebuild (app tabs are never a transcript, so a one-time string becomes a
# permanent per-turn cost). Cap the echoed line; the full value stays in
# params/result for execute.
_MAX_REQUEST_LINE = 200


def _req_line(value) -> str:
    text = str(value or "")
    if len(text) <= _MAX_REQUEST_LINE:
        return text
    return text[:_MAX_REQUEST_LINE] + f"... ({len(text)} chars)"


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _cap_text(value, limit: int) -> tuple[str, bool]:
    """Return ``(text, was_truncated)`` with an exact character bound."""
    if value is None:
        return "", False
    text = value if isinstance(value, str) else str(value)
    if len(text) <= limit:
        return text, False
    return text[: max(0, limit - 3)].rstrip() + "...", True


def _compact_result_fields(results: list[dict]) -> tuple[list[dict], bool]:
    """Cap external result fields once, for both results and stored tab state.

    Keeps the outcome metadata (result_count / truncated / source) untouched;
    records which fields were shortened so the human reading the rebuilt tab
    can see that stored state is bounded rather than silently incomplete.
    """
    compacted: list[dict] = []
    any_truncated = False
    for raw in results:
        entry = dict(raw) if isinstance(raw, dict) else {}
        trimmed: list[str] = []
        for key, limit in (
            ("title", _MAX_TITLE_CHARS),
            ("url", _MAX_URL_CHARS),
            ("snippet", _MAX_SNIPPET_CHARS),
        ):
            if key in entry:
                entry[key], was_truncated = _cap_text(entry[key], limit)
                if was_truncated:
                    trimmed.append(key)
        if trimmed:
            entry["fields_truncated"] = trimmed
            any_truncated = True
        compacted.append(entry)
    return compacted, any_truncated


# --- redirect / destination policy (issue #092) -------------------------
# The search endpoint is a fixed, trusted host. urllib's default opener
# silently follows 3xx responses to arbitrary hosts, which turns a search
# into an SSRF primitive. Every redirect target is validated before it is
# followed; unexpected destinations are refused with an observable error.
_ALLOWED_REDIRECT_HOSTS = {"duckduckgo.com"}
_MAX_REDIRECTS = 5


class _DestinationBlocked(Exception):
    """Raised when a redirect target fails the web_search destination policy."""


# Issue #333: destination policy lives in apps/_lib/net_guard.py so every
# network app blocks the same ranges (including 100.64.0.0/10).
def _host_is_allowed(hostname: str) -> bool:
    host = (hostname or "").lower().rstrip(".")
    return any(host == h or host.endswith("." + h) for h in _ALLOWED_REDIRECT_HOSTS)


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


def _read_bounded(resp, max_bytes: int, deadline) -> bytes:
    """Read at most ``max_bytes + 1`` with wall-clock deadline checks (#471/#472).

    Same rationale as the sibling net-app copies: the socket timeout is
    idle-only, so chunk the read and check the shared per-call ``deadline``
    after each chunk. Raises ``TimeoutError`` on exhaustion so the caller can
    return its bounded failure shape instead of hanging the turn.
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


# --- pinned connection helpers (issue #268) ------------------------------
# Port of the resolve-once/connect-to-the-validated-IP pattern from the
# sibling net apps (#088/#174): urllib would otherwise re-resolve the host
# at connect time, so a rebinding name could smuggle the POST onto an
# internal address after it passed the destination check.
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


def _pinned_ip_for(url: str, timeout_seconds: Optional[float] = None) -> tuple[Optional[str], str | None]:
    """Resolve a URL's host once and return (ip, error) for pinning (#268)."""
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    # Issue #560: malformed ports raise ValueError outside the error path.
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return None, "web_search destination has an invalid port"
    if not host:
        return None, "web_search destination has no host"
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
        return None, f"Could not resolve web_search host: {host}"
    for ip in literals:
        if _is_blocked_ip(ip):
            return None, f"Blocked web_search destination (non-public address): {host}"
    return str(literals[0]), None


def _build_pinned_opener(resolve, *extra):
    return urllib.request.build_opener(
        _PinnedHTTPHandler(resolve), _PinnedHTTPSHandler(resolve), *extra
    )


def _check_redirect_target(url: str, *, resolve: bool = True) -> None:
    """Validate a redirect URL; raise _DestinationBlocked on any violation.

    `resolve` performs a DNS lookup and requires every resolved address to be
    public. It is used for redirect hops (the SSRF vector) but skipped for the
    cheap final-URL re-check so offline rehearsals still work.
    """
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        raise _DestinationBlocked("Invalid redirect URL")
    if parsed.scheme != "https":
        raise _DestinationBlocked(f"Blocked redirect: only https is allowed (got {parsed.scheme!r})")
    hostname = parsed.hostname or ""
    if not hostname:
        raise _DestinationBlocked("Blocked redirect: URL has no host")
    if not _host_is_allowed(hostname):
        raise _DestinationBlocked(f"Blocked redirect to disallowed host: {hostname}")
    try:
        ip = ipaddress.ip_address(hostname)
        if _is_blocked_ip(ip):
            raise _DestinationBlocked(f"Blocked redirect to non-public IP: {hostname}")
    except ValueError:
        pass
    if not resolve:
        return
    # Issue #560: a malformed redirect port is a policy violation, not a crash.
    try:
        port = parsed.port or 443
    except ValueError:
        raise _DestinationBlocked("Blocked redirect: invalid port")
    if infos is None:
        raise _DestinationBlocked(f"Blocked redirect: could not resolve host {hostname}")
    addrs = [info[4][0] for info in infos if info[4]]
    if not addrs:
        raise _DestinationBlocked(f"Blocked redirect: could not resolve host {hostname}")
    for addr in addrs:
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            raise _DestinationBlocked(f"Blocked redirect: unparseable address for {hostname}")
        if _is_blocked_ip(ip):
            raise _DestinationBlocked(
                f"Blocked redirect: host {hostname} resolves to a non-public address"
            )


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validate every redirect target before urllib follows it (#092)."""

    def __init__(self, max_bytes: int = _MAX_BODY_BYTES,
                 deadline: Optional[float] = None) -> None:
        self.redirects = 0
        # Issue #208: bound intermediate 3xx bodies and share one per-call
        # deadline across every hop instead of a fresh full timeout each hop.
        self.max_bytes = max_bytes
        self.deadline = deadline
        self.max_redirections = _MAX_REDIRECTS

    def http_error_302(self, req, fp, code, msg, headers):
        # Issue #208: the stdlib's bare fp.read() on each 3xx response reads the
        # whole intermediate body before following Location. Drain at most the
        # body cap, close, then let the stdlib run its URL/loop checks and call
        # redirect_request() for destination validation.
        # Issue #471: respect the per-call deadline while draining so a
        # trickling 3xx body surfaces as a bounded error instead of hanging.
        try:
            _read_bounded(fp, self.max_bytes, self.deadline)
        except TimeoutError as e:
            try:
                fp.close()
            except Exception:
                pass
            raise _DestinationBlocked(f"Redirect body drain timed out: {e}")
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
        self.redirects += 1
        if self.redirects > _MAX_REDIRECTS:
            raise _DestinationBlocked(f"Too many redirects (>{_MAX_REDIRECTS})")
        _check_redirect_target(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _extract_uddg(href: str) -> str:
    if not href:
        return ""
    href = html.unescape(href.strip())
    if href.startswith("//"):
        href = "https:" + href
    try:
        parsed = urllib.parse.urlparse(href)
        qs = urllib.parse.parse_qs(parsed.query)
        if "uddg" in qs and qs["uddg"]:
            return qs["uddg"][0]
    except Exception:
        pass
    return href


def _clean_text(text: str) -> str:
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


class _DDGLiteResultsParser(HTMLParser):
    def __init__(self, max_results: int):
        super().__init__()
        self.max_results = max_results
        self.results = []
        self._in_link = False
        self._in_snippet = False
        self._text_buf = []
        self._cur = None

    def handle_starttag(self, tag, attrs):
        attrs_dict = dict(attrs)
        # Compare class tokens case-insensitively (#222): markup variations
        # must stay on this linear path instead of forcing a regex fallback.
        classes = {token.lower() for token in (attrs_dict.get("class") or "").split()}
        if tag == "a" and "result-link" in classes:
            if len(self.results) >= self.max_results:
                return
            self._in_link = True
            self._text_buf = []
            self._cur = {"title": "", "url": _extract_uddg(attrs_dict.get("href", "")), "snippet": ""}
            return
        if tag == "td" and "result-snippet" in classes:
            self._in_snippet = True
            self._text_buf = []
            if self._cur is None and self.results and self.results[-1].get("snippet") == "":
                # attach to previous result if link was already finalized
                self._cur = self.results[-1]
            return

    def handle_endtag(self, tag):
        if tag == "a" and self._in_link:
            self._in_link = False
            if self._cur is not None:
                self._cur["title"] = _clean_text("".join(self._text_buf))
                # add placeholder; snippet may come in following td
                if len(self.results) < self.max_results and self._cur not in self.results:
                    self.results.append(self._cur)
            self._text_buf = []
            # keep _cur for possible snippet attachment in same block
            return
        if tag == "td" and self._in_snippet:
            self._in_snippet = False
            if self._cur is not None:
                self._cur["snippet"] = _clean_text("".join(self._text_buf))
            self._text_buf = []
            self._cur = None

    def handle_data(self, data):
        if self._in_link or self._in_snippet:
            self._text_buf.append(data)


def execute_web_search(query: str, max_results: int = _DEFAULT_MAX_RESULTS,
                       timeout_seconds: int = _DEFAULT_TIMEOUT,
                       app_config: Optional[dict] = None) -> dict:
    query = (query or "").strip()
    if not query:
        return {"success": False, "error": "query is required"}

    cfg = app_config if isinstance(app_config, dict) else {}
    if max_results is None:
        max_results = cfg.get("max_results", _DEFAULT_MAX_RESULTS)
    if timeout_seconds is None:
        timeout_seconds = cfg.get("timeout_seconds", _DEFAULT_TIMEOUT)
    max_results = _clamp_int(max_results, _DEFAULT_MAX_RESULTS, 1, _MAX_MAX_RESULTS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _MAX_TIMEOUT)

    data = urllib.parse.urlencode({"q": query}).encode("utf-8")
    req = urllib.request.Request(
        _SEARCH_URL,
        data=data,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.9",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    opener = _build_pinned_opener(
        lambda u: _pinned_ip_for(u, timeout_seconds),
        _SafeRedirectHandler(
            max_bytes=_MAX_BODY_BYTES,
            deadline=time.monotonic() + timeout_seconds,
        ),
    )
    try:
        # Issue #268: the initial request goes through the same public-IP
        # pinning as every redirect hop — validate before connecting.
        _check_redirect_target(_SEARCH_URL)
        with opener.open(req, timeout=timeout_seconds) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            # Defensive final-URL re-check: the response must still originate
            # from the trusted search host even if a redirect slipped through.
            _check_redirect_target(resp.geturl(), resolve=False)
            # Issue #472: chunk the final body read against the per-call
            # deadline so a trickling 200 cannot hang the turn.
            call_deadline = time.monotonic() + timeout_seconds
            try:
                raw = _read_bounded(resp, _MAX_BODY_BYTES, call_deadline)
            except TimeoutError:
                return {
                    "success": False,
                    "query": query,
                    "error": f"Search request timed out after {timeout_seconds}s reading response",
                    "past_action_summary": f"Web search for '{query}' timed out",
                }
            read_truncated = len(raw) > _MAX_BODY_BYTES
            if read_truncated:
                raw = raw[:_MAX_BODY_BYTES]
            charset = resp.headers.get_content_charset() or "utf-8"
        if status < 200 or status >= 300:
            return {
                "success": False,
                "query": query,
                "error": f"Search request failed with HTTP {status}",
                "status": status,
                "past_action_summary": f"Web search failed for '{query}' (HTTP {status})",
            }
        try:
            body = raw.decode(charset, errors="replace")
        except LookupError:
            body = raw.decode("utf-8", errors="replace")

        parser = _DDGLiteResultsParser(max_results=max_results)
        parser.feed(body)
        results = [r for r in parser.results if r.get("title") or r.get("url")][:max_results]

        # No regex fallback (#222): the old nested-quantifier fallback ran an
        # unbounded ReDoS over the whole body whenever the parser found nothing,
        # and no CPU/CPU-wall deadline protected the agent or simulator turn.
        # Unknown markup is an honest, bounded zero-result response; class
        # tokens are now matched case-insensitively above so ordinary casing
        # variations stay on the linear HTMLParser path.

        results, fields_truncated = _compact_result_fields(results)
        truncated = read_truncated or len(parser.results) > max_results
        out = {
            "success": True,
            "query": query,
            "results": results,
            "result_count": len(results),
            "truncated": bool(truncated),
            "source": "duckduckgo_lite",
        }
        if fields_truncated:
            out["fields_truncated"] = True
        out["past_action_summary"] = f"Web search '{query}' -> {len(results)} result" + ("s" if len(results) != 1 else "")
        return out
    except _DestinationBlocked as e:
        return {
            "success": False,
            "query": query,
            "error": f"Blocked by web_search destination policy: {e}",
            "past_action_summary": f"Web search for '{query}' blocked by destination policy",
        }
    except Exception as e:
        return {
            "success": False,
            "query": query,
            "error": str(e),
            "past_action_summary": f"Web search failed for '{query}'",
        }


def generate_web_search_interface(params: dict, tab_label: Optional[str] = None, result: Optional[dict] = None) -> str:
    label = f" ({tab_label})" if tab_label else ""
    lines = [f"[web_search]{label}", "  Status: Open", ""]

    if result is None:
        result = tab_result(params)

    query = params.get("query") or (result or {}).get("query") or ""
    if query:
        lines.append(f"  Query: {_req_line(query)}")
        lines.append(f"  Max results: {params.get('max_results', _DEFAULT_MAX_RESULTS)}")

    if result and result.get("success"):
        if not query:
            lines.append(f"  Query: {_req_line(result.get('query', ''))}")
        lines.append(f"  Results: {result.get('result_count', 0)}")
        if result.get("truncated"):
            lines.append("  (results truncated)")
        if result.get("fields_truncated"):
            lines.append("  (result fields truncated for bounded tab state)")
        lines.append("")
        results = result.get("results", [])
        for i, r in enumerate(results[:3], 1):
            title = (r.get("title") or "(no title)")[:80]
            url = (r.get("url") or "")[:120]
            snippet = (r.get("snippet") or "")[:100]
            lines.append(f"  {i}. {title}")
            if url:
                lines.append(f"     {url}")
            if snippet:
                lines.append(f"     {snippet}")
        if len(results) > 3:
            lines.append(f"  (top 3 of {len(results)}; full list in execute result)")
        if not results:
            lines.append("  No results found.")
    elif result:
        lines.append(f"  Error: {result.get('error', 'Unknown error')}")
    else:
        lines.append("  Not executed yet. Run execute with {\"query\": \"...\"}.")

    return "\n".join(lines)


class WebSearchHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_web_search_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        result = execute_web_search(
            params.get("query", ""),
            max_results=params.get("max_results"),
            timeout_seconds=params.get("timeout_seconds"),
            app_config=params.get("_app_config"),
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        # Issue #445: a labeled tab must reflect failed outcomes too, not
        # only success. Without this the rebuilt tab keeps showing the
        # previous success rows after a failed search (stale false success).
        # Store the compact observable failure fields; the existing
        # `Error: ...` branch above renders them. Success storage is
        # unchanged.
        if tab_label:
            if result.get("success"):
                stored = {k: v for k, v in result.items() if not k.startswith("_")}
            else:
                stored = {"success": False}
                for _key in ("query", "error", "status", "past_action_summary"):
                    if result.get(_key) is not None:
                        stored[_key] = result[_key]
            result["_update_tabs"] = [
                {
                    "app_id": "web_search",
                    "tab_label": tab_label,
                    "params": {"result": stored},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or f"Web search '{params.get('query', '')}'"
        return f"Web search failed: {result.get('error', 'unknown error')}"
