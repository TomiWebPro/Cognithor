"""read_from_file: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real read, and confirm the window flows back through _dispatch
exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("read_from_file") == []


def test_open_execute_and_reads_window() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        target = tmp / "note.txt"
        content = "line one\nline two\n"
        target.write_text(content)

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "read_from_file")

            # open a tab (protocol loop step)
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "read_from_file",
                "params": {"filePath": str(target)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "read_from_file"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "read_from_file",
                "action": {"filePath": str(target)},
            }), "execute")
            assert executed["success"] is True
            assert "line one" in executed["content"]
            assert executed["line_count"] == 2
            assert executed["char_count"] == len(content)
            assert executed["truncated"] is False
            assert executed["path"] == str(target)
        finally:
            stop_services(services)


def test_missing_file_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "read_from_file")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "read_from_file",
                "action": {"filePath": str(tmp / "does-not-exist.txt")},
            }), "execute")
            assert executed["success"] is False
            assert "error" in executed
        finally:
            stop_services(services)


def test_path_alias_and_missing_path_fail_fast() -> None:
    """E4d: `path` (the sibling apps' key) is accepted; no path is an error.

    Before this, a model that generalized list_directory's schema sent
    {"path": ...}, the handler read filePath as "", and the read resolved to
    the process cwd ("Is a directory: <cwd>") - a misleading error it looped
    on for 10+ turns.
    """
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        target = tmp / "alias.txt"
        target.write_text("alias content\n", encoding="utf-8")
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "read_from_file")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "read_from_file",
                "action": {"path": str(target)},
            }), "execute")
            assert executed["success"] is True
            assert "alias content" in executed["content"]

            executed_snake = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "read_from_file",
                "action": {"file_path": str(target)},
            }), "execute")
            assert executed_snake["success"] is True
            assert "alias content" in executed_snake["content"]

            missing = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "read_from_file",
                "action": {},
            }), "execute")
            assert missing["success"] is False
            assert "filePath" in missing["error"]
            assert missing["path"] == ""
        finally:
            stop_services(services)


def _read_tabs(services, agent_id):
    return [
        t for t in services["app_tab_mgr"].list_open_apps(agent_id)
        if t.app_id == "read_from_file"
    ]


def _tab_bodies(tabs) -> list[str]:
    """Rendered content per tab: interface text when projected, else the
    persisted result content (what later turns render from)."""
    import json as _json

    bodies = []
    for tab in tabs:
        body = tab.interface_text or ""
        if "Alpha-111" not in body and "Bravo-222" not in body and "Solo-333" not in body:
            try:
                params = _json.loads(tab.params or "{}")
            except (ValueError, TypeError):
                params = {}
            stored = params.get("result") if isinstance(params, dict) else None
            if isinstance(stored, dict):
                body = f"{body}\n{stored.get('content', '')}"
        bodies.append(body)
    return bodies


def test_second_file_opens_own_tab_instead_of_overwriting_first() -> None:
    """Regression (realworld re-read loop): opening one read tab and then
    executing two different files must leave BOTH files in the world, each
    in its own tab. Before the fix both executes refreshed the single
    opened tab, so the second file silently erased the first from the
    agent's next-turn context and the agent alternated re-reads forever.
    Re-reading/paging the SAME file still refreshes its existing tab.
    """
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        a = tmp / "a.txt"
        b = tmp / "b.txt"
        a.write_text("Alpha-111\n", encoding="utf-8")
        b.write_text("Bravo-222\n", encoding="utf-8")
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "read_from_file")
            result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": "read_from_file", "params": {},
            }), "open")
            for target in (a, b):
                executed = result_of(dispatch(services, agent_id, {
                    "command": "execute", "app_id": "read_from_file",
                    "action": {"filePath": str(target)},
                }), "execute")
                assert executed["success"] is True

            tabs = _read_tabs(services, agent_id)
            bodies = _tab_bodies(tabs)
            alpha_tabs = [body for body in bodies if "Alpha-111" in body]
            bravo_tabs = [body for body in bodies if "Bravo-222" in body]
            assert len(alpha_tabs) == 1, bodies
            assert len(bravo_tabs) == 1, bodies
            assert alpha_tabs[0] is not bravo_tabs[0]

            # Re-reading the same file refreshes its tab; no third tab.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "read_from_file",
                "action": {"filePath": str(a)},
            }), "execute")
            assert executed["success"] is True
            tabs_after = _read_tabs(services, agent_id)
            assert len(tabs_after) == len(tabs)
            bodies_after = _tab_bodies(tabs_after)
            assert sum("Alpha-111" in body for body in bodies_after) == 1
            assert sum("Bravo-222" in body for body in bodies_after) == 1
        finally:
            stop_services(services)


def test_two_executes_in_one_turn_keep_both_files() -> None:
    """The exact realworld shape: one turn executes two different files
    back-to-back. The NEXT turn's rendered context must contain both."""
    import json as _json

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        a = tmp / "a.txt"
        b = tmp / "b.txt"
        a.write_text("Alpha-111\n", encoding="utf-8")
        b.write_text("Bravo-222\n", encoding="utf-8")
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "read_from_file")
            result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": "read_from_file", "params": {},
            }), "open")
            batch = _json.dumps([
                {"command": "execute", "app_id": "read_from_file",
                 "action": {"filePath": str(a)}},
                {"command": "execute", "app_id": "read_from_file",
                 "action": {"filePath": str(b)}},
            ])
            results = dispatch(services, agent_id, batch)
            context = results[-1].get("content", "")
            assert "Alpha-111" in context, context
            assert "Bravo-222" in context, context
        finally:
            stop_services(services)


def test_execute_without_open_opens_the_files_tab() -> None:
    """Execute with no prior open still lands the content in a persisted
    tab (the documented _open_tabs contract), not only in-turn."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        target = tmp / "solo.txt"
        target.write_text("Solo-333\n", encoding="utf-8")
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "read_from_file")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "read_from_file",
                "action": {"filePath": str(target)},
            }), "execute")
            assert executed["success"] is True
            bodies = _tab_bodies(_read_tabs(services, agent_id))
            assert any("Solo-333" in body for body in bodies), bodies
        finally:
            stop_services(services)