"""core/app/app_manager.py tab ops: self-referential list params.

The cycle-safe persistence helper (app_manager.py:94-126) is reached from both
``open_app`` and ``update_tab_params``. Sibling smokes pin the *dict* self-cycle
(issue #097); the list/tuple/set branch (app_manager.py:117) has no coverage. A
handler can emit a tab spec whose params contain a self-referential list, and a
human driving it through either dispatch path must not lose the turn to a
``ValueError: Circular reference detected``.

Observations are stored param structure — the cycle marker and the tab set —
never rendered wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, result_of, stop_services
from core.app.app_manager import AppHandler, _CIRCULAR_REF_MARKER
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


def _cyclic() -> list:
    loop = ["value"]
    loop.append(loop)
    return loop


def _stored(services: dict, aid: str, tab_id: str) -> dict:
    rec = services["app_tab_mgr"].get_open_app(tab_id, agent_id=aid)
    assert rec is not None
    return json.loads(rec.params)


def test_open_app_persists_a_self_referential_list_bounded() -> None:
    """open_app breaks a list cycle instead of aborting the tab creation."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            tab_id, _ = services["app_tab_mgr"].open_app(
                aid, APP, tab_label="cycle", params={"loop": _cyclic()})
            stored = _stored(services, aid, tab_id)
            assert stored["loop"] == ["value", _CIRCULAR_REF_MARKER]
            assert services["app_tab_mgr"].get_agent_context(
                aid, notes_manager=services["notes_manager"])
        finally:
            stop_services(services)


def test_update_tab_params_persists_a_self_referential_list_bounded() -> None:
    """The merge path applies the same cycle guard as open_app."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            tab_id, _ = services["app_tab_mgr"].open_app(aid, APP)
            services["app_tab_mgr"].update_tab_params(
                tab_id, {"loop": _cyclic()}, agent_id=aid)
            stored = _stored(services, aid, tab_id)
            assert stored["loop"] == ["value", _CIRCULAR_REF_MARKER]
        finally:
            stop_services(services)


class _CycleHandler(AppHandler):
    def generate_interface(self, params, tab_label=None):
        return "[cycle] ready"

    def execute(self, params: dict) -> dict:
        return {
            "success": True, "app_id": APP,
            "_open_tabs": [{"app_id": APP, "tab_label": "cycle",
                            "params": {"loop": _cyclic()}}],
        }


def test_both_dispatch_paths_persist_the_same_cycle_marker() -> None:
    """An app-emitted cyclic tab spec converges on both dispatch paths."""
    snapshots = {}
    crashed = {}
    for path in ("sim", "run"):
        with tempfile.TemporaryDirectory() as tmp:
            root = logging.getLogger()
            saved = root.handlers[:]
            services, aid = make_services(Path(tmp))
            try:
                install_app(services, aid, APP)
                services["app_tab_mgr"].register_handler(APP, _CycleHandler())
                payload = {"command": "execute", "app_id": APP, "action": {}}
                if path == "sim":
                    result_of(dispatch(services, aid, payload), "execute")
                else:
                    agent = services["agent_mgr"].get_agent(aid)
                    AgentRunner(
                        app_tab_mgr=services["app_tab_mgr"],
                        endpoint_mgr=None,
                        agent_mgr=services["agent_mgr"],
                        past_actions_svc=services.get("past_actions_svc"),
                        notes_manager=services.get("notes_manager"),
                        diary_svc=services.get("diary_svc"),
                        alarm_svc=services.get("alarm_svc"),
                        agent_app_mgr=services.get("agent_app_mgr"),
                        time_svc=services.get("time_svc"),
                    )._handle_commands_in_order(json.dumps(payload), agent, aid)
                tabs = [t for t in services["app_tab_mgr"].list_open_apps(aid)
                        if t.app_id == APP]
                assert len(tabs) == 1
                snapshots[path] = _stored(services, aid, tabs[0].id)
                crashed[path] = None
            except Exception as exc:
                snapshots[path], crashed[path] = None, type(exc).__name__
            finally:
                stop_services(services)
                root.handlers = saved
    assert crashed == {"sim": None, "run": None}
    # agent_id is a per-test id (state we set), so compare only the cyclic value.
    assert snapshots["sim"]["loop"] == snapshots["run"]["loop"]
    assert snapshots["run"]["loop"] == ["value", _CIRCULAR_REF_MARKER]
