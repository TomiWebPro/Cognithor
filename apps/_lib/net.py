"""Shared pinned-opener stack for outbound HTTP apps (issue #271).

Port of the resolve-once/connect-to-the-validated-IP pattern: urllib would
otherwise re-resolve the host at connect time, so a rebinding name could
smuggle a request onto an internal address after it passed the destination
check. The ``resolve`` callback (``(url) -> (ip, error)``) stays
app-specific — destination policy differs per app — while the connection
plumbing converges here. Migrated callers: ``http_api``, ``feed_reader``,
``notify``, ``fetch_url`` and ``web_search``.
"""
from __future__ import annotations

import http.client
import socket
import urllib.parse
import urllib.request
from typing import Callable, Optional


def with_port(ip: str, host: str) -> str:
    """Keep the port urllib supplies in ``host`` while substituting a pinned IP."""
    if ":" in host:
        if host.startswith("["):
            return f"[{ip}]:" + host.rsplit(":", 1)[1]
        return f"{ip}:" + host.rsplit(":", 1)[1]
    return ip


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection to a pinned IP with SNI/certs for the real hostname."""

    def __init__(self, host, *args, sni_host: Optional[str] = None, **kwargs):
        super().__init__(host, *args, **kwargs)
        self._sni_host = sni_host or self.host

    def connect(self):
        self.sock = socket.create_connection(
            (self.host, self.port), self.timeout, self.source_address
        )
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self._sni_host)


class PinnedHTTPHandler(urllib.request.HTTPHandler):
    """HTTP opener handler that dials the resolve callback's pinned IP."""

    def __init__(self, resolve: Callable[[str], tuple]):
        super().__init__()
        self._resolve = resolve

    def http_open(self, req):
        ip, err = self._resolve(req.full_url)
        if err:
            raise urllib.error.URLError(err)

        def factory(host, *args, **kwargs):
            return http.client.HTTPConnection(with_port(ip, host), *args, **kwargs)

        return self.do_open(factory, req)


class PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    """HTTPS opener handler that dials the pinned IP with real-host SNI."""

    def __init__(self, resolve: Callable[[str], tuple], context=None):
        super().__init__(context=context)
        self._resolve = resolve

    def https_open(self, req):
        ip, err = self._resolve(req.full_url)
        if err:
            raise urllib.error.URLError(err)
        sni_host = urllib.parse.urlsplit(req.full_url).hostname or ""

        def factory(host, *args, **kwargs):
            return PinnedHTTPSConnection(
                with_port(ip, host), *args, context=self._context,
                sni_host=sni_host, **kwargs
            )

        return self.do_open(factory, req)


def build_pinned_opener(resolve: Callable[[str], tuple], *extra):
    """Build an opener whose HTTP/HTTPS dials validated pinned IPs."""
    return urllib.request.build_opener(
        PinnedHTTPHandler(resolve), PinnedHTTPSHandler(resolve), *extra
    )
