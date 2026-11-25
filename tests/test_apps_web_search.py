"""web_search: manifest validity + offline error paths through the simulator path.

One smoke per app (agent.md Testing rules). A real web_search would hit an
external search provider, so this smoke stays fully offline: it drives open +
execute through tests/app_check.py dispatch and observes the two clean error
paths the handler exposes without contacting the outside world — an empty
query, and a redirect to a disallowed destination (locally simulated).
No wording assertions.
"""

from __future__ import annotations

import http.server
import logging
import tempfile
import threading
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


@pytest.fixture(autouse=True)
def _isolate_root_logging():
    """make_services attaches a DbLogHandler per call; drop handlers added by
    this test so a later test cannot log into a deleted temp DB and recurse."""
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)


@pytest.fixture(scope="module")
def redirect_http_server():
    """Local server that only issues a redirect to a disallowed host."""

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            if length:
                self.rfile.read(length)
            self.send_response(302)
            self.send_header("Location", "https://disallowed.invalid/result")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, fmt, *args):  # quiet
            return

    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}/search"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


def test_manifest_valid() -> None:
    assert check_manifest("web_search") == []


def test_empty_query_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "web_search")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "web_search",
                "params": {"query": ""},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "web_search"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "web_search",
                "action": {},
            }), "execute")
            assert executed["success"] is False
            assert "error" in executed
        finally:
            stop_services(services)


def test_blocked_redirect_fails_cleanly(monkeypatch, redirect_http_server: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "web_search")

            # Point the handler's search endpoint at the local fixture so a real
            # execute exercises the destination-policy guard offline: the local
            # 302 targets a non-allowed host, which is refused before any
            # external connection or DNS lookup.
            handler = services["app_tab_mgr"]._handlers["web_search"]
            monkeypatch.setitem(
                type(handler).execute.__globals__, "_SEARCH_URL", redirect_http_server
            )

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "web_search",
                "params": {"query": "offline probe"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "web_search"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "web_search",
                "action": {"query": "offline probe"},
            }), "execute")
            assert executed["success"] is False
            assert "error" in executed
        finally:
            stop_services(services)
