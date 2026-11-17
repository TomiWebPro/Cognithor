from __future__ import annotations

import ipaddress
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

from core.app.app_manager import AppHandler

_DEFAULT_TIMEOUT = 10
_MAX_TIMEOUT = 30
_DEFAULT_MAX_BYTES = 65536
_MAX_MAX_BYTES = 262144
_BODY_PREVIEW_CHARS = 4000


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


def _is_blocked_ip(ip: ipaddress._BaseAddress) -> bool:
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _validate_destination(url: str, allowed_hosts: Optional[set[str]] = None) -> str | None:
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

    # DNS resolution: all resolved addresses must be public
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        infos = socket.getaddrinfo(hostname, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return f"Could not resolve host: {hostname}"
    except Exception:
        return f"Could not resolve host: {hostname}"

    addrs = []
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        addr = sockaddr[0]
        addrs.append(addr)
    if not addrs:
        return f"Could not resolve host: {hostname}"

    for addr in addrs:
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return f"Blocked destination host/IP (unparseable resolved address): {hostname}"
        if _is_blocked_ip(ip):
            return f"Blocked destination host/IP (not public): {hostname}"
    return None


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_hosts: Optional[set[str]] = None):
        self.allowed_hosts = allowed_hosts or set()

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Resolve relative redirects against current URL
        newurl = urllib.parse.urljoin(req.full_url, newurl)
        err = _validate_destination(newurl, self.allowed_hosts)
        if err:
            raise urllib.error.URLError(err)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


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

    allowed_hosts = allowed_hosts or set()
    policy_error = _validate_destination(url, allowed_hosts)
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

    req = urllib.request.Request(url, headers=req_headers, method=method)
    opener = urllib.request.build_opener(_SafeRedirectHandler(allowed_hosts))
    try:
        with opener.open(req, timeout=timeout_seconds) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            final_url = resp.geturl()
            # Re-check final destination (defense in depth)
            final_policy_error = _validate_destination(final_url, allowed_hosts)
            if final_policy_error:
                return {
                    "success": False,
                    "ok": False,
                    "url": url,
                    "final_url": final_url,
                    "error": final_policy_error,
                    "past_action_summary": f"Fetch blocked by destination policy for {url}",
                }
            content_type = resp.headers.get("Content-Type", "")
            body_bytes = b""
            truncated = False
            if method != "HEAD":
                body_bytes = resp.read(max_bytes + 1)
                if len(body_bytes) > max_bytes:
                    truncated = True
                    body_bytes = body_bytes[:max_bytes]
            body_text = _decode_body(body_bytes, content_type) if body_bytes else ""
            if len(body_text) > _BODY_PREVIEW_CHARS:
                body_text = body_text[:_BODY_PREVIEW_CHARS] + f"\n... ({len(body_text) - _BODY_PREVIEW_CHARS} more chars truncated)"
                truncated = True

            ok = 200 <= int(status) < 300
            result = {
                "success": True,
                "ok": ok,
                "status": int(status),
                "url": url,
                "final_url": final_url,
                "content_type": content_type,
                "body": body_text,
                "body_bytes_read": len(body_bytes),
                "truncated": truncated,
            }
            result["past_action_summary"] = f"Fetched {url} -> {status}" + (" (truncated)" if truncated else "")
            return result
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read(max_bytes) or b""
        except Exception:
            err_body = b""
        body_text = _decode_body(err_body, e.headers.get("Content-Type", "") if e.headers else "")
        if len(body_text) > _BODY_PREVIEW_CHARS:
            body_text = body_text[:_BODY_PREVIEW_CHARS] + "\n... (truncated)"
        return {
            "success": True,
            "ok": False,
            "status": int(getattr(e, "code", 0) or 0),
            "url": url,
            "final_url": getattr(e, "url", url),
            "content_type": e.headers.get("Content-Type", "") if e.headers else "",
            "body": body_text,
            "body_bytes_read": len(err_body),
            "truncated": False,
            "error": f"HTTP {getattr(e, 'code', '?')}: {getattr(e, 'reason', 'error')}",
            "past_action_summary": f"Fetched {url} -> HTTP {getattr(e, 'code', '?')}",
        }
    except Exception as e:
        return {
            "success": False,
            "ok": False,
            "url": url,
            "error": str(e),
            "past_action_summary": f"Fetch failed for {url}",
        }


def generate_fetch_url_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    label = f" ({tab_label})" if tab_label else ""
    lines = [f"[fetch_url]{label}", "  Status: Open", ""]

    if result is None:
        result = params.get("result") or params.get("last_result")

    url = params.get("url") or (result or {}).get("url") or ""
    if url:
        lines.append(f"  URL: {url}")
    method = params.get("method") or "GET"
    lines.append(f"  Method: {method}")

    if result and result.get("success"):
        status = result.get("status")
        lines.append(f"  HTTP: {status} (ok={result.get('ok')})")
        if result.get("final_url") and result.get("final_url") != url:
            lines.append(f"  Final URL: {result.get('final_url')}")
        if result.get("content_type"):
            lines.append(f"  Content-Type: {result.get('content_type')}")
        lines.append(f"  Body bytes: {result.get('body_bytes_read', 0)}"
                     + (" (truncated)" if result.get("truncated") else ""))
        if result.get("error"):
            lines.append(f"  Note: {result.get('error')}")
        body = result.get("body") or ""
        if body:
            lines.append("")
            preview = body if len(body) <= 1200 else body[:1200] + "\n... (preview truncated)"
            for line in preview.splitlines()[:40]:
                lines.append(f"  {line}")
            if len(preview.splitlines()) > 40:
                lines.append("  ... (more lines omitted)")
        elif method != "HEAD":
            lines.append("  Body: (empty)")
    elif result:
        lines.append(f"  Error: {result.get('error', 'Unknown error')}")
    else:
        lines.append("  Not executed yet. Run execute with {\"url\": \"https://...\"}.")

    return "\n".join(lines)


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
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [
                {
                    "app_id": "fetch_url",
                    "tab_label": tab_label,
                    "params": {"result": stored},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or f"Fetched {params.get('url', '')}"
        return f"Fetch failed: {result.get('error', 'unknown error')}"
