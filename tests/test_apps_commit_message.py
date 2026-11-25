"""commit_message: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, then draft a message from a real unified diff through _dispatch exactly
as a human would drive `python main.py -s`. The open interface only shows the
pending request; the message appears on execute, so assertions on it live there.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

APP = "commit_message"
DIFF = (
    "diff --git a/lib.py b/lib.py\n"
    "--- a/lib.py\n"
    "+++ b/lib.py\n"
    "@@ -1,2 +1,3 @@\n"
    " def f():\n"
    "-    return 1\n"
    "+    return 2\n"
    "+    # note\n"
)


def test_manifest_valid() -> None:
    assert check_manifest(APP) == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "action": {"text": DIFF},
            }), "execute")
            assert executed["success"] is True
            assert executed["ready"] is True
            assert executed["message"].startswith("fix:")
            assert len(executed["files_changed"]) == 1
        finally:
            stop_services(services)


def test_no_diff_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "action": {"text": ""},
            }), "execute")
            assert executed["success"] is False
            assert "no input" in executed["error"]
        finally:
            stop_services(services)
