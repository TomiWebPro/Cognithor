"""html_to_text: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, strip HTML into text + links, and confirm results flow back through
_dispatch exactly as a human would drive `python -m cli_service.server -s`.
The open interface only shows the pending request; text/links appear after execute.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

HTML = (
    "<html><head><title>Hi</title></head><body>"
    "<p>Hello <b>world</b>.</p><a href='/next'>Next</a></body></html>"
)
URL = "https://example.com/page"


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


def test_open_execute_and_strip() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "html_to_text")

            # Open the tab (protocol loop step). Assert only the open contract;
            # stripped text is not on the pre-execute interface.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "html_to_text",
                "params": {"html": HTML, "source_url": URL},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "html_to_text"

            # Real execute through the simulator path.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "html_to_text",
                "action": {"html": HTML, "source_url": URL},
            }), "execute")
            assert executed["success"] is True
            assert executed["title"] == "Hi"
            assert executed["text"] == "Hello world. Next"
            assert executed["link_count"] == 1
            assert executed["links"][0]["url"] == "https://example.com/next"
        finally:
            stop_services(services)


def test_no_html_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "html_to_text")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "html_to_text",
                "action": {"html": ""},
            }), "execute")
            assert executed["success"] is False
            assert "html is required" in executed["error"]
        finally:
            stop_services(services)
