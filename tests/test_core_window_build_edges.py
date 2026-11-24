"""core/context window-build edges: no-handler fallback and stale-tab repair.

``AppTabManager._generate_interface`` has a fallback that builds a tab section
from the app registry record when no handler is registered, but every sibling
window smoke registers a handler, so that branch was never entered. Likewise
``ensure_persistent_tabs`` repairs stale params on an already-present system
tab, yet the sibling smoke only checks creation and idempotence.

A human driving the simulator can hit both: an installed app whose handler was
not loaded still shows a usable tab, and a system tab persisted by an older
session must converge to the current agent state on the next context build.

Observations are state we control — the app id/label present in the assembled
context and stored params — never the wording of a rendered interface.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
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


def test_no_handler_tab_still_renders_from_registry_record() -> None:
    """An app with no registered handler still gets a tab in the world."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            mgr._handlers.pop(APP, None)  # simulate a handler that failed to load

            tab_id, interface = mgr.open_app(
                aid, APP, tab_label="Fallback", params={"path": str(tmp)})
            assert tab_id
            assert APP in interface
            assert "Fallback" in interface

            context = mgr.get_agent_context(
                aid, notes_manager=services.get("notes_manager"))
            assert APP in context
            assert "Fallback" in context
            # An ephemeral tab keeps its render in the per-turn cache, not in
            # the DB (issue #075) — the assembled world is the observation.
        finally:
            stop_services(services)


@pytest.mark.parametrize("app_id", [
    "__list_apps__", "__notes__", "__diary__", "__time__",
])
def test_stale_system_tab_owner_is_repaired(app_id: str) -> None:
    """A persisted system tab with a stale agent_id converges on context build."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            # open_app always stamps the trusted acting agent_id (issue #146),
            # so a stale ownership value can only come from an older persisted
            # session — write that row directly to reproduce it.
            tab_id = mgr._ensure_unique_tab_id()
            services["svc"].execute(
                """INSERT INTO agent_open_apps
                   (id, agent_id, app_id, tab_label, params, interface_text,
                    is_persistent, opened_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 1, datetime('now'), datetime('now'))""",
                (tab_id, aid, app_id, None, '{"agent_id": "stale"}', "old"),
            )
            assert json.loads(mgr.get_open_app(tab_id, agent_id=aid).params) == {
                "agent_id": "stale"}

            mgr.ensure_persistent_tabs(aid, max_past_actions=15)

            repaired = json.loads(mgr.get_open_app(tab_id, agent_id=aid).params)
            assert repaired["agent_id"] == aid
        finally:
            stop_services(services)


def test_stale_past_actions_params_are_repaired() -> None:
    """The __past_actions__ tab converges to the live cap/permission flags."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            tab_id, _ = mgr.open_app(
                aid, "__past_actions__", is_persistent=True,
                params={"agent_id": aid, "max_past_actions": 1,
                        "agent_can_change_max_past_actions": False},
            )
            mgr.ensure_persistent_tabs(
                aid, max_past_actions=42, agent_can_change_max_past_actions=True)

            params = json.loads(mgr.get_open_app(tab_id, agent_id=aid).params)
            assert params["max_past_actions"] == 42
            assert params["agent_can_change_max_past_actions"] is True
        finally:
            stop_services(services)
