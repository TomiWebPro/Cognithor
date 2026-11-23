"""change_impact: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, brief a tiny inline call graph, and confirm the blast-radius result flows
back through _dispatch exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_TARGET = "process_order"
_DEFS = f"""def {_TARGET}(item, priority=1):
    return item
"""
_CALLER = f"""from defs import {_TARGET}


def run():
    return {_TARGET}("x")
"""
_TEST = f"""from defs import {_TARGET}


def test_process_order():
    assert {_TARGET}("x") == "x"
"""


def test_manifest_valid() -> None:
    assert check_manifest("change_impact") == []


def test_open_execute_and_briefs_impact(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    (work / "defs.py").write_text(_DEFS)
    (work / "caller.py").write_text(_CALLER)
    (work / "test_defs.py").write_text(_TEST)

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "change_impact")

        # open a tab (protocol loop step) — observe status/app_id only; the
        # interface shows "Not executed yet" until execute runs.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "change_impact",
            "params": {"target": _TARGET, "paths": "*.py", "working_dir": str(work)},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "change_impact"

        # real execute through the simulator path
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "change_impact",
            "action": {
                "target": _TARGET,
                "kind": "symbol",
                "paths": "*.py",
                "working_dir": str(work),
            },
        }), "execute")
        assert executed["success"] is True
        assert executed["target"] == _TARGET
        definition = executed["definition"]
        assert definition["file"] == "defs.py"
        assert definition["kind"] == "function"
        assert executed["ref_count"] > 0
        assert executed["importer_count"] > 0
        assert executed["test_count"] > 0
        assert executed["risk"] in {"high", "medium", "low"}
        assert executed["audit_params"]["func"] == _TARGET
        assert executed["focus_hint"]["file"].endswith("defs.py")
    finally:
        stop_services(services)


def test_empty_target_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "change_impact")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "change_impact",
            "action": {"target": "", "working_dir": str(tmp_path)},
        }), "execute")
        assert executed["success"] is False
        assert "target" in executed["error"]
    finally:
        stop_services(services)
