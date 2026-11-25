"""change_impact: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
execute a real pre-edit impact briefing, and confirm the result flows back
through _dispatch exactly as a human would drive `python main.py -s`. The source
files are tiny inline fixtures built into tmp_path (no external files).
"""

from __future__ import annotations

from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("change_impact") == []


def test_open_execute_reports_impact(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    (work / "mod.py").write_text("def target_fn(a, b=2):\n    return a + b\n")
    (work / "caller.py").write_text(
        "from mod import target_fn\n\nresult = target_fn(1)\n"
    )

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "change_impact")

        # open a tab (protocol loop step). The open interface only shows the
        # pending request; the briefing appears on the execute result.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "change_impact",
            "params": {"target": "target_fn", "working_dir": str(work)},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "change_impact"
        # KNOWN BASELINE: the open interface carries only tab metadata — no
        # impact briefing leaks here. Structural, not wording.
        assert set(opened) == {"app_id", "interface", "status", "tab_id"}

        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "change_impact",
            "action": {
                "target": "target_fn",
                "working_dir": str(work),
                "paths": "*.py",
            },
        }), "execute")
        assert executed["success"] is True
        assert executed["definition"]["file"] == "mod.py"
        assert executed["ref_count"] >= 1
        assert executed["risk"] in ("low", "medium", "high")
    finally:
        stop_services(services)


def test_missing_target_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "change_impact")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "change_impact",
            "action": {},
        }), "execute")
        assert executed["success"] is False
        assert "target" in executed["error"]
    finally:
        stop_services(services)
