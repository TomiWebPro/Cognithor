"""source_rank: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real ranking over two inline sources, and confirm the result
flows back through _dispatch exactly as a human would drive `python main.py -s`.

The open interface only shows the pending request; the ranked rows appear on
the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import logging

import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_SOURCES = [
    {
        "url": "https://www.nasa.gov/article",
        "title": "NASA article",
        "snippet": "Mission update with fresh results.",
        "date": "2025-12-01",
    },
    {
        "url": "https://example.com/blog/post",
        "title": "A blog post",
        "snippet": "Some commentary.",
        "date": "2024-01-01",
    },
]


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
    assert check_manifest("source_rank") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "source_rank")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; the ranked rows appear only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "source_rank",
                "params": {"sources": _SOURCES},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "source_rank"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "source_rank",
                "action": {"sources": _SOURCES},
            }), "execute")
            assert executed["success"] is True
            assert executed["rank_count"] == 2
            assert len(executed["ranked"]) == 2
            assert isinstance(executed["best"], dict)
            assert executed["best"]["url"]
            assert executed["fetch_params"]["url"] == executed["best"]["url"]
            assert isinstance(executed["duplicates"], int)
        finally:
            stop_services(services)


def test_empty_sources_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "source_rank")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "source_rank",
                "action": {"sources": []},
            }), "execute")
            assert executed["success"] is False
            assert "sources" in executed["error"]
        finally:
            stop_services(services)
