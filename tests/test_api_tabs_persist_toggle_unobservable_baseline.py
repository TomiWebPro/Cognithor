"""The operator ``PATCH /tabs/{id}/persist`` reshapes the agent's world (#332).

History: this file originally pinned the KNOWN BASELINE that the flip recorded
nothing anywhere. The route-side fix has since shipped —
``toggle_tab_persistence`` (``api_service/routers/apps_router.py``) now emits
one bounded cause row through ``record_world_mutation`` after flipping, so the
transition is readable in the owning agent's past actions. These tests pin
that fixed behaviour (flipped from the baseline per the file's original note).

What remains true: the manager primitive is still a bare SQL ``UPDATE`` plus
cache pop (the cause row is the route's job), and there is still no simulator
brace command for the toggle — a human rehearsing in the simulator cannot
reproduce the flip there. The functional test below calls the manager
directly, bypassing the route, and observes closability changing with no
cause line in context for that direct path.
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
    app_id = "list_directory"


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

    def record_action(self, *args, **kwargs):  # unused stand-in surface
        self.calls.append(("record_action", args, kwargs))


class _RecordingPastActions:
    """Stand-in PastActionsService: captures the cause row the route emits."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def record_action(self, *args, **kwargs):
        self.calls.append((args, kwargs))


def test_route_flips_refreshes_and_records_cause() -> None:
    """#332 fix: the route flips, refreshes, and records one cause row."""
    import json as _json

    src = inspect.getsource(toggle_tab_persistence)
    assert "set_tab_persistence(" in src
    assert "refresh_interface(" in src
    assert "record_world_mutation(" in src

    mgr = _RecordingTabMgr()
    past = _RecordingPastActions()
    out = asyncio.run(
        toggle_tab_persistence("tab-332", {"persistent": False}, mgr, past, None, "operator")
    )
    assert out == {"tab_id": "tab-332", "is_persistent": False}
    assert mgr.calls == [
        ("set", "tab-332", False, "agent-332"),
        ("refresh", "tab-332", "agent-332"),
    ]
    assert len(past.calls) == 1
    args, kwargs = past.calls[0]
    assert args[0] == "agent-332"
    payload = _json.loads(args[2])
    assert payload["action"] == "persistence_set"
    assert payload["tab_id"] == "tab-332"
    assert payload["is_persistent"] is False
    assert kwargs["app_id"] == "list_directory"
    assert "Tab persistence set to False" in kwargs["summary"]


def test_manager_write_is_a_bare_update_plus_cache_pop() -> None:
    """KNOWN BASELINE (#332): set_tab_persistence is an UPDATE, no cause row."""
    src = inspect.getsource(AppTabManager.set_tab_persistence)
    assert "UPDATE agent_open_apps SET is_persistent = ?" in src
    assert "self._interface_cache.pop(tab_id, None)" in src
    assert "record_action" not in src
    assert "INSERT INTO" not in src


def test_api_records_cause_but_simulator_command_still_absent() -> None:
    """#332 fix landed route-side; the simulator still has no toggle command."""
    sim_hits = [str(p) for p in _py_files("sim_agent_service")
                if "set_tab_persistence" in p.read_text(encoding="utf-8")]
    assert sim_hits == []
    api_hits = [str(p) for p in _py_files("api_service")
                if "record_action" in p.read_text(encoding="utf-8")]
    assert api_hits, "expected the route's cause-row writer in api_service"
    assert any(h.endswith("apps_router.py") for h in api_hits)


def test_flip_changes_closability_with_no_visible_cause() -> None:
    """Direct manager flip (bypassing the recording route) hides its cause."""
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
