"""Parity: open/close identify their target the same way on both paths.

agent.md (rule 3) makes the simulator the contract: ``_dispatch`` must accept
exactly what ``AgentRunner`` accepts. The simulator falls back to a bare
``_raw`` key when ``app_id`` (simulator.py:232) or ``tab_id``
(simulator.py:262) is absent; ``AgentRunner._do_open_app`` /
``_do_close_tab`` read only the named key (runner.py:779, runner.py:818).
A human rehearsing an ``open``/``close`` whose target arrives in ``_raw``
therefore changes tabs on the simulator path but not in production.

Observations are tab state (open app ids), never wording. The controls pin the
already-agreeing named-key forms; the two drift cases are non-strict xfails so
a symmetric fix flips them to XPASS (the established drift-guard convention).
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

APP_ID = "list_directory"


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


def _open_app_ids(services: dict, aid: str) -> list[str]:
    return [t.app_id for t in services["app_tab_mgr"].list_open_apps(aid)
            if not t.is_persistent]


def _agent_for(services: dict, name: str) -> str:
    aid = services["agent_mgr"].create_agent(name=name).agent_id
    install_app(services, aid, APP_ID)
    return aid


def test_open_by_named_app_id_same_tabs() -> None:
    """Control: the named ``app_id`` form agrees on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _agent_for(services, f"named-open-{path}")
                _drive(services, aid, path, {
                    "command": "open", "app_id": APP_ID, "params": {"path": tmp},
                })
                observed[path] = _open_app_ids(services, aid)
            assert observed["sim"] == observed["run"] == [APP_ID]
        finally:
            stop_services(services)


def test_close_by_named_tab_id_same_tabs() -> None:
    """Control: the named ``tab_id`` form agrees on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _agent_for(services, f"named-close-{path}")
                _drive(services, aid, path, {
                    "command": "open", "app_id": APP_ID, "params": {"path": tmp},
                })
                tab = next(t for t in services["app_tab_mgr"].list_open_apps(aid)
                           if t.app_id == APP_ID)
                _drive(services, aid, path, {"command": "close", "tab_id": tab.id})
                observed[path] = _open_app_ids(services, aid)
            assert observed["sim"] == observed["run"] == []
        finally:
            stop_services(services)


@pytest.mark.xfail(
    strict=False,
    reason=("simulator.py:232 accepts `_raw` as an open target fallback but "
            "runner.py:779 reads only `app_id`, so an `_raw`-only open creates "
            "a tab on the simulator path and none in production"),
)
def test_open_by_raw_fallback_same_tabs() -> None:
    """Both paths must agree when the open target arrives in ``_raw``."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _agent_for(services, f"raw-open-{path}")
                _drive(services, aid, path, {"command": "open", "_raw": APP_ID})
                observed[path] = _open_app_ids(services, aid)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


@pytest.mark.xfail(
    strict=False,
    reason=("simulator.py:262 accepts `_raw` as a close target fallback but "
            "runner.py:818 reads only `tab_id`, so an `_raw`-only close removes "
            "a tab on the simulator path but leaves it open in production"),
)
def test_close_by_raw_fallback_same_tabs() -> None:
    """Both paths must agree when the close target arrives in ``_raw``."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _agent_for(services, f"raw-close-{path}")
                _drive(services, aid, path, {
                    "command": "open", "app_id": APP_ID, "params": {"path": tmp},
                })
                tab = next(t for t in services["app_tab_mgr"].list_open_apps(aid)
                           if t.app_id == APP_ID)
                _drive(services, aid, path, {"command": "close", "_raw": tab.id})
                observed[path] = _open_app_ids(services, aid)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
