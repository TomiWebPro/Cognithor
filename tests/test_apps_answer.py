"""answer: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, then run a real seed stage through _dispatch exactly as a human would
drive `python main.py -s`. The open interface only shows the pending request;
stage state appears on execute, so assertions on claims/sources live there.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

APP = "answer"
VERDICTS = [{
    "name": "c1", "text": "sky is blue", "verdict": "supported",
    "citations": [{"source": "s1", "url": "http://example.test"}],
}]


def test_manifest_valid() -> None:
    assert check_manifest(APP) == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {"stage": "seed"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"stage": "seed", "title": "Sky", "verdicts_json": json.dumps(VERDICTS)},
            }), "execute")
            assert executed["success"] is True
            assert executed["stage"] == "seed"
            assert executed["ready"] is False
            assert len(executed["claims"]) == 1
            assert executed["claims"][0]["text"] == "sky is blue"
        finally:
            stop_services(services)


def test_unknown_stage_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "action": {"stage": "bogus"},
            }), "execute")
            assert executed["success"] is False
            assert "Unknown stage" in executed["error"]
        finally:
            stop_services(services)
