"""http_api smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage and drives the loop a human drives in `python -m cli_service.server -s`:
open -> execute -> observe the response body -> close. No external network: the
target is a throwaway 127.0.0.1 server allowed via the app's own _app_config.
"""

from __future__ import annotations

import http.server
import json
import logging
import sys
import tempfile
import threading
from pathlib import Path

# Tests in this sub-directory need the shared helpers on sys.path explicitly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app_check import (  # noqa: E402
    check_manifest,
    dispatch,
    install_app,
    make_services,
    result_of,
    stop_services,
)

BODY = json.dumps({"message": "hello from local http_api"})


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
def local_http_server():
    """Deterministic JSON-returning server on 127.0.0.1 (sim_observe _Handler)."""

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            payload = BODY.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt, *args):  # quiet
            return

    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


def test_manifest_valid() -> None:
    assert check_manifest("http_api") == []


def test_open_execute_observe_close(local_http_server: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "http_api")
            # Loopback is blocked by default; allow only this fixture host via
            # the app's own config, injected by dispatch from _app_config.
            services["agent_app_mgr"].set_app_config(
                agent_id, "http_api",
                json.dumps({"base_url": local_http_server, "allowed_hosts": "127.0.0.1"}),
            )

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "http_api",
                "params": {"base_url": local_http_server},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "http_api"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "http_api",
                "action": {
                    "method": "GET", "path": "hello",
                    "timeout_seconds": 5, "max_bytes": 8192,
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["ok"] is True
            assert executed["status"] == 200
            assert executed["method"] == "GET"
            assert "hello from local http_api" in executed["body"]

            # close is part of the protocol loop; observe the acknowledgement.
            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
