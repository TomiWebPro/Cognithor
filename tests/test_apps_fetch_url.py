"""fetch_url: manifest validity + one real local execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, configure the
app to trust a local loopback host, open a tab, fetch from a 127.0.0.1 HTTP
server, and confirm the bytes flow back through _dispatch exactly as a human
would drive `python -m cli_service.server -s`. The external network is never
touched. A second check observes the clean destination-policy error path when
loopback is NOT trusted (the request is refused before any connection).
"""

from __future__ import annotations

import http.server
import json
import tempfile
import threading
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


@pytest.fixture()
def local_url():
    """Deterministic loopback-only HTTP server (sim_observe.py _Handler pattern)."""

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path.startswith("/missing"):
                body = b"not found"
                self.send_response(404)
            else:
                body = b"hello from local fetch"
                self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):  # quiet
            return

    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_manifest_valid() -> None:
    assert check_manifest("fetch_url") == []


def test_open_and_execute_local_server(local_url) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "fetch_url")
            # Trust the loopback host via the app's own config record — the same
            # path a human uses. Model-supplied _app_config is reserved/stripped.
            services["agent_app_mgr"].set_app_config(
                agent_id, "fetch_url", json.dumps({"allowed_hosts": "127.0.0.1"})
            )
            url = local_url + "/hello"

            # open a tab (protocol loop step) — observe status + app_id only
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "fetch_url",
                "params": {"url": url},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "fetch_url"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "fetch_url",
                "action": {"url": url, "timeout_seconds": 5, "max_bytes": 1024},
            }), "execute")
            assert executed["success"] is True
            assert executed["ok"] is True
            assert executed["status"] == 200
            assert executed["final_url"] == url
            assert executed["body"].strip() == "hello from local fetch"
        finally:
            stop_services(services)


def test_untrusted_loopback_is_blocked_cleanly(local_url) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "fetch_url")
            # No allowed_hosts config: loopback is refused by destination policy
            # before any socket is opened, so this stays fully offline.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "fetch_url",
                "action": {"url": local_url + "/hello"},
            }), "execute")
            assert executed["success"] is False
            assert executed["ok"] is False
            assert "blocked" in executed["error"].lower()
        finally:
            stop_services(services)
