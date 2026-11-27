"""sqlite_query smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage and drives the loop a human drives in `python -m cli_service.server -s`:
open -> execute -> observe the rows -> close.
"""

from __future__ import annotations

import logging
import sqlite3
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
    assert check_manifest("sqlite_query") == []


def test_open_execute_observe_close() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        db = tmp / "smoke.db"
        conn = sqlite3.connect(db)
        try:
            conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
            conn.executemany("INSERT INTO items (name) VALUES (?)", [("alpha",), ("beta",)])
            conn.commit()
        finally:
            conn.close()

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "sqlite_query")

            query = "SELECT name FROM items ORDER BY id"
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "sqlite_query",
                "params": {"dbPath": str(db), "query": query},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "sqlite_query"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "sqlite_query",
                "action": {"dbPath": str(db), "query": query},
            }), "execute")
            assert executed["success"] is True
            assert executed["columns"] == ["name"]
            assert executed["row_count"] == 2
            assert [row[0] for row in executed["rows"]] == ["alpha", "beta"]
            assert executed["query_mode"] == "read-only"

            # close is part of the protocol loop; observe the acknowledgement.
            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
