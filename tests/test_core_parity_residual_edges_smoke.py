"""Smoke: three adjacency edges left open by the runner/_dispatch parity smokes.

agent.md makes the simulator the contract: a command driven through
``_dispatch`` and ``AgentRunner._handle_commands_in_order`` must leave the same
observable state. Sibling files already pin clamp/missing-time, slashes and
note/diary coercion; this one covers three untested edges:

* a malformed ``wait_until`` time (both paths must record one clean error and
  no wait),
* ``execute`` taking the action from ``params`` when ``action`` is omitted,
  observed through the file the app actually writes, and
* a ``close`` command with no ``tab_id`` (both paths record the same error).

Observations are stored files and parsed assistant past actions, never
rendered wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, result_of, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

APP = "write_to_file"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see siblings)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,  # these commands never call the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, aid: str, path: str, payload: dict):
    if path == "sim":
        return dispatch(services, aid, payload)
    agent = services["agent_mgr"].get_agent(aid)
    _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)
    return None


def _assistant_outcomes(services: dict, aid: str) -> list[dict]:
    """Parsed assistant past actions (user rows are path-specific noise)."""
    outcomes = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            outcomes.append(json.loads(row.content))
        except (ValueError, TypeError):
            outcomes.append(row.content)
    return outcomes


def test_malformed_wait_until_time_same_recorded_error() -> None:
    """A non-ISO time records exactly one assistant error on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"bad-wait-until-{path}"
                ).agent_id
                results = _drive(services, aid, path, {
                    "command": "wait_until", "time": "not-a-date",
                })
                if path == "sim":
                    errors = [r["data"] for r in results if r.get("type") == "error"]
                    assert len(errors) == 1
                observed[path] = _assistant_outcomes(services, aid)
            assert observed["sim"] == observed["run"]
            assert len(observed["run"]) == 1
            assert "error" in observed["run"][0]
        finally:
            stop_services(services)


def test_execute_params_without_action_same_written_state() -> None:
    """``params`` is a valid substitute for ``action`` on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, _ = make_services(tmp)
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"params-exec-{path}").agent_id
                install_app(services, aid, APP)
                target = tmp / f"written-{path}.txt"
                results = _drive(services, aid, path, {
                    "command": "execute", "app_id": APP,
                    "params": {"filePath": str(target), "content": "hello"},
                })
                if path == "sim":
                    assert result_of(results, "execute")["success"] is True
                success = [o for o in _assistant_outcomes(services, aid) if "success" in o]
                observed[path] = (target.read_text(), len(success), success[0]["success"])
            assert observed["sim"] == observed["run"] == ("hello", 1, True)
        finally:
            stop_services(services)


def test_close_without_tab_id_same_recorded_error() -> None:
    """A bare close command records the same error on both paths, no tab change."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"no-tab-id-{path}").agent_id
                _drive(services, aid, path, {"command": "close"})
                observed[path] = _assistant_outcomes(services, aid)
            assert observed["sim"] == observed["run"]
            assert len(observed["run"]) == 1
            assert "error" in observed["run"][0]
        finally:
            stop_services(services)
