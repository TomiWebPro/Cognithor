"""notify: manifest validity + one real local webhook flush through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, trust the
loopback webhook via the app's own config, open a tab, queue a message with
`send`, then deliver it with `flush` to a deterministic 127.0.0.1 HTTP server
(tests/sim_observe.py _Handler pattern) and confirm the POST payload flows
through _dispatch exactly as a human would drive `python -m cli_service.server -s`.
A second check observes the clean destination-policy error path: with loopback
not opted in, flush is refused before any socket is opened (no external network).
"""

from __future__ import annotations

import http.server
import json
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


@pytest.fixture()
def local_webhook():
    """Loopback-only HTTP server collecting webhook POSTs, plus a request log."""
    received = []

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - deterministic local webhook for notify
            length = int(self.headers.get("Content-Length", "0"))
            payload = self.rfile.read(length).decode("utf-8", errors="replace")
            received.append({"method": "POST", "path": self.path, "payload": payload})
            body = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):  # quiet
            return

    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}/hook", received
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_manifest_valid() -> None:
    assert check_manifest("notify") == []


def test_open_send_and_flush_local_webhook(local_webhook) -> None:
    webhook_url, received = local_webhook
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "notify")
            # Trust the loopback webhook through the app config record (the human
            # path); model-supplied _app_config is reserved and stripped by dispatch.
            services["agent_app_mgr"].set_app_config(
                agent_id, "notify", json.dumps({
                    "webhook_url": webhook_url,
                    "timeout_seconds": 5,
                    "allow_private": True,
                })
            )

            # open a tab (protocol loop step) - status + app_id only.
            # KNOWN BASELINE: results appear only after execute, not on open.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "notify",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "notify"

            # queue a message through the simulator path (no network yet)
            sent = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "notify",
                "action": {"action": "send", "title": "local", "message": "hello from notify"},
            }), "execute")
            assert sent["success"] is True
            assert sent["queued"] is True
            assert sent["outbox_count"] == 1

            # real flush through the simulator path -> local webhook only, offline
            flushed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "notify",
                "action": {"action": "flush"},
            }), "execute")
            assert flushed["success"] is True
            assert flushed["delivered"] == 1
            assert flushed["failed"] == 0

            # observe what the webhook actually received (no wording assertions)
            assert len(received) == 1
            assert received[0]["method"] == "POST"
            assert received[0]["path"] == "/hook"
            payload = json.loads(received[0]["payload"])
            assert payload["message"] == "hello from notify"
            assert payload["title"] == "local"
        finally:
            stop_services(services)


def test_loopback_webhook_blocked_without_opt_in(local_webhook) -> None:
    webhook_url, received = local_webhook
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "notify")
            # webhook points at loopback but allow_private is off: the destination
            # guard refuses before connecting, so the fixture sees no request.
            services["agent_app_mgr"].set_app_config(
                agent_id, "notify", json.dumps({"webhook_url": webhook_url})
            )
            result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "notify",
                "action": {"action": "send", "message": "should not be delivered"},
            }), "execute")
            flushed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "notify",
                "action": {"action": "flush"},
            }), "execute")
            assert flushed["success"] is False
            assert flushed.get("error")
            assert received == []
        finally:
            stop_services(services)
