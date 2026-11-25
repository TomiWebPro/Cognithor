"""Smoke: AppTabManager type/spec edges on the open, close and params paths.

Sibling tab-op smokes cover valid ids, label caps, non-dict params and
malformed tab specs. This file drives the residual shape edges that are easy
to regress in the shared ``open_app``/``close_tab`` choke point: non-string
``app_id``/``tab_id`` on the two dispatch paths, non-bool ``persistent`` on
``set_tab_persistence``, and container-vs-scalar params in ``update_tab_params``.

For the dispatch edges, observations are whether a path crashed and the tab
count it left behind — both paths must agree. For the direct-manager edges,
observations are the stored persistence flag and stored params, never the
wording of a rendered interface.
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


def _drive(services: dict, aid: str, path: str, payload: dict):
    """Drive a tab command on one path; return (crashed, open-tab count)."""
    try:
        if path == "sim":
            dispatch(services, aid, payload)
        else:
            agent = services["agent_mgr"].get_agent(aid)
            _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)
    except Exception:
        crashed = True
    else:
        crashed = False
    tabs = services["app_tab_mgr"].list_open_apps(aid)
    return (crashed, len([t for t in tabs if not t.is_persistent]))


@pytest.mark.parametrize("app_id", [12345, [1, 2], {"a": 1}, None])
def test_nonstr_app_id_open_same_outcome(app_id) -> None:
    """A non-string open target fails (or is rejected) identically on both paths."""
    observed = {}
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"nappid-{path}").agent_id
                install_app(services, aid, APP)
                observed[path] = _drive(
                    services, aid, path,
                    {"command": "open", "app_id": app_id, "params": {"path": "/tmp"}})
            assert observed["sim"] == observed["run"]
            assert observed["run"][1] == 0  # no ephemeral tab opened either way
        finally:
            stop_services(services)


@pytest.mark.parametrize("tab_id", [0, 12345, [1, 2], {"a": 1}])
def test_nonstr_tab_id_close_same_outcome(tab_id) -> None:
    """A non-string close target fails (or is rejected) identically on both paths."""
    observed = {}
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"ntabid-{path}").agent_id
                install_app(services, aid, APP)
                services["app_tab_mgr"].open_app(
                    aid, APP, params={"path": "/tmp"})  # seed one ephemeral tab
                observed[path] = _drive(
                    services, aid, path,
                    {"command": "close", "tab_id": tab_id})
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


@pytest.mark.parametrize("persistent, expected", [
    (0, False), (1, True), ("0", False), ("1", True), (2, True),
])
def test_set_tab_persistence_int_coercion(persistent, expected) -> None:
    """The stored persistence flag is int(persistent) cast back to bool."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            tab_id, _ = services["app_tab_mgr"].open_app(
                aid, APP, params={"path": "/tmp"})
            services["app_tab_mgr"].set_tab_persistence(
                tab_id, persistent, agent_id=aid)
            rec = services["app_tab_mgr"].get_open_app(tab_id, agent_id=aid)
            assert bool(rec.is_persistent) is expected
        finally:
            stop_services(services)


def test_update_tab_params_pair_list_merges_scalar_list_rejected() -> None:
    """A pair-list merges as a mapping; a scalar list is rejected."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            tab_id, _ = services["app_tab_mgr"].open_app(
                aid, APP, params={"path": "/tmp", "keep": "yes"})
            mgr = services["app_tab_mgr"]

            mgr.update_tab_params(tab_id, [("path", "/new")], agent_id=aid)
            rec = mgr.get_open_app(tab_id, agent_id=aid)
            assert json.loads(rec.params)["path"] == "/new"
            assert json.loads(rec.params)["keep"] == "yes"

            with pytest.raises((TypeError, ValueError)):
                mgr.update_tab_params(tab_id, [1, 2], agent_id=aid)
        finally:
            stop_services(services)
