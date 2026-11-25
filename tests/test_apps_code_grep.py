"""code_grep: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
execute a real literal content search, and confirm the result flows back through
_dispatch exactly as a human would drive `python main.py -s`. The source files
are tiny inline fixtures built into tmp_path (no external files).
"""

from __future__ import annotations

from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("code_grep") == []


def test_open_execute_finds_matches(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    (work / "a.py").write_text("needle_value = 1\n")
    (work / "b.py").write_text("other_value = 2\n")

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "code_grep")

        # open a tab (protocol loop step). The open interface only shows the
        # pending request; matches appear on the execute result.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "code_grep",
            "params": {"query": "needle_value", "path": str(work)},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "code_grep"
        # KNOWN BASELINE: the open interface carries only tab metadata — no
        # matches leak here. Structural, not wording.
        assert set(opened) == {"app_id", "interface", "status", "tab_id"}

        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "code_grep",
            "action": {
                "query": "needle_value",
                "path": str(work),
                "file_glob": "*.py",
            },
        }), "execute")
        assert executed["success"] is True
        assert executed["match_count"] == 1
        assert executed["matches"][0]["path"] == "a.py"
        assert executed["matches"][0]["line"] == 1
    finally:
        stop_services(services)


def test_missing_query_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "code_grep")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "code_grep",
            "action": {},
        }), "execute")
        assert executed["success"] is False
        assert "query" in executed["error"]
    finally:
        stop_services(services)
