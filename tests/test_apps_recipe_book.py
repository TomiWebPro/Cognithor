"""recipe_book: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, save a tiny named workflow step list into the per-agent recipe ledger,
and confirm the recipe summary flows back through _dispatch exactly as a human
would drive `python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
recipe result appears on the execute result. Tests observe structure, not
wording.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_STEPS = [
    {"app_id": "fetch_url", "tab_label": "src", "params": {"url": "https://example.com"}},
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
    assert check_manifest("recipe_book") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "recipe_book")

            # open a tab (protocol loop step) — observe status/app_id only; the
            # interface shows "Not executed yet" until execute runs.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "recipe_book",
                "params": {"op": "list"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "recipe_book"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "recipe_book",
                "action": {
                    "op": "save",
                    "name": "research",
                    "title": "Research pipeline",
                    "steps": _STEPS,
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "save"
            assert executed["recipe_count"] == 1
            assert executed["recipes"][0]["name"] == "research"
            assert executed["recipes"][0]["step_count"] == 1
            assert isinstance(executed["recipe_state"], dict)
            assert "research" in executed["recipe_state"]
            assert executed["truncated"] is False
        finally:
            stop_services(services)


def test_missing_name_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "recipe_book")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "recipe_book",
                "action": {"op": "save", "name": "", "steps": _STEPS},
            }), "execute")
            assert executed["success"] is False
            assert "name" in executed["error"]
        finally:
            stop_services(services)
