"""html_to_text: manifest validity + one real open/execute through the simulator.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
strip a tiny inline HTML page into text plus absolute links, and confirm the
result flows back through _dispatch exactly as a human would drive
`python -m cli_service.server -s`.

The open result carries only status + app_id (the open interface shows the
pending request, "not executed yet"). The cleaned text belongs to execute and is
asserted there only. Structure is observed, not wording.
"""

from __future__ import annotations

import logging

from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_HTML = (
    "<html><head><title>Hi</title></head><body>"
    "<p>Hello &amp; welcome.</p>"
    "<a href='/a'>A</a><a href='https://x.io/b'>B</a>"
    "</body></html>"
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


def test_open_execute_and_observe(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "html_to_text")

        # Protocol loop: open returns only status + app_id. No cleaned text is
        # asserted here -- the open interface shows "not executed yet".
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "html_to_text",
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "html_to_text"

        # Real execute through the simulator path (the human simulation loop).
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "html_to_text",
            "action": {"html": _HTML, "source_url": "https://example.com/page"},
        }), "execute")
        assert executed["success"] is True
        assert executed["title"] == "Hi"
        assert "welcome" in executed["text"]
        assert executed["link_count"] == 2
        assert executed["links"][0]["url"] == "https://example.com/a"
        assert executed["links"][1]["url"] == "https://x.io/b"
        assert isinstance(executed["char_count"], int)
    finally:
        stop_services(services)


def test_missing_html_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "html_to_text")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "html_to_text",
            "action": {},
        }), "execute")
        assert executed["success"] is False
        assert "html" in executed["error"]
    finally:
        stop_services(services)
