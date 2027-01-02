"""The only way out for the browser: a small proxy that reaches public addresses.

Checking the address an agent names is not enough. A page can redirect, load
pictures or run a script that asks for http://127.0.0.1 or the router, and a
name can change its address after it was checked. So the browser sends every
request here, and the address that was checked is the one that is connected to.
"""
from __future__ import annotations

import socket
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

from apps._lib.net_guard import resolve_public_ips

_CONNECT_TIMEOUT = 10
_IDLE_TIMEOUT = 120
_CHUNK = 65536
# They concern this hop only and must not travel on.
_HOP_HEADERS = {"connection", "proxy-connection", "proxy-authorization", "keep-alive"}


def _dial(host: str, port: int) -> socket.socket:
    addresses, error = resolve_public_ips(host, port)
    if error:
        raise PermissionError(error)
    trouble: Optional[OSError] = None
    for address in addresses:
        try:
            return socket.create_connection((address, port), _CONNECT_TIMEOUT)
        except OSError as exc:
            trouble = exc
    raise trouble or OSError("no address")


def _pour(source: socket.socket, target: socket.socket) -> None:
    try:
        while data := source.recv(_CHUNK):
            target.sendall(data)
    except OSError:
        pass
    for end, how in ((target, socket.SHUT_WR), (source, socket.SHUT_RD)):
        try:
            end.shutdown(how)
        except OSError:
            pass


class _Gate(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = _IDLE_TIMEOUT
    # Unbuffered, so that nothing of a tunnel gets stuck in a reader.
    rbufsize = 0

    def log_message(self, *args) -> None:
        pass

    def _open(self, host: Optional[str], port: int) -> Optional[socket.socket]:
        self.close_connection = True
        try:
            if not host:
                raise PermissionError("no host")
            far = _dial(host, port)
        except PermissionError:
            self.send_error(403, "Not a public address")
        except (OSError, UnicodeError):
            self.send_error(502, "No connection")
        else:
            far.settimeout(_IDLE_TIMEOUT)
            return far
        return None

    def _join(self, far: socket.socket) -> None:
        with far:
            back = threading.Thread(target=_pour, args=(far, self.connection), daemon=True)
            back.start()
            _pour(self.connection, far)
            back.join()

    def do_CONNECT(self) -> None:
        try:
            parts = urllib.parse.urlsplit("//" + self.path)
            host, port = parts.hostname, parts.port or 443
        except ValueError:
            host, port = None, 0
        far = self._open(host, port)
        if far:
            self.send_response_only(200, "Connection established")
            self.end_headers()
            self._join(far)

    def _forward(self) -> None:
        try:
            parts = urllib.parse.urlsplit(self.path)
            host, port = (parts.hostname if parts.scheme in ("http", "ws") else None), parts.port or 80
        except ValueError:
            parts, host, port = None, None, 0
        far = self._open(host, port)
        if not far or parts is None:
            return
        upgrade = "upgrade" in self.headers.get("Connection", "").lower()
        path = urllib.parse.urlunsplit(("", "", parts.path or "/", parts.query, ""))
        lines = [f"{self.command} {path} HTTP/1.1"]
        lines += [f"{k}: {v}" for k, v in self.headers.items() if k.lower() not in _HOP_HEADERS]
        # One request per connection, or the next one could be for another host.
        lines += ["Connection: " + ("Upgrade" if upgrade else "close"), "", ""]
        far.sendall("\r\n".join(lines).encode("latin-1", "replace"))
        self._join(far)

    do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _forward


_lock = threading.Lock()
_server: Optional[ThreadingHTTPServer] = None


def gate_address() -> str:
    """The address of the proxy, which is started when it is first needed."""
    global _server
    with _lock:
        if _server is None:
            _server = ThreadingHTTPServer(("127.0.0.1", 0), _Gate)
            _server.daemon_threads = True
            threading.Thread(target=_server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{_server.server_port}"
