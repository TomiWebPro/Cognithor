"""test_selector: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, map a changed source to a candidate test over a tiny inline tree, and
confirm results flow back through _dispatch as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("test_selector") == []


def test_open_and_execute() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "project"
        work.mkdir()
        (work / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        tests = work / "tests"
        tests.mkdir()
        (tests / "test_calc.py").write_text(
            "from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n"
        )

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "test_selector")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "test_selector",
                "params": {"paths": ["calc.py"], "working_dir": str(work)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "test_selector"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "test_selector",
                "action": {
                    "op": "map",
                    "paths": ["calc.py"],
                    "working_dir": str(work),
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "map"
            assert executed["source_count"] == 1
            assert executed["test_count"] >= 1
            assert "tests/test_calc.py" in executed["test_paths"]
            assert executed["unmapped_sources"] == []
            assert "pytest" in executed["command_hint"]
        finally:
            stop_services(services)


def test_no_paths_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "test_selector")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "test_selector",
                "action": {"op": "map", "working_dir": str(tmp)},
            }), "execute")
            assert executed["success"] is False
            assert "paths" in executed["error"]
        finally:
            stop_services(services)
