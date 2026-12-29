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


def test_one_megabyte_file_is_scanned(tmp_path: Path) -> None:
    """E8b: a 1 MB legitimate text file must not be skipped by the per-file cap.

    The file cap used to be 512 KB while the whole-scan budget was 8 MB, so a
    1 MB file yielded 0 matches with truncated=True.  Needle sits past the old
    cap so only the raised default can find it.
    """
    work = tmp_path / "work"
    work.mkdir()
    line = "line {i:05d}: " + ("x" * 60) + "\n"
    body = "".join(line.format(i=i) for i in range(14_000))  # ~1 MB
    needle = "NEEDLE-TOKEN the answer is 4242\n"
    (work / "big.txt").write_text(body[:900_000] + needle + body[900_000:])

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "code_grep")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "code_grep",
            "action": {"query": "NEEDLE-TOKEN", "path": str(work)},
        }), "execute")
        assert executed["success"] is True
        assert executed["match_count"] == 1
        assert executed["matches"][0]["path"] == "big.txt"
    finally:
        stop_services(services)


def test_over_cap_file_is_skipped_and_flagged(tmp_path: Path) -> None:
    """The raised cap is still a ceiling: an over-cap file is skipped, not read."""
    work = tmp_path / "work"
    work.mkdir()
    (work / "small.txt").write_text("needle here\n")
    (work / "huge.txt").write_text("needle\n" + "x" * (8 * 1024 * 1024))

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "code_grep")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "code_grep",
            "action": {"query": "needle", "path": str(work)},
        }), "execute")
        assert executed["success"] is True
        assert executed["match_count"] == 1
        assert executed["truncated"] is True
    finally:
        stop_services(services)


def test_interface_shows_up_to_200_matches_and_accurate_cap_hint() -> None:
    """Q36: code_grep tab must not hide matches #9..#200 behind an 8-row slice."""
    from apps.code_grep.handler import generate_code_grep_interface
    matches = [{"path": "events.log", "line": i, "text": f"TARGET_EVENT seq={i:03d}"} for i in range(1, 206)]
    matches[198]["text"] = "TARGET_EVENT seq=199 CODE=COBALT-303"
    rendered = generate_code_grep_interface({"result": {
        "success": True, "query": "TARGET_EVENT", "match_count": 205, "files_scanned": 1, "matches": matches,
    }})
    assert "CODE=COBALT-303" in rendered
    assert "5 more matches hidden by tab display cap" in rendered
    assert "raise max_matches" not in rendered
