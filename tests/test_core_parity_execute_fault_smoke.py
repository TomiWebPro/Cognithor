"""Smoke: execute-path error parity between the two dispatch paths.

agent.md (Testing rules) makes the simulator the contract: driving the same
``execute`` command through ``_dispatch`` and through
``AgentRunner._handle_commands_in_order`` must leave the same observable state.
Sibling smokes cover successful executes and note/diary/alarm inputs; this file
observes the three *error* exits that are easiest to let drift:

* a handler that raises (fault isolation — the turn must stay alive, the error
  must be bounded, and no tab operation from the failed result may be applied);
* an app that is not installed / not enabled for the agent;
* an app with no registered handler.

We compare stored state — past-action payloads, app provenance and the open-tab
set — never result wording. The runner's ``summary`` metadata on denied
executes is deliberately excluded: it is not rendered into the rebuilt world.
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
DENIED = f"App '{APP}' is not installed or not enabled for this agent"
NO_HANDLER = f"No handler registered for app: {APP}"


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


class _RaisingHandler(AppHandler):
    """Handler that faults before it could emit any tab operations."""

    def generate_interface(self, params, tab_label=None):
        return "[raising] ready"

    def execute(self, params):
        raise RuntimeError("kaboom")


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,  # _handle_commands_in_order never calls the LLM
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
    return _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def _assistant_payloads(services: dict, aid: str) -> list[dict]:
    """Parsed assistant past-action payloads (user rows are path-specific noise)."""
    out = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            out.append(json.loads(row.content))
        except (ValueError, TypeError):
            out.append({"raw": row.content})
    return out


def _tabs(services: dict, aid: str):
    return sorted((t.app_id, t.tab_label) for t in services["app_tab_mgr"].list_open_apps(aid)
                  if not t.is_persistent)


def test_handler_exception_same_error_state_and_no_tab_ops() -> None:
    """Both paths isolate a raising handler: bounded error, no tab mutation."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["app_tab_mgr"].register_handler(APP, _RaisingHandler())
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"fault-{path}").agent_id
                install_app(services, aid, APP)
                services["app_tab_mgr"].open_app(aid, APP, tab_label="before", params={"path": "/tmp"})
                before = _tabs(services, aid)
                payload = {"command": "execute", "app_id": APP, "action": {"path": "/tmp"}}
                _drive(services, aid, path, payload)
                after = _tabs(services, aid)
                outcomes = _assistant_payloads(services, aid)
                assert len(outcomes) == 1
                err = outcomes[0]
                assert err.get("success") is False
                assert err.get("app_id") == APP
                assert "kaboom" in str(err.get("error", ""))
                assert len(str(err.get("error", ""))) <= 300  # bounded in both paths
                assert before == after  # no tab ops applied from a failed result
                observed[path] = (outcomes, before, after)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


@pytest.mark.parametrize("installed,enabled,expected", [
    (False, False, DENIED),   # uninstalled
    (True, False, DENIED),    # installed but disabled
])
def test_denied_app_same_error_state(installed: bool, enabled: bool, expected: str) -> None:
    """A not-installed/not-enabled app records the same denial on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"denied-{path}").agent_id
                if installed:
                    install_app(services, aid, APP)
                    if not enabled:
                        services["agent_app_mgr"].disable_app(aid, APP)
                before = _tabs(services, aid)
                _drive(services, aid, path, {"command": "execute", "app_id": APP,
                                             "action": {"path": "/tmp"}})
                after = _tabs(services, aid)
                outcomes = _assistant_payloads(services, aid)
                assert len(outcomes) == 1 and outcomes[0].get("error") == expected
                assert before == after
                observed[path] = (outcomes, before, after)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


def test_no_handler_same_error_state() -> None:
    """Removing a registered handler yields the same error state on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"nohandler-{path}").agent_id
                install_app(services, aid, APP)
                services["app_tab_mgr"]._handlers.pop(APP, None)
                before = _tabs(services, aid)
                _drive(services, aid, path, {"command": "execute", "app_id": APP,
                                             "action": {"path": "/tmp"}})
                after = _tabs(services, aid)
                outcomes = _assistant_payloads(services, aid)
                assert len(outcomes) == 1 and outcomes[0].get("error") == NO_HANDLER
                assert before == after
                observed[path] = (outcomes, before, after)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
