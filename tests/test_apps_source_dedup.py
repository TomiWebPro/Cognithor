"""source_dedup: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real near-duplicate collapse over two inline sources, and
confirm the result flows back through _dispatch exactly as a human would drive
`python main.py -s`.

The open interface only shows the pending request; the cluster rows appear on
the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import json
import logging

import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_TEXT = (
    "The national weather service reported record rainfall across the region. "
    "Officials advised residents to prepare for further showers and possible flooding."
)
_SOURCES = [
    {"id": "s1", "url": "https://a.example/report", "title": "Weather report", "text": _TEXT},
    {"id": "s2", "url": "https://b.example/mirror", "title": "Weather report", "text": _TEXT},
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
    assert check_manifest("source_dedup") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "source_dedup")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; the cluster rows appear only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "source_dedup",
                "params": {"op": "analyze", "sources_json": json.dumps(_SOURCES)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "source_dedup"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "source_dedup",
                "action": {"op": "analyze", "sources_json": json.dumps(_SOURCES)},
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "analyze"
            assert executed["raw_count"] == 2
            assert executed["distinct_count"] == 1
            assert executed["collapsed"] == 1
            assert executed["clean"] is False
            assert executed["duplicate_ids"] == ["s2"]
            assert isinstance(executed["clusters"], list) and executed["clusters"]
        finally:
            stop_services(services)


def test_malformed_sources_json_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "source_dedup")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "source_dedup",
                "action": {"op": "analyze", "sources_json": "not json"},
            }), "execute")
            assert executed["success"] is False
            assert "sources_json" in executed["error"]
        finally:
            stop_services(services)
