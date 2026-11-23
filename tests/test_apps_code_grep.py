"""code_grep: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, run a real literal search over a tiny inline fixture tree, and confirm
results flow back through _dispatch exactly as a human would drive
`python main.py -s`.
"""

from __future__ import annotations

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("code_grep") == []


def test_open_execute_and_matches(tmp_path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    (work / "alpha.py").write_text("def foo():\n    return 42\n")
    (work / "beta.txt").write_text("plain text\n")

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "code_grep")

        # open a tab (protocol loop step) — observe status/app_id only
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "code_grep",
            "params": {"query": "def foo", "path": str(work)},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "code_grep"

        # real execute through the simulator path
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "code_grep",
            "action": {"query": "def foo", "path": str(work)},
        }), "execute")
        assert executed["success"] is True
        assert executed["match_count"] == 1
        assert executed["files_scanned"] >= 1
        assert len(executed["matches"]) == 1
        assert executed["matches"][0]["path"].endswith("alpha.py")
        assert executed["matches"][0]["line"] == 1
    finally:
        stop_services(services)


def test_missing_query_fails_cleanly(tmp_path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "code_grep")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "code_grep",
            "action": {"path": str(tmp_path)},
        }), "execute")
        assert executed["success"] is False
        assert "query" in executed["error"]
    finally:
        stop_services(services)