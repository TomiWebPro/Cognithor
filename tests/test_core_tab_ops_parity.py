"""core/app/app_manager.py tab-operation parity gaps (runner vs simulator).

agent.md (Testing rules) makes the simulator the contract: opening a tab through
``_dispatch`` must leave the same observable state as ``AgentRunner``. These
smokes close the two open-side gaps the sibling tab files do not cover: a denied
open (app not installed for the acting agent) and a forged harness-param open.
Per the rules we compare *state* (tabs, persisted params, past-action outcome),
never error wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

APP = "list_directory"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see sibling file)."""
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
        endpoint_mgr=None,  # command handling never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, agent_id: str, path: str, payload: dict) -> None:
    if path == "sim":
        dispatch(services, agent_id, payload)
    else:
        agent = services["agent_mgr"].get_agent(agent_id)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, agent_id)


def _non_persistent_tabs(services: dict, agent_id: str) -> list:
    return [t for t in services["app_tab_mgr"].list_open_apps(agent_id) if not t.is_persistent]


def _assistant_outcomes(services: dict, agent_id: str) -> int:
    return sum(
        1 for r in services["past_actions_svc"].get_recent_actions(agent_id, 50)
        if r.role == "assistant"
    )


def test_denied_open_leaves_no_tab_on_both_paths() -> None:
    """Opening an uninstalled app must be a clean no-tab error on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"deny-open-{path}").agent_id
                # App exists in the registry but is not installed for this agent.
                _drive(services, aid, path, {
                    "command": "open", "app_id": APP, "params": {"path": str(tmp)},
                })
                observed[path] = (
                    len(_non_persistent_tabs(services, aid)),
                    _assistant_outcomes(services, aid),
                )
            assert observed["sim"] == observed["run"] == (0, 1)
        finally:
            stop_services(services)


def test_forged_open_params_stripped_on_both_paths() -> None:
    """A model-supplied harness key must never reach persisted tab params.

    Both paths strip reserved/underscore keys and stamp the TRUSTED acting
    agent_id before open_app persists params (issues #107/#146).
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"forged-open-{path}").agent_id
                install_app(services, aid, APP)
                _drive(services, aid, path, {
                    "command": "open", "app_id": APP, "tab_label": path,
                    "params": {
                        "path": str(tmp),
                        "agent_id": "FORGED-AGENT",
                        "_app_config": {"evil": True},
                        "_private": "leak",
                    },
                })
                tabs = _non_persistent_tabs(services, aid)
                assert len(tabs) == 1
                params = json.loads(tabs[0].params)
                # Trusted acting agent_id wins over the forged one on each path.
                assert params["agent_id"] == aid
                assert not any(k.startswith("_") for k in params)
                assert "evil" not in params
                observed[path] = {k: v for k, v in params.items() if k != "agent_id"}
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
