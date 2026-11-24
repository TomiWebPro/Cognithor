"""Leading-slash + alias command names must reach the same tab state.

The sibling parity files cover a bare leading slash (``/open``) and the
``open_app``/``close_tab`` aliases separately. A model often writes both at
once (``///open_app``), and ``normalize_command`` is the single helper both
``_dispatch`` and ``AgentRunner`` funnel through. This smoke proves the
combined form — including bare-key JSON shorthand — lands on the same
open/close tab state on both paths.

Compare only owned non-persistent tab app_ids/params, never interface wording.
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
        endpoint_mgr=None,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, agent_id: str, path: str, payload) -> None:
    if path == "sim":
        dispatch(services, agent_id, payload)
    else:
        agent = services["agent_mgr"].get_agent(agent_id)
        raw = payload if isinstance(payload, str) else json.dumps(payload)
        _runner(services)._handle_commands_in_order(raw, agent, agent_id)


def _app_tabs(services: dict, agent_id: str) -> list[str]:
    return [t.app_id for t in services["app_tab_mgr"].list_open_apps(agent_id)
            if not t.is_persistent]


def _observed(services: dict, path: str, open_payload) -> tuple[list[str], list[str], int]:
    aid = services["agent_mgr"].create_agent(name=f"slash-alias-{path}").agent_id
    install_app(services, aid, APP)

    _drive(services, aid, path, open_payload)
    opened = _app_tabs(services, aid)
    tab = next(t for t in services["app_tab_mgr"].list_open_apps(agent_id=aid)
               if t.app_id == APP and not t.is_persistent)

    _drive(services, aid, path, {"command": "///close_tab", "tab_id": tab.id})
    closed = _app_tabs(services, aid)

    params = json.loads(tab.params or "{}")
    return opened, closed, params["agent_id"] == aid


def test_slash_plus_alias_open_and_close_same_tab_state() -> None:
    """``///open_app`` + ``///close_tab`` drive identical tab state on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            payload = {
                "command": "///open_app", "app_id": APP,
                "params": {"path": str(tmp)},
            }
            observed = {path: _observed(services, path, payload)
                        for path in ("sim", "run")}
            assert observed["sim"] == observed["run"]
            assert observed["run"] == ([APP], [], True)
        finally:
            stop_services(services)


def test_bare_key_slash_plus_alias_open_same_tab_state() -> None:
    """Bare-key JSON plus slash and alias together still open the same tab."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            raw = (
                '{command: "///open_app", app_id: "' + APP + '", '
                'params: {"path": "' + str(tmp) + '"}}'
            )
            observed = {path: _observed(services, path, raw)
                        for path in ("sim", "run")}
            assert observed["sim"] == observed["run"]
            assert observed["run"][0] == [APP]
        finally:
            stop_services(services)
