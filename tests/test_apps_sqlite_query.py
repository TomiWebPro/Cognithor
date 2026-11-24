"""sqlite_query: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real read-only query, and confirm rows/columns flow back
through _dispatch exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("sqlite_query") == []


def test_open_execute_and_queries() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        db = tmp / "test.db"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
        conn.executemany("INSERT INTO items (name) VALUES (?)", [("alpha",), ("beta",)])
        conn.commit()
        conn.close()

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "sqlite_query")

            # open a tab (protocol loop step)
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "sqlite_query",
                "params": {"dbPath": str(db), "query": "SELECT name FROM items ORDER BY id"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "sqlite_query"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "sqlite_query",
                "action": {"dbPath": str(db), "query": "SELECT name FROM items ORDER BY id"},
            }), "execute")
            assert executed["success"] is True
            assert executed["columns"] == ["name"]
            assert executed["row_count"] == 2
            assert [row[0] for row in executed["rows"]] == ["alpha", "beta"]
        finally:
            stop_services(services)


def test_missing_query_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        db = tmp / "test.db"
        sqlite3.connect(db).close()

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "sqlite_query")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "sqlite_query",
                "action": {"dbPath": str(db)},
            }), "execute")
            assert executed["success"] is False
            assert "error" in executed
        finally:
            stop_services(services)