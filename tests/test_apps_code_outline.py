"""code_outline: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
execute a real AST outline, and confirm the result flows back through _dispatch
exactly as a human would drive `python main.py -s`. The source file is a tiny
inline fixture built into tmp_path (no external files).
"""

from __future__ import annotations

from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("code_outline") == []


def test_open_execute_outlines_symbols(tmp_path: Path) -> None:
    mod = tmp_path / "mod.py"
    mod.write_text("def alpha(x, y=1):\n    return x\n\nclass Beta:\n    pass\n")

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "code_outline")

        # open a tab (protocol loop step). The open interface only shows the
        # pending request; the outline appears on the execute result.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "code_outline",
            "params": {"mode": "outline", "path": str(mod)},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "code_outline"
        # KNOWN BASELINE: the open interface carries only tab metadata — no
        # outline symbols leak here. Structural, not wording.
        assert set(opened) == {"app_id", "interface", "status", "tab_id"}

        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "code_outline",
            "action": {"mode": "outline", "path": str(mod)},
        }), "execute")
        assert executed["success"] is True
        assert executed["mode"] == "outline"
        assert [s["name"] for s in executed["symbols"]] == ["alpha", "Beta"]
    finally:
        stop_services(services)


def test_missing_path_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "code_outline")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "code_outline",
            "action": {"mode": "outline"},
        }), "execute")
        assert executed["success"] is False
        assert "path" in executed["error"]
    finally:
        stop_services(services)
