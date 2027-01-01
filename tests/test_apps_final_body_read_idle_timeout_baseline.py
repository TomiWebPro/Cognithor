"""Final 2xx body reads are byte-capped and deadline-checked (#472).

Every network app computes a per-call monotonic ``deadline``
(#208/#218/#471). The terminal read used to be one bulk ``resp.read(cap + 1)``
guarded only by urllib's per-``recv`` idle timeout; it now goes through a local
``_read_bounded`` that reads in chunks and checks the deadline between them.
The file keeps its original name.

``read(n)`` on a real ``HTTPResponse`` returns only when n bytes or EOF arrive,
so the loop uses ``read1``, which returns whatever has arrived. A read that
gets no bytes at all is still bounded only by the socket's idle timeout.

Observation smokes (agent.md rule 1: observe, don't assert wording): a
structural read of each of the five final-body read sites, functional drives
of ``execute_http_api`` with a stub opener, and a loopback server that
trickles a body into a real ``HTTPResponse``.
"""

from __future__ import annotations

import http.client
import inspect
import socket
import threading
import time
import urllib.request

import pytest

from apps.feed_reader import handler as feed_reader
from apps.feed_reader.handler import execute_feed_reader
from apps.fetch_url import handler as fetch_url
from apps.fetch_url.handler import execute_fetch_url
from apps.http_api import handler as http_api
from apps.http_api.handler import execute_http_api
from apps.notify import handler as notify
from apps.notify.handler import _flush as notify_flush
from apps.web_search import handler as web_search
from apps.web_search.handler import execute_web_search

# (function, the deadline-checked final read) for each affected app.
READ_SITES = (
    (execute_fetch_url, "_read_bounded(resp, max_bytes, deadline)"),
    (execute_http_api, "_read_bounded(resp, max_bytes, call_deadline)"),
    (execute_feed_reader, "_read_bounded(resp, max_bytes, call_deadline)"),
    (execute_web_search, "_read_bounded(resp, _MAX_BODY_BYTES, call_deadline)"),
    (notify_flush, "_read_bounded(resp, max_body, deadline)"),
)


class _Resp:
    encoding = "utf-8"
    status = 200

    def __init__(self, reads: list, payload: bytes) -> None:
        self.reads = reads
        self.payload = payload
        self.headers = {"Content-Type": "text/plain"}

    def getcode(self) -> int:
        return 200

    def geturl(self) -> str:
        return "https://public.example.invalid/resource"

    def read(self, n: int) -> bytes:
        self.reads.append(n)
        chunk, self.payload = self.payload[:n], self.payload[n:]
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False


class _Opener:
    def __init__(self, resp: _Resp) -> None:
        self.resp = resp

    def open(self, req, timeout=None):
        return self.resp


def test_final_body_reads_go_through_the_deadline_checked_reader() -> None:
    """#472: no execute path reads the whole cap in one unchecked call."""
    for fn, fragment in READ_SITES:
        src = inspect.getsource(fn)
        assert "resp.read(" not in src, fn.__name__
        assert fragment in src, fn.__name__


def test_deadline_exists_in_each_execute_path_control() -> None:
    """Control (#472): the budget is computed; the gap is only the final read."""
    for fn, _fragment in READ_SITES:
        assert "deadline" in inspect.getsource(fn)


def _stub_http_api(monkeypatch, resp) -> None:
    monkeypatch.setattr(http_api, "_validate_destination", lambda *a, **k: None)
    monkeypatch.setattr(
        http_api, "_build_pinned_opener", lambda resolve, *extra: _Opener(resp)
    )


def test_http_api_reads_the_body_in_bounded_chunks(monkeypatch) -> None:
    """#472: a large cap is never requested in one call."""
    reads: list = []
    payload = b"A" * 20_000
    _stub_http_api(monkeypatch, _Resp(reads, payload))

    result = http_api.execute_http_api(
        "https://public.example.invalid/base", max_bytes=30_000, timeout_seconds=5
    )

    assert len(reads) > 1 and max(reads) <= 8192
    assert result["success"] is True
    assert result["body_bytes_read"] == len(payload)


def test_http_api_stops_a_dripping_body_at_the_deadline(monkeypatch) -> None:
    """#472: chunks that keep arriving do not extend the per-call budget."""

    class _Drip(_Resp):
        def read(self, n: int) -> bytes:
            self.reads.append(n)
            time.sleep(0.3)
            return b"x"

    reads: list = []
    _stub_http_api(monkeypatch, _Drip(reads, b""))

    result = http_api.execute_http_api(
        "https://public.example.invalid/base", max_bytes=64, timeout_seconds=1
    )

    assert result["success"] is False
    assert len(reads) < 10


def test_byte_cap_still_truncates_an_overlong_body_control(monkeypatch) -> None:
    """Control (#472): the byte cap — not time — is the only active bound."""
    reads: list = []
    resp = _Resp(reads, b"B" * 100)
    _stub_http_api(monkeypatch, resp)

    result = http_api.execute_http_api(
        "https://public.example.invalid/base", max_bytes=64, timeout_seconds=1
    )

    assert reads == [65]
    assert result["truncated"] is True
    assert result["body_bytes_read"] == 64


@pytest.fixture
def trickle_port(request):
    """Loopback server: headers at once, then one body byte every 0.1s for 3s."""
    status = getattr(request, "param", b"200 OK")
    server = socket.create_server(("127.0.0.1", 0))

    def trickle(conn: socket.socket) -> None:
        with conn:
            try:
                conn.recv(65536)
                conn.sendall(b"HTTP/1.1 " + status + b"\r\nContent-Length: 100000\r\n\r\n")
                for _ in range(30):
                    conn.sendall(b"x")
                    time.sleep(0.1)
            except OSError:
                pass  # the client hung up, which is the expected end

    def accept() -> None:
        while True:
            try:
                conn, _addr = server.accept()
            except OSError:
                return
            threading.Thread(target=trickle, args=(conn,), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()
    yield server.getsockname()[1]
    server.close()


def test_deadline_holds_against_a_trickling_server(trickle_port) -> None:
    """#472: a real response is cut off at the deadline, not when the sender stops."""
    for mod in (fetch_url, http_api, feed_reader, web_search, notify):
        conn = http.client.HTTPConnection("127.0.0.1", trickle_port, timeout=1)
        try:
            conn.request("GET", "/")
            resp = conn.getresponse()
            started = time.monotonic()
            with pytest.raises(TimeoutError):
                mod._read_bounded(resp, 65536, started + 0.5)
            assert time.monotonic() - started < 2.0, mod.__name__
            resp.close()
        finally:
            conn.close()


@pytest.mark.parametrize("trickle_port", [b"500 Server Error"], indirect=True)
def test_http_api_error_body_holds_the_deadline(trickle_port, monkeypatch) -> None:
    """#472: a trickling 4xx/5xx body is cut off too, and the status survives."""
    monkeypatch.setattr(http_api, "_validate_destination", lambda *a, **k: None)
    monkeypatch.setattr(
        http_api,
        "_build_pinned_opener",
        lambda resolve, *extra: urllib.request.build_opener(*extra),
    )

    started = time.monotonic()
    result = http_api.execute_http_api(
        f"http://127.0.0.1:{trickle_port}/", timeout_seconds=1
    )

    assert time.monotonic() - started < 2.5
    assert result["status"] == 500
