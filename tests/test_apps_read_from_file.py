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


def test_line_range_selects_section() -> None:
    """Agent chooses the section by lines (code navigation), not blind paging."""
    from apps.read_from_file.handler import execute_read_file

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        target = tmp / "code.py"
        target.write_text("".join(f"line {i}\n" for i in range(1, 11)), encoding="utf-8")
        config = {"fs_allow_roots": [str(tmp)]}

        result = execute_read_file(
            str(target), app_config=config, start_line=3, end_line=4,
        )
        assert result["success"] is True
        assert result["content"] == "line 3\nline 4\n"
        assert result["window_start_line"] == 3
        assert result["window_end_line"] == 4
        assert result["line_count"] == 10

        bad = execute_read_file(
            str(target), app_config=config, start_line=5, end_line=2,
        )
        assert bad["success"] is False
        assert "end_line" in bad["error"]


def test_huge_file_gate_outline_and_bypasses() -> None:
    """A huge file is not loaded blind: the gate returns counts + outline
    and asks for a line range or confirm_large; either bypass then works."""
    from apps.read_from_file.handler import execute_read_file

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        target = tmp / "huge.py"
        lines = ["filler line of code here\n"] * 20_000
        lines[14_999] = "def important_thing():\n"
        target.write_text("".join(lines), encoding="utf-8")
        assert target.stat().st_size > 256 * 1024
        config = {"fs_allow_roots": [str(tmp)]}

        gated = execute_read_file(str(target), app_config=config)
        assert gated["success"] is False
        assert gated["requires_confirmation"] is True
        assert gated["line_count"] == 20_000
        assert gated["outline"] == [{"line": 15_000, "text": "def important_thing():"}]
        assert "confirm_large" in gated["error"]
        assert "start_line" in gated["error"]

        ranged = execute_read_file(
            str(target), app_config=config, start_line=15_000, end_line=15_000,
        )
        assert ranged["success"] is True
        assert ranged["content"] == "def important_thing():\n"
        assert ranged["window_start_line"] == 15_000

        confirmed = execute_read_file(str(target), app_config=config, confirm_large=True)
        assert confirmed["success"] is True
        # Default window is now the whole file up to the 512k cap: this
        # ~500KB file loads entirely once confirmed.
        assert confirmed["truncated"] is False
        assert confirmed["content"].startswith("filler line")
        assert "def important_thing():" in confirmed["content"]


def test_huge_file_gate_through_dispatch() -> None:
    """End-to-end: simulator execute is gated, confirm_large=true then loads
    the file into its tab."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        target = tmp / "huge.txt"
        target.write_text("x" * 100 + "\n" + "y" * 300_000, encoding="utf-8")
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "read_from_file")
            gated = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "read_from_file",
                "action": {"filePath": str(target)},
            }), "execute")
            assert gated["success"] is False
            assert gated["requires_confirmation"] is True

            loaded = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "read_from_file",
                "action": {"filePath": str(target), "confirm_large": True},
            }), "execute")
            assert loaded["success"] is True
            bodies = _tab_bodies(_read_tabs(services, agent_id))
            assert any("xxx" in body for body in bodies), bodies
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


def test_env_override_default_max_content_chars(monkeypatch) -> None:
    """Q33: COGNITHOR_READ_DEFAULT_MAX_CHARS overrides the default read window without changing the hard cap."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        target = tmp / "big.txt"
        target.write_text("A" * 500 + "MIDDLE" + "B" * 500, encoding="utf-8")
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "read_from_file")
            monkeypatch.setenv("COGNITHOR_READ_DEFAULT_MAX_CHARS", "200")
            res = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "read_from_file",
                "action": {"filePath": str(target)},
            }), "execute")
            assert res["success"] is True
            assert res["truncated"] is True
            assert "MIDDLE" not in res["content"]
            monkeypatch.delenv("COGNITHOR_READ_DEFAULT_MAX_CHARS")
            res_full = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "read_from_file",
                "action": {"filePath": str(target)},
            }), "execute")
            assert res_full["success"] is True
            assert res_full["truncated"] is False
            assert "MIDDLE" in res_full["content"]
        finally:
            stop_services(services)