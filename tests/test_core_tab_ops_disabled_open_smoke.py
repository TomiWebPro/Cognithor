"""Installed-but-DISABLED app open is a shared choke point (runner vs simulator).

``AppTabManager.open_app`` (core/app/app_manager.py:378-381) enforces the
per-agent install/enable policy for every caller. The sibling tab smokes cover
the *uninstalled* case; this one closes the remaining disabled case and confirms
both paths leave identical observable state: no tab, one assistant error
outcome. Per the testing rules we compare state, never error wording.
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


def _assistant_outcome_keys(services: dict, agent_id: str) -> list[set]:
    keys = []
    for row in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if row.role == "assistant":
            try:
                keys.append(set(json.loads(row.content)))
            except (ValueError, TypeError):
                keys.append({"raw"})
    return keys


def test_disabled_app_open_leaves_no_tab_on_both_paths() -> None:
    """A disabled-but-installed app opens nothing on either path, identically."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"disabled-open-{path}").agent_id
                install_app(services, aid, APP)
                services["agent_app_mgr"].disable_app(aid, APP)
                assert services["agent_app_mgr"].get_agent_app(aid, APP).is_enabled is False

                _drive(services, aid, path, {
                    "command": "open", "app_id": APP, "params": {"path": str(tmp)},
                })

                tabs = _non_persistent_tabs(services, aid)
                outcomes = _assistant_outcome_keys(services, aid)
                assert tabs == []
                assert outcomes == [{"error"}]
                observed[path] = (len(tabs), outcomes)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


def test_re_enable_restores_open_on_both_paths() -> None:
    """The rejection is policy-driven: re-enabling the app lets the same open through."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"reopen-{path}").agent_id
                install_app(services, aid, APP)
                mgr = services["agent_app_mgr"]
                mgr.disable_app(aid, APP)
                _drive(services, aid, path, {
                    "command": "open", "app_id": APP, "params": {"path": str(tmp)},
                })
                assert _non_persistent_tabs(services, aid) == []

                mgr.enable_app(aid, APP)
                _drive(services, aid, path, {
                    "command": "open", "app_id": APP, "params": {"path": str(tmp)},
                })
                tabs = _non_persistent_tabs(services, aid)
                assert len(tabs) == 1
                assert tabs[0].app_id == APP
        finally:
            stop_services(services)
