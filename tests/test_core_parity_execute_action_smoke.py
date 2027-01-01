"""Smoke: the execute action dict reaches handlers identically on both paths.

agent.md (Testing rules) makes the simulator the contract: ``_dispatch`` and
``AgentRunner._handle_commands_in_order`` must hand the *same* trusted action
to an app handler. Sibling smokes cover reserved-key stripping on the **open**
path and flat embedded commands; this file observes the two execute-side edges
that share the same fragile parsing/sanitizing code but had no cross-path guard:

* harness-owned keys in the action dict (``agent_id``, ``_app_config`` and any
  ``_``-prefixed key) must be stripped then re-stamped on both paths;
* a nested ``execute`` action embedded in free-form text, containing a ``}``
  and an escaped quote *inside a JSON string*, must be parsed into the same
  action on both paths (the shared brace/escape state machine in
  ``command_input.parse_json_block``).

Observations are the exact action dict a recording handler received — never a
result message or rendered interface. The trusted ``agent_id`` differs by
construction (one agent per path) and is normalized before comparing.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from core.agent.runner import AgentRunner
from core.app.app_manager import AppHandler
from log_service import DbLogHandler

APP = "list_directory"
# Both paths stamp whether the model named a tab itself; no payload here does.
STAMP = {"_tab_label_explicit": False}
FORGED_ACTION = {
    "path": "/tmp",
    "agent_id": "FORGED-AGENT",
    "_app_config": {"allowed_hosts": "evil.example"},
    "_hidden": "model-supplied",
    "_tab_label_explicit": True,
}
NESTED_TEXT = (
    'plan {"command":"execute","app_id":"list_directory",'
    '"action":{"path":"/tmp","note":"a } b \\"q\\""}} done'
)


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


class _RecordingHandler(AppHandler):
    """Capture the exact action dict the harness hands to ``execute``."""

    def __init__(self):
        self.actions: list[dict] = []

    def generate_interface(self, params, tab_label=None) -> str:
        return "[recording] ready"

    def execute(self, params: dict) -> dict:
        self.actions.append(dict(params))
        return {"success": True, "app_id": APP}


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, aid: str, path: str, payload) -> None:
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    if path == "sim":
        dispatch(services, aid, raw)
    else:
        _runner(services)._handle_commands_in_order(
            raw, services["agent_mgr"].get_agent(aid), aid)


def _captured_actions(services: dict, aid: str, path: str, payload) -> list[dict]:
    """Record the handler's action on one path, then normalize the trusted id."""
    recorder = _RecordingHandler()
    services["app_tab_mgr"].register_handler(APP, recorder)
    _drive(services, aid, path, payload)
    assert len(recorder.actions) == 1  # exactly one execute, on both paths
    action = dict(recorder.actions[0])
    assert action.get("agent_id") == aid  # trusted id stamped, never the forgery
    action.pop("agent_id")
    # Issue #449: the harness seeds per-install fs_allow_roots; the trusted
    # config must be present and the forged one must be gone on both paths.
    assert action.get("_app_config") != {"allowed_hosts": "evil.example"}
    action.pop("_app_config", None)
    return [action]


def test_forged_action_keys_stripped_identically_on_both_paths() -> None:
    """Neither path lets a model set harness-owned keys on an execute action."""
    payload = {"command": "execute", "app_id": APP, "action": FORGED_ACTION}
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"forged-action-{path}").agent_id
                install_app(services, aid, APP)
                observed[path] = _captured_actions(services, aid, path, payload)
            assert observed["sim"] == observed["run"]
            assert observed["run"] == [{"path": "/tmp", **STAMP}]
        finally:
            stop_services(services)


def test_nested_embedded_execute_action_same_on_both_paths() -> None:
    """A nested action with an escaped quote/brace parses to the same dict."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"nested-action-{path}").agent_id
                install_app(services, aid, APP)
                observed[path] = _captured_actions(services, aid, path, NESTED_TEXT)
            assert observed["sim"] == observed["run"]
            assert observed["run"] == [{"path": "/tmp", "note": 'a } b "q"', **STAMP}]
        finally:
            stop_services(services)
