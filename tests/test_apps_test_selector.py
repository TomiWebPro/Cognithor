"""test_selector: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, map a tiny inline changed source to its test, and confirm the result flows
back through _dispatch exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_SOURCE = "def compute(x):\n    return x + 1\n"
_TEST = "from defs import compute\n\n\ndef test_compute():\n    assert compute(1) == 2\n"


def test_manifest_valid() -> None:
    assert check_manifest("test_selector") == []


def test_open_execute_and_maps_tests(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    (work / "defs.py").write_text(_SOURCE)
    (work / "test_defs.py").write_text(_TEST)

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "test_selector")

        # open a tab (protocol loop step) — observe status/app_id only; the
        # interface shows "Not executed yet" until execute runs.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "test_selector",
            "params": {"op": "map", "paths": ["defs.py"], "working_dir": str(work)},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "test_selector"

        # real execute through the simulator path
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "test_selector",
            "action": {"op": "map", "paths": ["defs.py"], "working_dir": str(work)},
        }), "execute")
        assert executed["success"] is True
        assert executed["op"] == "map"
        assert executed["source_count"] == 1
        assert executed["test_count"] == 1
        assert executed["test_paths"] == ["test_defs.py"]
        assert "test_defs.py" in executed["command_hint"]
        assert executed["unmapped_sources"] == []
        assert executed["truncated"] is False
    finally:
        stop_services(services)


def test_no_paths_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "test_selector")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "test_selector",
            "action": {"op": "map", "working_dir": str(tmp_path)},
        }), "execute")
        assert executed["success"] is False
        assert "paths" in executed["error"]
    finally:
        stop_services(services)
