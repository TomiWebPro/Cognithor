"""source_diversity: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real diversity audit over two inline sources, and confirm the
result flows back through _dispatch exactly as a human would drive
`python main.py -s`.

The open interface only shows the pending request; the dimension summary and
flags appear on the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import json
import logging

import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_SOURCES = [
    {
        "id": "s1",
        "url": "https://a.example.org/news/one",
        "title": "Outlet A",
        "date": "2025-01-01",
        "type": "news",
        "country": "us",
    },
    {
        "id": "s2",
        "url": "https://b.example.org/two",
        "title": "Outlet B",
        "date": "2024-06-01",
        "type": "blog",
        "country": "gb",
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
    assert check_manifest("source_diversity") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "source_diversity")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; the audit appears only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "source_diversity",
                "params": {"op": "audit", "sources_json": json.dumps(_SOURCES)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "source_diversity"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "source_diversity",
                "action": {"op": "audit", "sources_json": json.dumps(_SOURCES)},
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "audit"
            assert executed["source_count"] == 2
            assert executed["valid_count"] == 2
            assert isinstance(executed["dimensions"], dict)
            assert executed["imbalance"] in ("low", "medium", "high")
            assert isinstance(executed["balanced"], bool)
            assert isinstance(executed["flags"], list)
        finally:
            stop_services(services)


def test_empty_sources_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "source_diversity")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "source_diversity",
                "action": {"op": "audit", "sources_json": "[]"},
            }), "execute")
            assert executed["success"] is False
            assert "sources_json" in executed["error"]
        finally:
            stop_services(services)
