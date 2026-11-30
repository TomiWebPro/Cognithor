"""The operator ``PATCH /tabs/{id}/persist`` silently reshapes the agent's world (#332).

``toggle_tab_persistence`` (``api_service/routers/apps_router.py:274-287``) calls
``AppTabManager.set_tab_persistence`` (``app_manager.py:1278-1290``): a bare SQL
``UPDATE agent_open_apps SET is_persistent = ?, updated_at = ?`` plus an interface
cache pop. It records no past action, offers no brace command, and has no simulator
path (``grep -rn set_tab_persistence sim_agent_service/`` returns nothing). Yet the
flip changes which tabs are closable (``app_manager.py:575-576`` injects the
``{close_tab:...}`` affordance only for non-persistent tabs; ``:730-731`` refuses to
close a persistent tab) and where the rendered text lives (``:683`` keeps it durably
for persistent tabs). Nothing in the rebuilt context explains the change.

COORDINATION.md:23 freezes ``api_service`` for builders and the issue's suggested fix
lives there, so this file only *observes* the shipped route/manager with recording
stand-ins — no real DB writes and no edits to forbidden paths. Observation smokes:
structural facts (bare UPDATE, no cause writer, no simulator command, close/durable
effects) and functional calls showing the route flips + refreshes but records nothing.
Pinned as a KNOWN BASELINE so a fix that emits a cause line / command flips these.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import tempfile
from pathlib import Path

import pytest

from api_service.routers.apps_router import toggle_tab_persistence
from app_check import ROOT, install_app, make_services, stop_services
from core.app.app_manager import AppTabManager
from log_service import DbLogHandler


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _py_files(*parts: str) -> list[Path]:
    return sorted((Path(ROOT).joinpath(*parts)).rglob("*.py"))


class _TabRecord:
    agent_id = "agent-332"


class _RecordingTabMgr:
    """Stand-in for the injected AppTabManager: captures every call."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def get_open_app(self, tab_id):
        return _TabRecord()

    def set_tab_persistence(self, tab_id, persistent, agent_id=None) -> None:
        self.calls.append(("set", tab_id, persistent, agent_id))

    def refresh_interface(self, tab_id, agent_id=None) -> None:
        self.calls.append(("refresh", tab_id, agent_id))

    def record_action(self, *args, **kwargs):  # what a fix would add
        self.calls.append(("record_action", args, kwargs))


def test_route_flips_and_refreshes_but_records_no_cause() -> None:
    """KNOWN BASELINE (#332): the route mutates world shape, emits no past action."""
    src = inspect.getsource(toggle_tab_persistence)
    assert "set_tab_persistence(" in src
    assert "refresh_interface(" in src
    assert "record_action" not in src
    assert "past_action" not in src

    mgr = _RecordingTabMgr()
    out = asyncio.run(
        toggle_tab_persistence("tab-332", {"persistent": False}, mgr, "operator")
    )
    assert out == {"tab_id": "tab-332", "is_persistent": False}
    assert mgr.calls == [
        ("set", "tab-332", False, "agent-332"),
        ("refresh", "tab-332", "agent-332"),
    ]
    assert not any(c[0] == "record_action" for c in mgr.calls)


def test_manager_write_is_a_bare_update_plus_cache_pop() -> None:
    """KNOWN BASELINE (#332): set_tab_persistence is an UPDATE, no cause row."""
    src = inspect.getsource(AppTabManager.set_tab_persistence)
    assert "UPDATE agent_open_apps SET is_persistent = ?" in src
    assert "self._interface_cache.pop(tab_id, None)" in src
    assert "record_action" not in src
    assert "INSERT INTO" not in src


def test_no_simulator_command_and_no_api_past_action_writer() -> None:
    """KNOWN BASELINE (#332): a human cannot reproduce or read the transition."""
    sim_hits = [str(p) for p in _py_files("sim_agent_service")
                if "set_tab_persistence" in p.read_text(encoding="utf-8")]
    assert sim_hits == []
    api_hits = [str(p) for p in _py_files("api_service")
                if "record_action" in p.read_text(encoding="utf-8")]
    assert api_hits == []


def test_flip_changes_closability_with_no_visible_cause() -> None:
    """KNOWN BASELINE (#332): flipping persistence removes the close affordance."""
    src = inspect.getsource(AppTabManager._generate_interface)
    assert "if tab_id and not is_persistent:" in src
    assert '{close_tab:"' in src
    assert "Cannot close a persistent tab" in inspect.getsource(AppTabManager.close_tab)

    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "list_directory")
            mgr = services["app_tab_mgr"]
            tab_id, before_iface = mgr.open_app(agent_id, "list_directory")
            assert '{close_tab:"' in before_iface

            # The operator-only route: no command, no cause line, no observation.
            mgr.set_tab_persistence(tab_id, True, agent_id=agent_id)
            after_iface = mgr.refresh_interface(tab_id, agent_id=agent_id)
            assert after_iface is not None
            assert '{close_tab:"' not in after_iface
            with pytest.raises(ValueError, match="persistent"):
                mgr.close_tab(tab_id, agent_id=agent_id)
            after_ctx = mgr.get_agent_context(agent_id)
            assert "set_tab_persistence" not in after_ctx  # unreplayable from context
        finally:
            stop_services(services)
