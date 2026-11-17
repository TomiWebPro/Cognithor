"""file_search: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real search, and confirm results flow back through _dispatch
exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("file_search") == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        (work / "alpha.py").write_text("print('hi')")
        (work / "beta.txt").write_text("plain text")
        (work / "sub").mkdir()
        (work / "sub" / "gamma.py").write_text("x = 1")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "file_search")

            # open a tab (protocol loop step)
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "file_search",
                "params": {"query": "*.py", "path": str(work)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "file_search"
            assert "[file_search]" in opened["interface"]
            assert "alpha.py" in opened["interface"]
            assert "gamma.py" in opened["interface"]

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "file_search",
                "action": {"query": "*.py", "path": str(work)},
            }), "execute")
            assert executed["success"] is True
            assert executed["match_count"] == 2
            assert sorted(m["name"] for m in executed["matches"]) == ["alpha.py", "gamma.py"]
            assert all(m["type"] == "file" for m in executed["matches"])

            # plain-substring query (no glob chars) keeps working
            sub = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "file_search",
                "action": {"query": "txt", "path": str(work)},
            }), "execute")
            assert sub["success"] is True
            assert [m["name"] for m in sub["matches"]] == ["beta.txt"]
        finally:
            stop_services(services)


def test_missing_query_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "file_search")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "file_search",
                "action": {"path": str(tmp)},
            }), "execute")
            assert executed["success"] is False
            assert "query" in executed["error"]
        finally:
            stop_services(services)