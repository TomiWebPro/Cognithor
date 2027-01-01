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

            # open a tab (protocol loop step). The open interface only shows the
            # pending request ("Not executed yet"); matches appear after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "file_search",
                "params": {"query": "*.py", "path": str(work)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "file_search"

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


def test_handler_default_cap_and_display_slice_align_with_engine() -> None:
    """Q36: FileSearchHandler.execute and tab display must not cap at stale 50/5."""
    from apps.file_search.handler import FileSearchHandler, generate_file_search_interface
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        for i in range(1, 121):
            (td / f"widget_{i:04d}.txt").write_text("x", encoding="utf-8")
        h = FileSearchHandler()
        res = h.execute({"query": "widget_", "path": str(td), "_app_config": {"allowed_roots": [str(td)]}, "_tab_label": "s1"})
        assert res["success"] is True
        assert res["returned_count"] == 120
        assert res["truncated"] is False
        rendered = generate_file_search_interface(res["_update_tabs"][0]["params"])
        assert "widget_0120.txt" in rendered