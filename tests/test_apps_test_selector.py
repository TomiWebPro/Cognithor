"""test_selector: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
execute a real change-to-test mapping, and confirm the result flows back through
_dispatch exactly as a human would drive `python main.py -s`. The source and
test files are tiny inline fixtures built into tmp_path (no external files).
"""

from __future__ import annotations

from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("test_selector") == []


def test_open_execute_maps_source_to_test(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    (work / "mod.py").write_text("def helper():\n    return 1\n")
    (work / "test_mod.py").write_text("from mod import helper\n\ndef test_helper():\n    assert helper() == 1\n")

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "test_selector")

        # open a tab (protocol loop step). The open interface only shows the
        # pending request; the mapping appears on the execute result.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "test_selector",
            "params": {"paths": ["mod.py"], "working_dir": str(work)},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "test_selector"
        # KNOWN BASELINE: the open interface carries only tab metadata — no
        # test mapping leaks here. Structural, not wording.
        assert set(opened) == {"app_id", "interface", "status", "tab_id"}

        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "test_selector",
            "action": {"paths": ["mod.py"], "working_dir": str(work)},
        }), "execute")
        assert executed["success"] is True
        assert executed["source_count"] == 1
        assert "test_mod.py" in executed["test_paths"]
        assert executed["test_count"] >= 1
        assert executed["command_hint"]
    finally:
        stop_services(services)


def test_missing_paths_fails_cleanly(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "test_selector")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "test_selector",
            "action": {"working_dir": str(work)},
        }), "execute")
        assert executed["success"] is False
        assert "paths" in executed["error"]
    finally:
        stop_services(services)
