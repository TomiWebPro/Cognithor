"""html_to_text smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage for the html_to_text app and drives the loop a human drives in
`python -m cli_service.server -s`: open -> execute -> observe the extracted
text and de-duplicated links -> close. The HTML is inline and offline, so the
observation stays deterministic.
"""

from __future__ import annotations

import logging
import sys
import tempfile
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


def test_manifest_valid() -> None:
    assert check_manifest("html_to_text") == []


def test_open_execute_observe_close() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "html_to_text")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "html_to_text",
                "tab_label": "Zebra page",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "html_to_text"

            html = (
                "<html><head><title>Zebra Report</title></head><body>"
                "<p>Hello zebra world. Second line.</p>"
                '<a href="/docs">Docs</a>'
                '<a href="https://example.org/x">External</a>'
                '<a href="/docs">Docs again</a>'
                "</body></html>"
            )
            extracted = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "html_to_text",
                "tab_label": "Zebra page",
                "action": {"html": html, "source_url": "https://example.com/base"},
            }), "execute")
            assert extracted["success"] is True
            assert extracted["title"] == "Zebra Report"
            assert "Hello zebra world" in extracted["text"]
            assert extracted["char_count"] > 0
            assert extracted["truncated"] is False

            # Observe the de-duplicated, absolutized outbound links.
            assert extracted["link_count"] == 2
            urls = {link["url"] for link in extracted["links"]}
            assert urls == {"https://example.com/docs", "https://example.org/x"}

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
